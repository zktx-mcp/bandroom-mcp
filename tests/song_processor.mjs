// Test host for the studio's song processor: the actual engine/worklet.js over the vendored engine files, loaded as
// the page loads it: engine.js's workletModule() reads the import map of the page the studio served, fetches the
// studio's static files (the files themselves, as server._static serves them) and points each module's import lines
// at the addresses it loads them from, as blobs. Node is given those blobs and fetched files as the modules at their
// addresses, and nothing else. The host plays the page: it sends the processor the page's messages in the order a test
// gives, answers a "need" as the page does (the banks named, by their bytes as the studio served them, and the schedule
// when asked), and calls process() once per 128-frame render quantum, as the browser does. It decodes no file and
// builds no schedule of its own: the performance is the studio's (/api/song), the bank bytes are /api/soundfont's.
//
// What it records is kept apart, each with where it was observed:
// - answers: each answer the processor posts, with the quantum it was posted in (delivery to the page);
// - banks: each candidate's file ids and the parse that supplied each, plus the remaining ids upon disposal;
// - deliveries: each message the dispatcher hands an instance's engine, with the instance (the generation of the
//   request it was built for), its frame, its group, and the engine's active voices just before it;
// - transitions: each decision the engine reports on an instance (onNoteTransition), with the instance and its frame;
// - spans: each span the dispatcher moves an instance's engine by (its process calls), with the instance, the frame it
//   starts at and its frames;
// - voices: the active voices of the instance that plays, after each quantum (the actual pool, not what is heard);
// - sung_held: after each step, how many of the sung samples given so far the lines of the instance that plays reach;
// - the one stereo output of every quantum, in order, written once as a 32-bit float WAV file by the vendored engine's
//   own writer (AudioFiles.writeWAV), labelled song-only (the song processor's output alone, no preview and no mix with
//   anything else). The checks and anyone listening read that one file.
// A voice is given as {note, key, targetKey, tuningCents, ratio, cursor, sample, start, release, released, level, held}: its note's
// id, its received key, the key it sounds at, tuning in cents, oscillator ratio and cursor, its sample, the frame it started at, the frame
// its release was decided for (null for none), the frame its volume envelope's release started at (null before), its
// volume envelope's attenuation in cB, and whether a pedal holds its note.
//
// Input on stdin: JSON {"rate", "importmap": the page's import map text, "playback": /api/song's playback, "files":
// {bank id: base64 bytes}, "steps": [step], "wav": path, "result": path}, and optionally "fail_once": the address of a
// studio file (/static/...) whose first fetch fails, as a file the server could not give: the worklet module is then
// asked for once, as a Play whose sound cannot start, and again in the same page, as the next Play.
// A step is one of:
// - {"send": message}: a page message as playback.js sends it (prepare, pause, resume, mute, mix, adopt: the samples it
//   adds given here as lists, {sha256: [sample]});
// - {"supply": true}: the page's answer to the last "need": supply with its generation, the bytes of each bank it
//   names, the samples of each sung line it names (job "vocals": {id: [sample]}), and the performance's schedule when
//   it asks for it;
// - {"quanta": n}: n render quanta;
// - {"until": answer type, "limit": n}: render quanta until the processor posts an answer of that type, at most n.
// Output: the result path gets JSON {"label": "song-only", "rate", "frames", "answers": [{"quantum", ...answer}],
// "banks", "deliveries", "transitions", "spans", "voices": [[voice] after each quantum], "sung_held", "failed_first": the code the
// first ask failed with under "fail_once" (null without it, "loaded" if it did not fail)}.
import { register } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";

const job = JSON.parse(readFileSync(0, "utf8"));
const studio = new URL("../bandroom/studio/", import.meta.url);
const PAGE = "http://127.0.0.1:8765/";

// What the page gives engine.js: its address, its import map element, fetch for the studio's files, and blobs
const fetched = new Map(); // address -> text, as fetched
const made = []; // [blob address, blob], in the order engine.js makes them
globalThis.location = { href: PAGE };
globalThis.document = {
  querySelector(selector) {
    if (selector !== 'script[type="importmap"]') throw new Error(`The page holds no ${selector}`);
    return { textContent: job.importmap };
  },
};
const failOnce = job.fail_once ? new URL(job.fail_once, PAGE).href : null;
let failing = !!failOnce;
globalThis.fetch = async (address) => {
  const url = new URL(address);
  if (failing && url.href === failOnce) {
    failing = false;
    return { ok: false, status: 503 };
  }
  if (url.origin !== new URL(PAGE).origin || !url.pathname.startsWith("/static/")) return { ok: false, status: 404 };
  const text = readFileSync(new URL(url.pathname.slice(1), studio), "utf8");
  fetched.set(url.href, text);
  return { ok: true, status: 200, text: async () => text };
};
URL.createObjectURL = (blob) => {
  const address = `blob:${PAGE}${made.length}`;
  made.push([address, blob]);
  return address;
};
const { workletModule, SONG_PROCESSOR } = await import(new URL("static/engine/engine.js", studio).href);
const failedFirst = failOnce ? await workletModule().then(() => "loaded", (error) => error.code ?? String(error)) : null;
const entry = await workletModule();
const modules = Object.fromEntries(fetched);
for (const [address, blob] of made) modules[address] = await blob.text();
register(
  "data:text/javascript," +
    encodeURIComponent(`let modules;
export function initialize(data) { modules = data; }
export function resolve(specifier, context, next) {
  return specifier in modules ? { shortCircuit: true, url: specifier } : next(specifier, context);
}
export function load(url, context, next) {
  return url in modules ? { shortCircuit: true, format: "module", source: modules[url] } : next(url, context);
}`),
  { parentURL: import.meta.url, data: modules },
);

// The module a fetched file is loaded as: the blob that is the file with only its import lines pointed elsewhere, or
// the file at its own address when engine.js made no blob of it.
const IMPORT = /^import\s.*\sfrom\s*"[^"]+";?$/;
function loadedAs(address) {
  const lines = fetched.get(address).split("\n");
  const same = made.filter(([blob]) => {
    const pointed = modules[blob].split("\n");
    return pointed.length === lines.length && pointed.every((line, i) => line === lines[i] || (IMPORT.test(line) && IMPORT.test(lines[i])));
  });
  if (same.length > 1) throw new Error(`${address} is loaded as ${same.length} modules`);
  return same.length ? same[0][0] : address;
}

const QUANTUM = 128;
const answers = [];
let quantum = 0; // the quanta rendered so far
const processors = new Map();
// What an audio worklet scope gives a processor module, and no more: the rate, the clock, registration and a port.
globalThis.sampleRate = job.rate;
globalThis.currentTime = 0;
globalThis.registerProcessor = (name, type) => processors.set(name, type);
globalThis.AudioWorkletProcessor = class {
  constructor() {
    this.port = { onmessage: null, postMessage: (data) => answers.push({ quantum, ...data }) };
  }
};
await import(entry);
// The engine module the worklet runs on, for its WAV writer: the same instance, not a second copy
const core = await import(loadedAs(new URL(JSON.parse(job.importmap).imports.spessasynth_core, PAGE).href));

const Song = processors.get(SONG_PROCESSOR);
const processor = new Song();
while (!processor.port.onmessage) await new Promise((resolve) => setTimeout(resolve, 0));
const send = (message) => processor.port.onmessage({ data: message });
const bytes = (encoded) => Uint8Array.from(Buffer.from(encoded, "base64")).buffer;

const frameOf = (seconds) => Math.round(seconds * job.rate);
const voicesOf = (synth) =>
  synth.voices
    .filter((v) => v.isActive)
    .map((v) => ({
      note: v.note?.id ?? -1,
      key: v.midiNote,
      targetKey: v.targetKey,
      tuningCents: v.tuningCents,
      ratio: v.tuningRatio,
      cursor: v.wavetable.cursor,
      sample: v.sampleName,
      start: frameOf(v.startTime),
      release: Number.isFinite(v.releaseStartTime) ? frameOf(v.releaseStartTime) : null,
      released: v.isInRelease ? frameOf(v.startTime) + v.volEnv.releaseStartTimeSamples : null,
      level: v.volEnv.attenuationCb,
      held: v.note?.damperHeld ?? false,
    }));

// Each instance the processor builds is watched from before its first delivery: a candidate is built while a request
// is taken, and delivered to only while the quanta render
const deliveries = [];
const transitions = [];
const spans = [];
// Identify the objects returned by the worklet's own loader without holding them after cancellation.
const banks = [];
const parsed = new WeakMap();
let parses = 0;
const parseBank = core.SoundBankLoader.fromArrayBuffer.bind(core.SoundBankLoader);
core.SoundBankLoader.fromArrayBuffer = (...args) => {
  const bank = parseBank(...args);
  parsed.set(bank, ++parses);
  return bank;
};
const watched = new WeakSet();
function watch() {
  const candidate = processor.candidate;
  if (!candidate || watched.has(candidate.synth)) return;
  const { synth, generation } = candidate;
  watched.add(synth);
  const manager = synth.soundBankManager;
  const loaded = Object.fromEntries(manager.soundBankList.map(({ id, soundBank }) => [id, parsed.get(soundBank)]));
  const record = { generation, loaded, parses };
  banks.push(record);
  const destroy = synth.destroy.bind(synth);
  synth.destroy = () => {
    destroy();
    record.remaining = manager.priorityOrder;
  };
  const process = synth.processMessage.bind(synth);
  synth.processMessage = (data, port, options) => {
    deliveries.push({ generation, frame: frameOf(synth.currentTime), group: options.group, data: Array.from(data), voices: voicesOf(synth) });
    return process(data, port, options);
  };
  const render = synth.process.bind(synth);
  synth.process = (left, right, offset, count, ...rest) => {
    spans.push({ generation, frame: frameOf(synth.currentTime), count });
    return render(left, right, offset, count, ...rest);
  };
  synth.onNoteTransition = ({ time, ...transition }) => transitions.push({ generation, frame: frameOf(time), ...transition });
}

// The sung samples given to the processor, and how many of them the lines of the instance that plays still reach, by any
// field of theirs, after each step
const given = new Set();
const samplesOf = (list) => {
  const samples = Float32Array.from(list);
  given.add(samples);
  return samples;
};
const sungHeld = [];
function heldBy(root) {
  const seen = new Set();
  const todo = [root];
  while (todo.length) {
    const value = todo.pop();
    if (value === null || typeof value !== "object" || seen.has(value)) continue;
    seen.add(value);
    if (ArrayBuffer.isView(value)) continue;
    if (value instanceof Map) todo.push(...value.keys(), ...value.values());
    else todo.push(...(value instanceof Set ? value : Object.values(value)));
  }
  return [...given].filter((samples) => seen.has(samples)).length;
}

const output = []; // one stereo pair of Float32Arrays per quantum
const voices = [];
function render() {
  const left = new Float32Array(QUANTUM);
  const right = new Float32Array(QUANTUM);
  processor.process([], [[left, right]]);
  // The float WAV writer replaces non-finite points with zero. Check the actual output before encoding.
  if (!left.every(Number.isFinite) || !right.every(Number.isFinite)) throw new Error(`Non-finite output in quantum ${quantum}`);
  quantum += 1;
  globalThis.currentTime += QUANTUM / job.rate;
  output.push([left, right]);
  voices.push(processor.live?.playing ? voicesOf(processor.live.synth) : []);
}

for (const step of job.steps) {
  if (step.send?.add)
    send({ ...step.send, add: Object.fromEntries(Object.entries(step.send.add).map(([content, samples]) => [content, samplesOf(samples)])) });
  else if (step.send) send(step.send);
  else if (step.supply) {
    const need = answers.findLast((a) => a.type === "need");
    if (!need) throw new Error("No need to supply");
    const add = Object.fromEntries(need.banks.map((id) => [id, bytes(job.files[id])]));
    // the sung lines it names, by id, as the page copies them (job.vocals: {id: [sample]})
    const vocals = Object.fromEntries((need.vocals ?? []).map((id) => [id, samplesOf(job.vocals[id])]));
    send({ type: "supply", generation: need.generation, add, vocals, ...(need.schedule ? { schedule: job.playback.schedule } : {}) });
  } else if (step.quanta) for (let i = 0; i < step.quanta; i++) render();
  else if (step.until) {
    const seen = answers.length;
    for (let i = 0; i < step.limit && !answers.slice(seen).some((a) => a.type === step.until); i++) render();
    if (!answers.slice(seen).some((a) => a.type === step.until)) throw new Error(`No "${step.until}" in ${step.limit} quanta`);
  } else throw new Error(`Unknown step ${JSON.stringify(step)}`);
  watch();
  sungHeld.push(heldBy(processor.live?.sung));
}

// One stereo output, by the engine's own writer, as it was rendered (not normalized)
const frames = output.length * QUANTUM;
const left = new Float32Array(frames);
const right = new Float32Array(frames);
output.forEach(([l, r], q) => {
  left.set(l, q * QUANTUM);
  right.set(r, q * QUANTUM);
});
writeFileSync(job.wav, Buffer.from(core.AudioFiles.writeWAV([left, right], job.rate, { format: "f32le", normalizeAudio: false })));
writeFileSync(job.result, JSON.stringify({ label: "song-only", rate: job.rate, frames, answers, banks, deliveries, transitions, spans, voices, sung_held: sungHeld, failed_first: failedFirst }));
