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
// The RMIDI check uses this same clock and selection record with the framed exchange in rmidi.mjs. The common audio
// output (held.mjs audio, audio.mjs) runs the studio's own song processor on the engine file loaded here, with sound.
// Held input on stdin: one line of JSON {"rate", "schedule": [{tick, seconds, data, origin, binding}], "banks": [{"id",
// "role", "size"}]}, then each bank's bytes, in that order. Output on stdout: JSON {"start": held, "groups": [[tick,
// changed], ...], "selections": [selection, ...]}: "groups" has one row per delivered group in time order, each with
// only what changed since the row before it.
// - held: {"song": song, "parts": [part, ...]}; changed: {"song"?: song, "parts"?: {index: part}}.
// - song: {"system", "master": {name: value}, "effects": {block: {name: value} or [{name: value}, ...]}}: the system the
//   synthesizer plays in, its master parameters, and its effect blocks (gsReverb, gsChorus, gsDelay, gsEq, gsInsertion,
//   xgReverb, xgChorus, xgVariation, xgInsertion), each field by the engine's name for it.
// - part: {"receives": the channel it receives (-1 for none), "rhythmic": whether it is a drum part, "controllers": the
//   128 controllers' values on 0-127 with the low byte as a fraction, "bend": the pitch wheel's bend in semitones,
//   "bend_range" in semitones, "pressure", "key_pressures": 128 values, "parameters": {name: value}, its other
//   parameters by the engine's names, and while it is a drum part "drum_keys": [{name: value}, ...], each key's
//   settings by the engine's names}.
// - selection: {"index", "tick" (-1 before the first message), "part", "cause", "request": {"program", "bank",
//   "bank_lsb", "drums"}: the numbers it was asked for, "system" it selected in, "binding": the bank id the request's
//   source names (null for none), "test", "term" and "ground": the first test of the search that selected the preset,
//   its comparison and what admitted it (each null when none did), "sound": {"name", "program", "bank", "bank_lsb",
//   "drums", "drum_kit", "bank_id"}, or null when it selected none}. Two facts of a preset are kept apart: "drums",
//   where its soundfont files it (the GM/GS drum bank, 128 in an SF2: how it is found in the file), and "drum_kit",
//   whether the engine takes it as a drum kit (also a kit at an XG drum bank of a soundfont the engine reads as XG).

import { register } from "node:module";
import { readFileSync } from "node:fs";
import { ScheduleCursor, managedEngine } from "../studio/static/engine/dispatcher.js";

const studio = new URL("../studio/", import.meta.url);
const imports = JSON.parse(readFileSync(new URL("static/vendor/imports.json", studio), "utf8"));
const files = Object.fromEntries(Object.entries(imports).map(([name, path]) => [name, new URL(path.replace(/^\//, ""), studio).href]));
const hook = `const files = ${JSON.stringify(files)};
export function resolve(name, context, next) { return next(files[name] ?? name, context); }`;
register("data:text/javascript," + encodeURIComponent(hook), import.meta.url);
const { SoundBankLoader, SpessaSynthProcessor } = await import("spessasynth_core");

const plain = (value) => (ArrayBuffer.isView(value) ? Array.from(value) : value);
const json = (value) => JSON.stringify(value, (_, v) => plain(v));

// A part's parameters that are facts of their own here, not among its other parameters.
const PART_FACTS = new Set(["pitchWheel", "pitchWheelRange", "pressure", "rxChannel"]);
const WHEEL_CENTER = 8192;

function songHeld(s) {
  const { system, ...master } = s.midiParameters;
  return {
    system, master,
    effects: {
      gsReverb: s.gsReverbProcessor, gsChorus: s.gsChorusProcessor, gsDelay: s.gsDelayProcessor, gsEq: s.gsEqualizerProcessor,
      gsInsertion: s.gsInsertionBlock, xgReverb: s.xgReverbBlock, xgChorus: s.xgChorusBlock, xgVariation: s.xgVariationBlock,
      xgInsertion: s.xgInsertionBlocks,
    },
  };
}

function partHeld(c, live) {
  const p = c.midiParameters;
  return {
    receives: p.rxChannel,
    rhythmic: !!c.drumChannel,
    controllers: Array.from(c.midiControllers.slice(0, 128), (value) => value / 128),
    bend: ((p.pitchWheel - WHEEL_CENTER) / WHEEL_CENTER) * p.pitchWheelRange,
    bend_range: p.pitchWheelRange,
    pressure: p.pressure,
    key_pressures: Array.from(live.polyPressures),
    parameters: Object.fromEntries(Object.entries(p).filter(([name]) => !PART_FACTS.has(name))),
    ...(c.drumChannel ? { drum_keys: Array.from(c.drumParams, (key) => ({ ...key })) } : {}),
  };
}
function sound(p) {
  return p ? { name: p.name, program: p.program, bank: p.bankMSB, bank_lsb: p.bankLSB,
    drums: p.isGMGSDrum, drum_kit: p.isDrum, bank_id: p.soundBank ?? null } : null;
}

function selection(t, delivering, job) {
  const { request, system, binding, preset: p, test, term, ground } = t.selection;
  return {
    index: delivering, tick: delivering < 0 ? -1 : job.schedule[delivering].tick, part: t.part, cause: t.cause,
    request: { program: request.program, bank: request.bankMSB, bank_lsb: request.bankLSB, drums: request.isGMGSDrum },
    system, binding: binding ?? null, test: test ?? null, term: term ?? null, ground: ground ?? null,
    sound: sound(p),
  };
}

// The two readers see the very same ordering, including which delivery made a selection.
// Only held reads project observations onto the last message of a group.
async function run(job, banks, observer) {
  const synth = new SpessaSynthProcessor(job.rate);
  let delivering = -1;
  synth.onNoteTransition = (t) => {
    if (t.kind === "select") observer.selected(selection(t, delivering, job), synth, t.selection.preset);
    observer.transition?.(t, delivering, synth);
  };
  for (const bank of banks) synth.soundBankManager.addSoundBank(bank.source, bank.id, 0, true, bank.role);
  await synth.ready;
  observer.start?.(synth);
  const engine = managedEngine(synth);
  const host = {
    ...engine,
    deliver(message, group, index) {
      delivering = index;
      try {
        engine.deliver(message, group);
        observer.after?.(synth, message, index);
      } finally {
        delivering = -1;
      }
    },
    delivered: (_, tick) => observer.group?.(synth, tick),
  };
  const cursor = new ScheduleCursor({ messages: job.schedule }, job.rate, host);
  cursor.service(Infinity, (_, frames) => engine.clock(frames));
  if (!cursor.finished) throw new Error("The dispatcher did not reach the song's last group");
}

function held(synth) {
  const s = synth.getSnapshot();
  return { song: json(songHeld(s)), parts: s.midiChannels.map((c, i) => json(partHeld(c, synth.midiChannels[i]))) };
}

async function readHeld(job, banks) {
  const rows = [], selections = [];
  let start, last;
  function observe(synth, tick) {
    const now = held(synth);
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

  await run(job, banks, {
    selected: (row) => selections.push(row),
    start: (synth) => { start = last = held(synth); },
    group: observe,
  });
  process.stdout.write(JSON.stringify({
    start: { song: JSON.parse(start.song), parts: start.parts.map((text) => JSON.parse(text)) },
    groups: rows,
    selections,
  }));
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
  await readHeld(job, banks.map(({ bytes, ...bank }) => ({ ...bank, source: SoundBankLoader.fromArrayBuffer(bytes) })));
}
