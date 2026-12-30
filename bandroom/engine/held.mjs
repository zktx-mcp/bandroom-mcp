// The server's engine run: one studio performance through the vendored engine file, the same spessasynth_core the
// studio's audio worklet loads, found by the same import map (studio/static/vendor/imports.json), and driven by the
// same dispatcher (studio/static/engine/dispatcher.js).
//
// It is the one reader of the engine's objects on the server: what it hands on is in the
// engine-neutral terms below, which bandroom/engine and bandroom/core/held.py read. It loads the banks it is given, in
// the order given and with their roles; dispatches the schedule it is given, group by group; and advances the engine's
// clock without making samples, so nothing that depends on samples sounding (which notes sound, which voices play) is
// read here. It hands on two records, kept apart:
// - each selection a part makes, as the receiver records it where it makes it, with the schedule message whose
//   delivery made it ("index"; -1 for one made before the first message, as the engine starts), so two selections on
//   one tick stay two;
// - what the engine holds before the first group, and after each group is delivered (the song's last group, its End of
//   Track, included).
//
// The MIDI check (held.mjs check, below) reads the notes and controllers of the same run in place of the held state, and
// the keys a soundfont's sounds have (held.mjs keys) are read of the loaded file alone.
// The RMIDI check uses this same clock and selection record with the framed exchange in rmidi.mjs. The common audio
// output (held.mjs audio, audio.mjs) runs the studio's own song processor on the engine file loaded here, with sound.
// Held input on stdin: one line of JSON {"rate", "schedule": the schedule as the dispatcher takes it (its messages, what
// goes beside them and the synthesizer settings: dispatcher.js), "banks": [{"id", "role", "size"}]}, then each bank's
// bytes, in that order. Output on stdout: JSON {"synthesizer", "start": held, "groups": [[tick, changed], ...],
// "selections": [selection, ...], "key_sources": [key source, ...], "needs": [[use, origin], ...]}: "synthesizer" is the
// engine's own settings as it holds them before the first message (dispatcher.js heldSynthesizer); "groups" has one row
// per delivered group in time order, each with only what changed since the row before it; "needs" says whose notes need
// which use whose sound cannot be played, by its number in the schedule (dispatcher.js Lacking).
// - held: {"song": song, "parts": [part, ...]}; changed: {"song"?: song, "parts"?: {index: part}}. The song and each part
//   also have "synthesizer": {name: value}, the engine's own settings of it then, which the song's entries may change.
// - song: {"system", "master": {name: value}, "effects_run": "gs", "xg" or "off", "effects": {block: {name: value} or
//   [{name: value}, ...]}, "tunings": {program: {key: pitch}}, "user_drum_sets": [{"edited": {key: {name: value}},
//   "selected": {...}}, ...]}: the system the synthesizer plays in, its master parameters, which effect blocks it runs
//   there ("off": none, its own effects setting is off), its blocks (gsReverb, gsChorus, gsDelay, gsEq, gsInsertion,
//   xgReverb, xgChorus, xgVariation, xgInsertion), each field by the engine's name for it (the last five also as
//   ``typedHeld`` says), the key tunings set (``tuningsHeld``) and the two user drum sets (``userKits``).
// - part: {"receives": the channel it receives, counted over all of the engine's (-1 for none), "rhythmic": whether it is a drum part, "controllers": the
//   128 controllers' values on 0-127 with the low byte as a fraction, "bend": the pitch wheel's bend in semitones,
//   "key_bends": each key's own, 128 of them, only while the part bends its keys one by one, "bend_range" in semitones,
//   "pressure", "key_pressures": 128 values, "parameters": {name: value}, its other parameters by the engine's names,
//   "custom_vibrato": the engine's own vibrato (rate in Hz, depth in cents, delay in seconds; all 0 until an NRPN starts it),
//   "scale_tuning": the twelve notes' cents, C to B, "matrix": {"system": whose message wrote it last, "depths": the bytes
//   of each source (modulation, bend, channel and key pressure, CC1, CC2) by destination, 11 to a source}, "generator_offsets"
//   and "generator_values": {name: value}, the generators NRPN messages moved or set, only once any did, and while it is a
//   drum part "drum_keys": [{name: value}, ...], each key's settings by the engine's names}.
// - key source: {"index", "tick", "origin": the note's (its track's id), "part", "program" (64 or 65: the user drum set),
//   "struck": the key received, "key": the set's key it plays, which a key shift of the part moves, "source": the sound
//   that key is of (as a selection's "sound"; null when it has none), "source_key", "zones": whether that sound had any
//   zone for the note}: where a note of a user drum set was taken from, as the receiver decided it as it started, given
//   where it is not what the same key of the same set last was for that origin and part. A key no note has played has none.
// - selection: {"index", "tick" (-1 before the first message), "part", "cause", "request": {"program", "bank",
//   "bank_lsb", "drums"}: the numbers it was asked for, "system" it selected in, "binding": the bank id the request's
//   source names (null for none), "test", "term" and "ground": the first test of the search that selected the preset,
//   its comparison and what admitted it (each null when none did), "sound": {"name", "program", "bank", "bank_lsb",
//   "drums", "drum_kit", "bank_id"}, or null when it selected none, "lacking": the number of the use it was asked for
//   whose sound cannot be played, so the preset is the engine's own choice in its place, or null}. Two facts of a preset are kept apart: "drums",
//   where its soundfont files it (the GM/GS drum bank, 128 in an SF2: how it is found in the file), and "drum_kit",
//   whether the engine takes it as a drum kit (also a kit at an XG drum bank of a soundfont the engine reads as XG).

import { register } from "node:module";
import { readFileSync } from "node:fs";
import { Lacking, ScheduleCursor, heldSynthesizer, managedEngine, setChannels, setSynthesizer } from "../studio/static/engine/dispatcher.js";

const studio = new URL("../studio/", import.meta.url);
const imports = JSON.parse(readFileSync(new URL("static/vendor/imports.json", studio), "utf8"));
const files = Object.fromEntries(Object.entries(imports).map(([name, path]) => [name, new URL(path.replace(/^\//, ""), studio).href]));
const hook = `const files = ${JSON.stringify(files)};
export function resolve(name, context, next) { return next(files[name] ?? name, context); }`;
register("data:text/javascript," + encodeURIComponent(hook), import.meta.url);
const { GeneratorTypes, InterpolationTypes, SoundBankLoader, SpessaSynthProcessor } = await import("spessasynth_core");

const plain = (value) => (ArrayBuffer.isView(value) ? Array.from(value) : value);
const json = (value) => JSON.stringify(value, (_, v) => plain(v));

// A part's parameters that are facts of their own here, not among its other parameters.
const PART_FACTS = new Set(["pitchWheel", "pitchWheelRange", "pressure", "rxChannel"]);
const WHEEL_CENTER = 8192;
const NO_OVERRIDE = 32767; // a generator no message has set (the engine's GENERATOR_OVERRIDE_NO_CHANGE_VALUE)

// The sound's generators a part's messages moved (NRPN), by the engine's names, without those at `rest`.
const generatorName = Object.fromEntries(Object.entries(GeneratorTypes).map(([name, number]) => [number, name]));
const generators = (table, rest) =>
  Object.fromEntries(Array.from(table, (value, number) => [generatorName[number] ?? number, value]).filter(([, value]) => value !== rest));

// The key tunings set, by program, then key: the pitch each key sounds at, in semitones from key 0.
function tuningsHeld(synth) {
  const out = {};
  synth.tunings.forEach((pitch, i) => {
    if (pitch >= 0) (out[i >> 7] ??= {})[i & 127] = pitch;
  });
  return out;
}

// A user drum set's keys that are not as the engine starts them (`initial`): `edited`, as written so far, and
// `selected`, as the last program change that selected the set took them, which is what the notes since then sound with.
function userKits(synth, initial) {
  const changed = (keys, k) => Object.fromEntries(keys.map((p, key) => [key, { ...p }]).filter(([key, p]) => json(p) !== initial[k][key]));
  return synth.soundBankManager.userDrumSets.map((set, k) => ({ edited: changed(set.keyParams, k), selected: changed([...set.mapping.keyParams], k) }));
}

// A block with types, as its snapshot gives it, with the type its processor is of (`runs`): another than the chosen one
// where the engine has none for that. The parameters are the ones that processor plays by, its type's own until it takes
// a value. The GS block's snapshot has the bytes it was sent instead, taken or not (`received`, 255 for none).
function typedHeld(block, snapshot) {
  const { effect = block.processor, effects = block.effectMap } = block;
  const [runs] = [...effects].find(([, known]) => known === effect);
  return block.processor ? { ...snapshot, runs, params: block.processor.parameters, received: snapshot.params } : { ...snapshot, runs };
}

function songHeld(s, synth, initialKits) {
  const { system, ...master } = s.midiParameters;
  return {
    system, master,
    // the engine's process() runs the XG blocks in XG and the GS ones in every other system, and none with its effects off
    effects_run: !synth.systemParameters.effectsEnabled ? "off" : system === "xg" ? "xg" : "gs",
    effects: {
      gsReverb: s.gsReverbProcessor, gsChorus: s.gsChorusProcessor, gsDelay: s.gsDelayProcessor, gsEq: s.gsEqualizerProcessor,
      gsInsertion: typedHeld(synth.gsInsertionBlock, s.gsInsertionBlock), xgReverb: typedHeld(synth.xgReverbBlock, s.xgReverbBlock),
      xgChorus: typedHeld(synth.xgChorusBlock, s.xgChorusBlock), xgVariation: typedHeld(synth.xgVariationBlock, s.xgVariationBlock),
      xgInsertion: s.xgInsertionBlocks.map((snapshot, i) => typedHeld(synth.xgInsertionBlocks[i], snapshot)),
    },
    tunings: tuningsHeld(synth),
    user_drum_sets: userKits(synth, initialKits),
  };
}

function partHeld(c, live) {
  const p = c.midiParameters;
  const bent = (wheel) => ((wheel - WHEEL_CENTER) / WHEEL_CENTER) * p.pitchWheelRange;
  return {
    receives: p.rxChannel,
    rhythmic: !!c.drumChannel,
    controllers: Array.from(c.midiControllers.slice(0, 128), (value) => value / 128),
    bend: bent(p.pitchWheel),
    ...(c.perNotePitch ? { key_bends: Array.from(c.pitchWheels, bent) } : {}),
    bend_range: p.pitchWheelRange,
    pressure: p.pressure,
    key_pressures: Array.from(live.polyPressures),
    parameters: Object.fromEntries(Object.entries(p).filter(([name]) => !PART_FACTS.has(name))),
    custom_vibrato: { ...c.customVibrato },
    scale_tuning: Array.from(c.octaveTuning.slice(0, 12)), // C to B: the engine keeps the twelve repeated over its 128 keys
    matrix: { system: c.controllerMatrix.system, depths: Array.from(c.controllerMatrix.depths) },
    ...(c.generators.offsetsEnabled ? { generator_offsets: generators(c.generators.offsets, 0) } : {}),
    ...(c.generators.overridesEnabled ? { generator_values: generators(c.generators.overrides, NO_OVERRIDE) } : {}),
    ...(c.drumChannel ? { drum_keys: Array.from(c.drumParams, (key) => ({ ...key })) } : {}),
  };
}
function sound(p) {
  return p ? { name: p.name, program: p.program, bank: p.bankMSB, bank_lsb: p.bankLSB,
    drums: p.isGMGSDrum, drum_kit: p.isDrum, bank_id: p.soundBank ?? null } : null;
}

function selection(t, delivering, job, lacking) {
  const { request, system, preset: p, test, term, ground } = t.selection;
  const binding = lacking === undefined ? t.selection.binding : undefined; // a use whose sound cannot be played names no bank
  return {
    index: delivering, tick: delivering < 0 ? -1 : job.schedule.messages[delivering].tick, part: t.part, cause: t.cause,
    request: { program: request.program, bank: request.bankMSB, bank_lsb: request.bankLSB, drums: request.isGMGSDrum },
    system, binding: binding ?? null, test: test ?? null, term: term ?? null, ground: ground ?? null,
    sound: sound(p), lacking: lacking ?? null,
  };
}

// The two readers see the very same ordering, including which delivery made a selection.
// Only held reads project observations onto the last message of a group.
async function run(job, banks, observer) {
  const synth = new SpessaSynthProcessor(job.rate);
  setChannels(synth, job.schedule);
  let delivering = -1;
  const lacking = new Lacking();
  synth.onNoteTransition = (t) => {
    lacking.take(t);
    if (t.kind === "select") observer.selected(selection(t, delivering, job, lacking.parts.get(t.part)), synth, t.selection.preset);
    observer.transition?.(t, delivering, synth, lacking);
  };
  for (const bank of banks) synth.soundBankManager.addSoundBank(bank.source, bank.id, 0, true, bank.role);
  await synth.ready;
  setSynthesizer(synth, job.schedule.synthesizer, InterpolationTypes); // none in a file's own schedule (the RMIDI check)
  observer.start?.(synth);
  const engine = managedEngine(synth, InterpolationTypes);
  const host = {
    ...engine,
    deliver(message, group, index) {
      delivering = index;
      lacking.delivering = message;
      try {
        engine.deliver(message, group);
        observer.after?.(synth, message, index);
      } finally {
        delivering = -1;
        lacking.delivering = undefined;
      }
    },
    delivered: (_, tick) => observer.group?.(synth, tick),
  };
  const cursor = new ScheduleCursor(job.schedule, job.rate, host);
  cursor.service(Infinity, (_, frames) => engine.clock(frames));
  if (!cursor.finished) throw new Error("The dispatcher did not reach the song's last group");
  return [...lacking.needs.values()];
}

function held(synth, initialKits) {
  const s = synth.getSnapshot();
  const own = heldSynthesizer(synth, InterpolationTypes);
  return {
    song: json({ ...songHeld(s, synth, initialKits), synthesizer: own.song }),
    parts: s.midiChannels.map((c, i) => json({ ...partHeld(c, synth.midiChannels[i]), synthesizer: own.parts[i] })),
  };
}

async function readHeld(job, banks) {
  const rows = [], selections = [], keySources = [];
  const sounded = new Map(); // where each key of each user drum set came from last, by who struck it, on which part, with which key
  let start, last, initialKits, synthesizer;
  // The preset and key a note of a user drum set took its zones from, as the receiver decided it at the attack
  function attacked(t, index) {
    if (t.kind !== "realize" || t.material.soundBank || index < 0) return;
    const { program } = t.material;
    const from = { source: sound(t.preset), source_key: t.sourceKey, zones: t.zones.length > 0 };
    const at = [t.origin, t.part, program, t.key, t.zoneKey].join("/");
    if (sounded.get(at) === json(from)) return;
    sounded.set(at, json(from));
    keySources.push({ index, tick: job.schedule.messages[index].tick, origin: t.origin, part: t.part, program, struck: t.key, key: t.zoneKey, ...from });
  }
  function observe(synth, tick) {
    const now = held(synth, initialKits);
    const changed = {};
    if (now.song !== last.song) changed.song = JSON.parse(now.song);
    const parts = {};
    now.parts.forEach((text, i) => {
      if (text !== last.parts[i]) parts[i] = JSON.parse(text);
    });
    if (Object.keys(parts).length) changed.parts = parts;
    rows.push([tick, changed]);
    last = now;
  }

  const needs = await run(job, banks, {
    selected: (row) => selections.push(row),
    start: (synth) => {
      initialKits = synth.soundBankManager.userDrumSets.map(({ keyParams }) => keyParams.map((p) => json(p)));
      synthesizer = heldSynthesizer(synth, InterpolationTypes);
      start = last = held(synth, initialKits);
    },
    transition: attacked,
    group: observe,
  });
  process.stdout.write(JSON.stringify({
    synthesizer,
    start: { song: JSON.parse(start.song), parts: start.parts.map((text) => JSON.parse(text)) },
    groups: rows,
    selections,
    key_sources: keySources,
    needs,
  }));
}

// The MIDI check's run (held.mjs check): the same song on the same clock, reading what the receiver decided about its
// notes and controllers and holding on to no state of it. The job as a held run's, with "boundaries": the ticks the
// song's sections start at, in order. Output on stdout: JSON {name: [row, ...]}, every occurrence a row, in no way put
// together or left out: which of them an answer gives is its reader's (core/checks.py). A row is an object that names
// messages by their place in the schedule: `by`, the message the receiver was at when it decided; `note`, the note-on it
// is about; `part`, the part, counted over all of the engine's.
// - "silent": {note, by, part, received, why, preset, key, velocity, source_key, use}: on that part the note started no
//   voice of its own sound when `by` had it sound (its own message, or one after which a mono part sounds it again).
//   received: every part that received the note. why: one of `WHY`, or the receiver's own reason for not accepting it
//   (accepted_note.ts NoteIgnoreReason). use: the lacking use the note needs, by its number in the schedule. Where zones
//   were looked up: key and velocity, the ones they were looked up with, after the part's key shift, tuning and velocity
//   sense; preset, the name of the preset that holds them; source_key, their key there, for a user drum set's.
// - "ended": {note, by, part, why, layers}: the receiver stopped holding the note, or cut it, at `by`: every note's end is
//   here, its own note-off's too. Whether that is before the note was written to end is not the receiver's to tell: a
//   note-off no longer finds a note an earlier message let go. why: the receiver's reason (NoteEndReason, NoteCutReason
//   or "exclusiveClass"). layers, for an exclusive class: which of the note's layers it took (`LAYERS`).
// - "reached": {note, by, part}: the controller, pressure or bend message `by` left the part with another value than before
//   it (its values compared before and after: ``valuesOf``) while it held the note, which was accepted before the section
//   `by` is in began.
// - "no_key": {by, part}: a key pressure no note of its key took: none was held, and none started on the part while it stood
//   (the engine keeps a key's pressure for its next note); part -1 where no part receives it. A pressure of 0 is none.
// - "entered": {by, part, registered, number, selected, step, changed}: data entry (step: an increment or decrement) while
//   the part had no parameter selected, or one that a message of another tick or track selected, and every step. The
//   number as the part holds it when the message comes, 14 bits, null for none; whether it is a registered one; selected: the
//   messages elsewhere that its two bytes come from; changed: whether the part's values are others after the message.
// The clock makes no samples, so nothing that depends on a voice still sounding is told: a take-over by legato or
// Portamento Control, and which voices the polyphony limit took.
const [CC, KEY_PRESSURE] = ["controllerChange", "polyPressure"];
const VALUES = new Set([CC, KEY_PRESSURE, "pitchWheel", "channelPressure"]); // the messages that give a part a value
// Why a note started no voice, where the receiver has no word for it: the sound it needs cannot be played; its preset has
// no zone for the key and velocity, or only ones whose sample is played as silence (note_on.ts startVoices); its user
// drum set key is taken from no kit; no part receives its channel (part -1)
const WHY = { soundfont: "soundfont", zone: "no_zone", sample: "no_sample", source: "no_source", part: "no_part" };
const LAYERS = { some: "some", all: "all" }; // of a note, what an exclusive class took
const STEPS = new Set([96, 97]); // data increment and decrement
const DATA = new Set([6, 38, ...STEPS]), NONREGISTERED = [99, 98], REGISTERED = [101, 100];
const SELECTORS = new Set([...NONREGISTERED, ...REGISTERED]);
// Controllers that hold no value of the part: a bank, a parameter or data waiting for the message that uses it, and the
// key the next note glides from
const REGISTERS = new Set([0, 32, 84, ...DATA, ...SELECTORS]);
const NULL_NUMBER = 127 * 128 + 127;
const heldNote = (note) => note.ended === undefined && note.transferredTo === undefined; // the engine's isHeldNote

// A part's shared values and each key's own pressure. Data entry can also change a drum key's settings.
// Keep the full drum table for the part's data-entry finding, only the held rhythm keys otherwise.
function valuesOf(c, over, entry) {
  const { polyMode, ...parameters } = c.midiParameters;
  return {
    all: json([Array.from(c.midiControllers).filter((_, number) => !REGISTERS.has(number)), parameters, c.customVibrato, c.generators.offsets, c.generators.overrides]),
    keys: Array.from(c.polyPressures),
    drums: entry ? c.drumParams.map(json) : Object.fromEntries(over.filter((note) => note.drum).map(({ key }) => [key, json(c.drumParams[key])])),
  };
}

async function readCheck(job, banks) {
  const silent = [], ended = [], reached = [], noKey = [], entered = [];
  const { messages } = job.schedule;
  const accepted = new Map(); // each note the engine has accepted: the message that did
  const receivedBy = new Map(); // the parts each note-on was delivered to
  const layers = new Map(); // the exclusive class of each layer a note started and has not lost
  const chosen = new Map(); // the message each part's parameter selectors were last set by, by the controller
  const waiting = new Map(); // the pressure each part's keys have that no note has taken yet
  let pending = []; // of the message being delivered: what to compare once the parts have acted on it
  let looked; // the last lookup of a sound's zones: with which key and velocity, and how many it gave
  let section = -1; // the start of the section being played

  // A message as it reaches its parts, before they act on it
  function delivered(t, index, synth) {
    const { tick, origin } = messages[index];
    while (section + 1 < job.boundaries.length && job.boundaries[section + 1] <= tick) section++;
    if (t.status === "noteOn" && t.data2 > 0) {
      receivedBy.set(index, t.parts);
      if (!t.parts.length) silent.push({ note: index, by: index, part: -1, received: [], why: WHY.part });
    }
    if (t.status === KEY_PRESSURE && !t.parts.length) noKey.push({ by: index, part: -1 });
    if (!VALUES.has(t.status)) return;
    for (const part of t.parts) {
      const c = synth.midiChannels[part];
      if (t.status === KEY_PRESSURE) {
        const at = `${part}/${t.data1}`;
        if (waiting.has(at)) noKey.push({ by: waiting.get(at).index, part }); // another value stands before any note took it
        waiting.delete(at);
        if (t.data2 > 0 && !c.notes.some((note) => heldNote(note) && note.key === t.data1)) waiting.set(at, { index, part, value: t.data2 });
      }
      const data = t.status === CC && DATA.has(t.data1);
      const over = c.notes.filter((note) => accepted.has(note.id) && heldNote(note) && messages[accepted.get(note.id)].tick < job.boundaries[section])
        .map(({ id, key, rhythm }) => ({ id, key, drum: data && rhythm }));
      let entry;
      if (t.status === CC && SELECTORS.has(t.data1)) chosen.set(`${part}/${t.data1}`, index);
      else if (data) {
        const registered = c.lastParameterIsRegistered;
        const pair = registered ? REGISTERED : NONREGISTERED;
        const bytes = pair.map((number) => c.midiControllers[number] >> 7);
        const number = bytes[0] * 128 + bytes[1];
        // Only credit a selector whose byte the part still holds.
        const from = pair.map((selector, i) => ({ index: chosen.get(`${part}/${selector}`), byte: bytes[i] })).filter(({ index: at, byte }) => at !== undefined && messages[at].data[2] === byte).map(({ index: at }) => at);
        const selected = from.filter((at) => messages[at].tick !== tick || messages[at].origin !== origin);
        const step = STEPS.has(t.data1);
        if (step || number === NULL_NUMBER || selected.length) entry = { by: index, part, registered, number: number === NULL_NUMBER ? null : number, selected, step };
      }
      if (over.length || entry) pending.push({ part, over, entry, before: valuesOf(c, over, entry) });
    }
  }

  // What the message left other than it was, once its parts have acted on it
  function acted(synth, index) {
    for (const { part, over, entry, before } of pending) {
      const now = valuesOf(synth.midiChannels[part], over, entry);
      const all = now.all !== before.all;
      for (const { id, key, drum } of over) {
        if (all || now.keys[key] !== before.keys[key] || (drum && now.drums[key] !== before.drums[key])) reached.push({ note: accepted.get(id), by: index, part });
      }
      if (entry) entered.push({ ...entry, changed: all || now.drums.some((value, key) => value !== before.drums[key]) });
    }
    pending = [];
  }

  // Why the operation just recorded started no voice of the note's own sound, undefined where it did
  function voiceless(t, lacking) {
    if (lacking.notes.get(t.note)?.sounding !== undefined) return WHY.soundfont;
    if (t.zones.length || t.operation === "transfer") return undefined;
    if (!t.preset) return WHY.source;
    return looked.zones ? WHY.sample : WHY.zone;
  }

  // A note that started no voice of its own sound on a part, with the lookup the receiver made for it, if it made one
  function realized(t, index, lacking) {
    layers.set(t.note, t.zones.map((zone) => zone.exclusiveClass));
    const why = voiceless(t, lacking);
    if (why !== undefined) {
      const note = accepted.get(t.note);
      const { key, velocity } = looked ?? {};
      silent.push({ note, by: index, part: t.part, received: receivedBy.get(note), why,
        ...(why === WHY.soundfont ? { use: lacking.notes.get(t.note).sounding } : { preset: t.preset?.name, key, velocity, source_key: t.sourceKey < 0 ? undefined : t.sourceKey }) });
    }
    looked = undefined;
  }

  // A held note the receiver ended, or cut as a whole or in some layers
  function endedAt(t, index) {
    const row = { note: accepted.get(t.note), by: index, part: t.part, why: t.reason };
    if (t.reason === "exclusiveClass") {
      const had = layers.get(t.note) ?? [], left = had.filter((one) => !t.classes.includes(one));
      if (left.length === had.length) return; // the class was of no layer that started a voice
      layers.set(t.note, left);
      row.layers = left.length ? LAYERS.some : LAYERS.all;
    }
    ended.push(row);
  }

  await run(job, banks, {
    selected: () => {},
    start: (synth) => {
      // A reset replaces the selection even where it leaves the same bytes.
      synth.onEventCall = ({ type, data }) => {
        if (type === "reset") chosen.clear();
        else if (type === CC && data.controller === 121) {
          for (const selector of SELECTORS) chosen.delete(`${data.channel}/${selector}`);
        }
      };
      // The lookup itself, unchanged: only what it was asked and how many zones it gave is noted, for the operation that asked
      const lookup = synth.getVoicesForPreset;
      synth.getVoicesForPreset = function (preset, key, velocity) {
        const found = lookup.call(this, preset, key, velocity);
        looked = { key, velocity, zones: found.length };
        return found;
      };
    },
    transition: (t, index, synth, lacking) => {
      if (index < 0) return;
      if (t.kind === "deliver") delivered(t, index, synth);
      else if (t.kind === "accept") {
        accepted.set(t.note, index);
        const at = `${t.part}/${t.key}`;
        const { value } = waiting.get(at) ?? {};
        if (value === synth.midiChannels[t.part].polyPressures[t.key]) waiting.delete(at); // the note takes the pressure its key has
      } else if (t.kind === "ignore") {
        const use = t.reason === "noPreset" ? lacking.parts.get(t.part) : undefined;
        silent.push({ note: index, by: index, part: t.part, received: receivedBy.get(index), why: use === undefined ? t.reason : WHY.soundfont, use });
      } else if (t.kind === "realize") realized(t, index, lacking);
      else if (t.kind === "end" || t.kind === "cut") endedAt(t, index);
    },
    after: (synth, _, index) => acted(synth, index),
  });
  for (const { index, part } of waiting.values()) noKey.push({ by: index, part });
  noKey.sort((a, b) => a.by - b.by);
  process.stdout.write(JSON.stringify({ silent, ended, reached, no_key: noKey, entered }));
}

// The keys at which the sounds of one soundfont have a zone (held.mjs keys), by the preset's own lookup with a key and
// velocity as given. Whether a zone's sample plays is the engine's decision when it starts a voice, which is not asked
// here; and no song is run, so what a part would make of a note first (key shift, tuning, velocity sense) is no part of it. The job: {"sounds": [[program, bank], ...] as the soundfont lists them (bank 128: a drum kit), "banks": the
// one soundfont}. Output on stdout: JSON, for each sound, rows [lowest key, highest key, [[lowest velocity, highest velocity],
// ...]], keys side by side with the same velocities as one; null for a sound the engine has not.
function readKeys(job, [{ source }]) {
  const velocities = (preset, key) => {
    const spans = [];
    for (let velocity = 1; velocity < 128; velocity++) {
      if (!preset.getVoiceParameters(key, velocity).length) continue;
      const last = spans.at(-1);
      if (last?.[1] === velocity - 1) last[1] = velocity;
      else spans.push([velocity, velocity]);
    }
    return spans;
  };
  const told = job.sounds.map(([program, bank]) => {
    const drums = bank === 128;
    const preset = source.presets.find((p) => p.program === program && p.isGMGSDrum === drums && (drums || (p.bankMSB === bank && p.bankLSB === 0)));
    if (!preset) return null;
    const rows = [];
    for (let key = 0; key < 128; key++) {
      const spans = velocities(preset, key);
      if (!spans.length) continue;
      const last = rows.at(-1);
      if (last?.[1] === key - 1 && json(last[2]) === json(spans)) last[1] = key;
      else rows.push([key, key, spans]);
    }
    return rows;
  });
  process.stdout.write(JSON.stringify(told));
}

// The job on stdin (one line of JSON, then each bank's bytes in its order), with each bank's bytes as its own buffer.
function readJob() {
  const input = readFileSync(0);
  const end = input.indexOf(10);
  const job = JSON.parse(input.subarray(0, end).toString("utf8"));
  let at = end + 1;
  const banks = job.banks.map((bank) => {
    const part = input.subarray(at, at + bank.size);
    at += bank.size;
    return { ...bank, bytes: part.buffer.slice(part.byteOffset, part.byteOffset + part.byteLength) };
  });
  return { job, banks, input, at };
}

// The common audio output's sung lines, after the banks, in the job's order: each `size` bytes of little-endian
// float32 samples, `samples` of them, and nothing after the last. A payload of another length fails the run.
function readVocals(job, input, at) {
  const vocals = (job.vocals ?? []).map((vocal) => {
    if (vocal.size !== vocal.samples * 4 || at + vocal.size > input.length) throw new Error(`The sung line ${vocal.id} is not ${vocal.samples} samples`);
    const view = new DataView(input.buffer, input.byteOffset + at, vocal.size);
    at += vocal.size;
    return { ...vocal, data: Float32Array.from({ length: vocal.samples }, (_, i) => view.getFloat32(i * 4, true)) };
  });
  if (at !== input.length) throw new Error("The job holds more bytes than its banks and sung lines");
  return vocals;
}

if (process.argv[2] === "rmidi") {
  const { checkFile } = await import("./rmidi.mjs");
  await checkFile(run, sound);
} else if (process.argv[2] === "audio") {
  // The common audio output: the studio's song processor itself, on the engine file loaded above (audio.mjs)
  const { commonAudio } = await import("./audio.mjs");
  const { job, banks, input, at } = readJob();
  await commonAudio(job, banks, readVocals(job, input, at));
} else {
  const { job, banks } = readJob();
  const read = { check: readCheck, keys: readKeys }[process.argv[2]] ?? readHeld;
  await read(job, banks.map(({ bytes, ...bank }) => ({ ...bank, source: SoundBankLoader.fromArrayBuffer(bytes) })));
}
