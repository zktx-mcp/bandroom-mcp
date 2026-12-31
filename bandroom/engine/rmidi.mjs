// The RMIDI side of held.mjs. Each comparison has two fresh receivers. Neither one renders.
// Source numbers and bindings identify material only in the first. In the second the reopened
// header is the only way to name it. The Python sender owns the proposed placements and SMF.
import { readSync } from "node:fs";
import { unpack } from "./core.mjs";
import { isDeepStrictEqual as equal } from "node:util";
import {
  BasicMIDI, BasicSoundBank, Modulator, SoundBankCloner, SoundBankLoader, sf2Overrides,
  presetIdentity, zonePreset, soundingPitch, soundKey, senseVelocity, rhythmGroupOf, rhythmKeyRespondsToNoteOff,
  MATRIX_CHANNEL_ROW, MATRIX_DESTINATION_COUNT,
} from "spessasynth_core";

// A 4-byte length and one JSON header followed by the files it sizes. Return one line,
// followed only on successful download by exactly the checked RIFF buffer.
function take(size, first = false) {
  const bytes = Buffer.alloc(size);
  for (let at = 0; at < size;) {
    const count = readSync(0, bytes, at, size - at, null);
    if (!count && first && !at) return null;
    if (!count) throw new Error("Incomplete input to RMIDI check");
    at += count;
  }
  return bytes;
}

function request() {
  const length = take(4, true);
  return length && JSON.parse(take(length.readUInt32BE()).toString("utf8"));
}

const send = (data) => new Promise((resolve, reject) =>
  process.stdout.write(data, (error) => error ? reject(error) : resolve()));
const reply = (body) => send(JSON.stringify(body) + "\n");

const fileKey = (program, bank) => program * 129 + bank;
const address = (p) => fileKey(p.program, p.isGMGSDrum ? 128 : p.bankMSB);
const physical = (p) => JSON.stringify([p.soundBank, p.program, p.bankMSB, p.bankLSB, p.isGMGSDrum]);

// Resolve by the selected bank's own address, including the first PHDR where an address repeats.
// A GS user set itself has no header. Its committed key resolution is recorded at use.
function inventory(banks, sound) {
  const sources = [], presets = [], ids = new Map(), originals = new Map();
  function identify(p) {
    if (!p) return null;
    if (!p.soundBank) return "user:" + p.program;
    const key = physical(p);
    if (ids.has(key)) return ids.get(key);
    const preset = originals.get(key);
    if (!preset || preset.name !== p.name) throw new Error("Missing source header");
    const id = sources.length;
    sources.push(sound(p));
    presets.push(preset);
    ids.set(key, id);
    return id;
  }
  // Core applies the bank offset when it builds the selectable headers. Those headers share the source zones.
  identify.start = (synth) => {
    const headers = new Map(banks.flatMap((b) => b.source.presets.map((q) => [q.zones, q])));
    for (const selectable of synth.soundBankManager.selectablePresetList)
      originals.set(physical(presetIdentity(selectable)), headers.get(selectable.zones));
  };
  return { identify, sources, presets };
}

// A receiver observation is positional, even for identical selections in one delivery.
// Observe the attack inputs before the decision to transfer an existing voice. A clock
// cannot decide whether that voice will still exist when samples are actually rendered.
async function observe(run, job, banks, identify) {
  const loaded = new Map(), rows = [], effects = [], deliveries = [], material = [];
  const scopes = new Map(), keys = new Map();
  let missing = false;
  function retained({ key, part, rhythm, soundPreset: preset }) {
    const identity = presetIdentity(preset);
    if (!keys.has(part)) keys.set(part, new Map());
    const earlier = keys.get(part);
    const id = JSON.stringify([identify(identity), identity.program, key, rhythm]);
    if (!earlier.has(id)) earlier.set(id, { key, preset, rhythm, targets: new Set() });
    return earlier.get(id);
  }
  // Each layer has its own target, which the receiver uses where the program has no tuning for the
  // received key. Keep every target until the part falls silent, since later tuning can reach layers
  // that already sound.
  function layers(c, note, index, zones) {
    const { key, part, rhythm, soundPreset: preset } = note;
    const { targets } = retained(note);
    effects.push([index, part, "tuning", key, identify(presetIdentity(preset)), zones.map(({ targetKey }) => {
      targets.add(targetKey);
      return soundingPitch.call(c, key, preset, rhythm, targetKey);
    })]);
  }
  function use(c, note, index) {
    const { key, part, rhythm, soundPreset: preset } = note;
    const zoneKey = soundKey.call(c, key, preset, rhythm);
    const target = zoneKey < 0 ? undefined : zonePreset(preset, zoneKey);
    const source = target && identify(presetIdentity(target.preset));
    if (zoneKey >= 0 && (!target || typeof source !== "number")) missing = true;
    if (target && target.preset !== preset) material.push({ index, part, source, key: target.key });
    const gm2 = rhythm && c.channelSystem === "gm2";
    const groups = gm2 ? [rhythmGroupOf(preset, key), rhythmKeyRespondsToNoteOff(preset, key)] : null;
    effects.push([index, part, "key", key, rhythm, identify(presetIdentity(preset)), zoneKey, source,
      target?.key, groups, rhythm ? { ...c.drumParams[key] } : null]);
    retained(note);
    if (!target) return [];
    // A split into aliases must not split the scope of the same exclusive class on this part.
    // Compare the relationship, not the absolute preset number or sample name.
    const voices = c.synthCore.getVoicesForPreset(preset, zoneKey, senseVelocity.call(c, note.soundVelocity));
    for (const { exclusiveClass: group } of voices) {
      if (!group) continue;
      const scope = [part, group, source].join("/");
      if (!scopes.has(scope)) scopes.set(scope, new Map());
      const aliases = scopes.get(scope);
      if (!aliases.has(target.preset)) aliases.set(target.preset, aliases.size);
      effects.push([index, part, "exclusive", group, aliases.get(target.preset)]);
    }
    return voices;
  }

  await run(job, banks, {
    selected(row, synth, p) {
      if (row.index < 0) {
        loaded.set(row.part, { row, p });
        return;
      }
      const previous = synth.midiChannels[row.part].preset;
      const reselected = p?.isDrum && row.system === "gs" && previous
        ? physical(presetIdentity(previous)) === physical(p) : false;
      rows.push({ ...row, source: identify(p), reselected });
    },
    start(synth) {
      identify.start?.(synth);
      if (loaded.size !== synth.midiChannels.length) missing = true;
      for (const { row, p } of loaded.values()) rows.push({ ...row, source: identify(p) });
    },
    transition(t, index, synth) {
      if (index < 0) return;
      const c = synth.midiChannels[t.part];
      const noted = () => c.notes.find((n) => n.id === t.note);
      switch (t.kind) {
        case "deliver":
          deliveries.push([index, t.parts]);
          break;
        case "accept":
        case "recover": {
          const note = noted();
          layers(c, note, index, use(c, note, index));
          break;
        }
        case "transfer":
          use(c, noted(), index);
          break;
        case "ignore":
        case "partState":
        case "end":
        case "hold":
        case "keyUp":
        case "cut":
          effects.push([index, t.part, t.kind, t.key, t.field, t.value, t.reason, t.cause, t.classes]);
          break;
        case "realize":
          // Glide inputs and retained material are decisions, not evidence of voice survival.
          effects.push([index, t.part, t.operation, t.zoneKey, t.sourceKey, identify(t.material), identify(t.preset),
            t.zones.map((zone) => zone.glide), t.shift]);
          // A transfer keeps the layers of the earlier attack, which differ from a new attack at this key.
          if (t.operation === "transfer") layers(c, noted(), index, t.zones);
          break;
      }
    },
    after(synth, message, index) {
      for (const [part, known] of keys) {
        const c = synth.midiChannels[part];
        // A part is left without any note only where the receiver stopped every voice of it at once (All Sound
        // Off). A released note stays, as its voices may still sound.
        if (!c.notes.length) for (const { targets } of known.values()) targets.clear();
        if (message.data[0] !== 0xf0) continue;
        // Later tuning can affect retained material even after its part has changed program.
        for (const { key, preset, rhythm, targets } of known.values()) {
          effects.push([index, part, "tuning", key, identify(presetIdentity(preset)),
            Array.from(targets, (target) => soundingPitch.call(c, key, preset, rhythm, target))]);
        }
      }
    },
    group(synth, tick) {
      // A bank byte can also drive a GS or XG controller. Read the receiver's
      // computed outputs for affected parts, including during held notes.
      for (const [part, known] of keys) {
        const c = synth.midiChannels[part];
        const m = c.matrix;
        if (!m.active) continue;
        const offsets = new Set([MATRIX_CHANNEL_ROW]);
        for (const { key } of known.values())
          if (m.perNoteRows || (m.polyPressureActive && c.polyPressures[key]))
            offsets.add(key * MATRIX_DESTINATION_COUNT);
        for (const offset of offsets)
          effects.push([tick, part, "matrix", m.system, offset, m.outputs.slice(offset, offset + MATRIX_DESTINATION_COUNT)]);
      }
    },
  });
  return { rows, deliveries, material, effects, missing };
}

function difference(a, b) {
  if (!equal(a.deliveries, b.deliveries)) return "A message reached different parts";
  if (a.rows.length !== b.rows.length) return "The number of selections changed";
  for (const [n, row] of a.rows.entries()) {
    const other = b.rows[n];
    if (row.index !== other.index || row.part !== other.part || row.cause !== other.cause ||
        row.system !== other.system || row.reselected !== other.reselected || row.source !== other.source ||
        row.sound?.drum_kit !== other.sound?.drum_kit)
      return "A different sound or kit setup was selected at tick " + Math.max(0, row.tick) + ", receiver part " + row.part + " (counting from zero)";
  }
  if (!equal(a.material, b.material)) return "The committed drum mapping changed";
  if (!equal(a.effects, b.effects)) {
    const first = a.effects.find((row, i) => !equal(row, b.effects[i])) ?? b.effects[a.effects.length];
    return "The receiver changed " + first[2] + " on receiver part " + first[1] + " (counting from zero)";
  }
}

// The selections that gave another source, as [delivery, part, whether it is a drum kit]. None where the two
// performances do not line up.
function replaced(a, b) {
  if (!equal(a.deliveries, b.deliveries) || a.rows.length !== b.rows.length) return [];
  return a.rows.map((row, n) => [row, b.rows[n]])
    .filter(([row, other]) => row.index === other.index && row.part === other.part && row.source !== other.source)
    .map(([row, other]) => [row.index, row.part, !!other.sound?.drum_kit]);
}

const effective = (...lists) => Modulator.getLatestOnly(lists.flat());

function assemble(title, copies, presets) {
  const sources = new Set(copies.map(({ source }) => presets[source].parentSoundBank));
  const bank = BasicSoundBank.forSF2Presets([...sources]);
  bank.soundBankInfo.name = title;
  const sessions = new Map();
  for (const { source, program, bank: number } of copies) {
    const preset = presets[source];
    const from = preset.parentSoundBank;
    if (!sessions.has(from))
      sessions.set(from, new SoundBankCloner(bank, { reuseByName: false, reuseChildren: "none" }));
    const cloner = sessions.get(from);
    const first = cloner.created.instruments.length;
    const copy = cloner.clonePreset(preset);
    for (const instrument of cloner.created.instruments.slice(first)) {
      const global = instrument.globalZone;
      const added = sf2Overrides(from, bank, global.modulators);
      cloner.cloneCurvesOf(added);
      global.addModulators(...added);
    }
    // PHDR identity is the number. A name shared by other addresses
    // may be kept as it was in the source (SF2 §7.2).
    copy.name = preset.name;
    copy.program = program;
    copy.bankMSB = number === 128 ? 0 : number;
    copy.bankLSB = 0;
    copy.isGMGSDrum = number === 128;
  }
  bank.flush();
  return bank.writeSF2({ writeExtendedLimits: false, software: "Bandroom" });
}

// Compare the linked graph after serialization. Links are by object within a bank,
// never by display name. Both directions matter, including the second stereo side.
function compareBank(bank, copies, presets) {
  const forward = new Map(), reverse = new Map();
  function link(a, b, check) {
    if (!a || !b) return a === b;
    if (forward.has(a) || reverse.has(b)) return forward.get(a) === b && reverse.get(b) === a;
    forward.set(a, b);
    reverse.set(b, a);
    return check(a, b);
  }
  function sample(a, b) {
    for (const field of ["sampleType", "originalKey", "pitchCorrection", "sampleRate", "sampleLength", "loopStart", "loopEnd"])
      if (a[field] !== b[field]) return false;
    const from = a.getPlayableAudio(), to = b.getPlayableAudio();
    if (!from || !to || from.length !== to.length) return false;
    // Every SF2 point is exactly representable. Vorbis decoding can exceed
    // full scale and has to be quantized to the destination's 24-bit PCM.
    const compressed = a.getRawData() instanceof Uint8Array;
    for (let n = 0; n < from.length; ++n) {
      const expected = compressed ? Math.max(-1, Math.min(1 - 2 ** -23, from[n])) : from[n];
      if (Math.abs(expected - to[n]) > (compressed ? 2 ** -24 : 0)) return false;
    }
    return link(a.linkedSample, b.linkedSample, sample);
  }
  const generators = (z) => z.generators.map((g) => [g.type, g.value]).sort(([a], [b]) => a - b);
  function zone(a, b) {
    return equal(a.keyRange, b.keyRange) && equal(a.velRange, b.velRange) && equal(generators(a), generators(b));
  }
  function mods(a, b) {
    const active = (list) => list.filter((m) => m.transformAmount !== 0);
    const x = active(a), y = active(b);
    return x.length === y.length && x.every((m) => y.some((other) => Modulator.isIdentical(m, other, true)));
  }
  function layer(a, b, da, db, child) {
    if (!zone(a.globalZone, b.globalZone) || a.zones.length !== b.zones.length) return false;
    return a.zones.every((z, i) => {
      const w = b.zones[i];
      return zone(z, w) && mods(effective(da, a.globalZone.modulators, z.modulators),
        effective(db, b.globalZone.modulators, w.modulators)) && child(z, w);
    });
  }
  if (bank.presets.length !== copies.length) return false;
  return copies.every(({ source, program, bank: number }) => {
    const a = presets[source], b = bank.presets.find((p) => address(p) === fileKey(program, number));
    if (!b || b.bankLSB !== 0) return false;
    return layer(a, b, [], [], (z, w) =>
      link(z.instrument, w.instrument, (x, y) =>
        layer(x, y, a.parentSoundBank.effectiveDefaultModulators, bank.effectiveDefaultModulators,
          (u, v) => link(u.sample, v.sample, sample))));
  });
}

function chunk(kind, ...parts) {
  const size = parts.reduce((n, data) => n + data.length, 0);
  const head = Buffer.alloc(8);
  head.write(kind);
  head.writeUInt32LE(size, 4);
  return Buffer.concat([head, ...parts, Buffer.alloc(size % 2)]);
}

const decoded = (text) => Buffer.from(text, "base64");

function wrap(job, smf, bank) {
  if (!job.chunks) return BasicMIDI.wrapSMF(smf, bank, job.title);
  // Keep the original chunk order. On a combined export the new SF2 bank needs offset zero.
  const entries = job.chunks.slice();
  if (!entries.includes(null)) entries.push(null);
  const offset = chunk("DBNK", Buffer.alloc(2));
  let needOffset = !job.original;
  const parts = entries.map((item) => {
    if (item === null) return Buffer.from(bank);
    if (!Array.isArray(item)) return decoded(item);
    const fields = item.map(decoded);
    if (!job.original) {
      for (const field of fields) {
        if (field.toString("ascii", 0, 4) === "DBNK" && field.readUInt32LE(4) === 2) {
          offset.copy(field);
          needOffset = false;
        }
      }
    }
    return chunk("LIST", Buffer.from("INFO"), ...fields);
  });
  if (needOffset) parts.unshift(chunk("LIST", Buffer.from("INFO"), offset));
  return chunk("RIFF", Buffer.from("RMID"), chunk("data", smf), ...parts);
}

async function retainedFile(run, job, reference, bank, identify, next) {
  const smf = take(next.size);
  const file = wrap(job, smf, bank.bytes);
  const reopened = unpack(file);
  const bytes = reopened.bytes.subarray(reopened.size);
  if (!smf.equals(reopened.bytes.subarray(0, reopened.size)) || !bank.bytes.equals(bytes) || reopened.offset !== bank.bank_offset) {
    await reply({ incomplete: "The reopened MIDI, bank or bank offset changed" });
    return;
  }
  const source = SoundBankLoader.fromArrayBuffer(Uint8Array.from(bytes).buffer);
  const actual = await observe(run, { schedule: next.schedule, rate: job.rate }, [{ source, id: bank.id, bank_offset: reopened.offset }], identify);
  await compareResults(file, reference, actual);
}

async function candidate(run, job, reference, presets, next) {
  const smf = take(next.size);
  const file = wrap(job, smf, assemble(job.title, next.copies, presets));
  const extracted = BasicMIDI.extractRMIDI(file instanceof ArrayBuffer ? file : Uint8Array.from(file).buffer);
  if (!extracted.bank || extracted.dbnk !== 0 || !smf.equals(extracted.data))
    throw new Error("The RMIDI wrapper changed the SMF or bank offset");
  const source = SoundBankLoader.fromArrayBuffer(extracted.bank);
  if (!compareBank(source, next.copies, presets)) {
    await reply({ incomplete: "The reloaded sound bank did not preserve the selected material" });
    return;
  }
  const ids = new Map(next.copies.map((c) => [fileKey(c.program, c.bank), c.source]));
  const identify = (p) => !p ? null : p.soundBank ? ids.get(address(p)) : "user:" + p.program;
  for (const p of source.presets) {
    if (p.isDrum !== presets[ids.get(address(p))].isDrum) {
      await reply({ changed: "A copied sound changed between pitched and drum playback" });
      return;
    }
  }
  const actual = await observe(run, { schedule: next.schedule, rate: job.rate }, [{ source, id: "embedded" }], identify);
  await compareResults(file, reference, actual);
}

async function compareResults(file, reference, actual) {
  if (actual.missing) {
    await reply({ incomplete: "No resolved source for a selected key" });
    return;
  }
  const changed = difference(reference, actual);
  if (changed) {
    await reply({ changed, replaced: replaced(reference, actual) });
    return;
  }
  await reply({ matched: true, size: file.byteLength });
  await send(Buffer.from(file));
}

export async function checkFile(run, sound) {
  const job = request();
  await BasicSoundBank.ready;
  const banks = job.banks.map((b) => {
    const bytes = take(b.size);
    return { ...b, bytes, source: SoundBankLoader.fromArrayBuffer(bytes.buffer) };
  });
  const { identify, sources, presets } = inventory(banks, sound);
  const reference = await observe(run, job, banks, identify);
  const { rows, deliveries, material, missing } = reference;
  const selections = rows.map(({ index, part, tick, source, request, cause, test }) =>
    ({ index, part, tick, source, request, cause, test }));
  await reply({ rows: selections, deliveries, material, missing, sources, original: !!job.original });
  for (let next; (next = request());) {
    if (job.original) await retainedFile(run, job, reference, banks[0], identify, next);
    else await candidate(run, job, reference, presets, next);
  }
}
