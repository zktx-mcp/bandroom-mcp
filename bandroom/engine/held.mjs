// The server's engine run: one studio performance through the vendored engine file, the same spessasynth_core the
// studio's audio worklet loads, found by the same import map (studio/static/vendor/imports.json).
//
// It decides nothing. It loads the banks it is given, in the order given; dispatches the MIDI it is given with the
// engine's own sequencer; advances the engine's clock without making samples; and after the events of each tick are
// dispatched reads what the engine holds: before the first event of the next tick, and for the last tick before the
// sequencer's own stop. Before the first event it reads what the engine starts with. It picks fields and does not
// interpret them.
//
// Input on stdin: one line of JSON {"rate", "midi": byte count, "banks": [{"id", "size"}]}, then the MIDI's bytes and
// each bank's bytes, in that order. Output on stdout: JSON {"duration", "ticks": [[tick, held], ...]}: first the start
// (tick -1), then one row per dispatched tick in time order. Each row's held state carries only what changed since
// the row before it (the start, everything): "song" (system, master and effect parameters) and "channels" by index (the snapshot's fields,
// the preset the engine assigned with the bank it came from, and per-key pressure).

import { register } from "node:module";
import { readFileSync } from "node:fs";
import { SEQUENCER_START } from "../studio/static/engine/sequencer.js";

const studio = new URL("../studio/", import.meta.url);
const imports = JSON.parse(readFileSync(new URL("static/vendor/imports.json", studio), "utf8"));
const files = Object.fromEntries(Object.entries(imports).map(([name, path]) => [name, new URL(path.replace(/^\//, ""), studio).href]));
const hook = `const files = ${JSON.stringify(files)};
export function resolve(name, context, next) { return next(files[name] ?? name, context); }`;
register("data:text/javascript," + encodeURIComponent(hook), import.meta.url);
const { BasicMIDI, SPESSA_BUFSIZE, SoundBankLoader, SpessaSynthProcessor, SpessaSynthSequencer } = await import("spessasynth_core");

const input = readFileSync(0);
const end = input.indexOf(10);
const job = JSON.parse(input.subarray(0, end).toString("utf8"));
let at = end + 1;
const take = (size) => {
  const part = input.subarray(at, at + size);
  at += size;
  return part.buffer.slice(part.byteOffset, part.byteOffset + part.byteLength);
};
const midi = BasicMIDI.fromArrayBuffer(take(job.midi));

const synth = new SpessaSynthProcessor(job.rate);
for (const bank of job.banks) synth.soundBankManager.addSoundBank(SoundBankLoader.fromArrayBuffer(take(bank.size)), bank.id);
await synth.ready;
// the id a loaded bank was given, as the engine's own list holds it
const bankId = (loaded) => synth.soundBankManager.soundBankList.find((entry) => entry.soundBank === loaded)?.id ?? null;
const sequencer = Object.assign(new SpessaSynthSequencer(synth), SEQUENCER_START);
sequencer.loadNewSongList([midi]);

const plain = (value) => (ArrayBuffer.isView(value) ? Array.from(value) : value);
const json = (value) => JSON.stringify(value, (_, v) => plain(v));

function held() {
  const s = synth.getSnapshot();
  const song = {
    midiParameters: s.midiParameters, systemParameters: s.systemParameters,
    effects: {
      gsReverb: s.gsReverbProcessor, gsChorus: s.gsChorusProcessor, gsDelay: s.gsDelayProcessor, gsEq: s.gsEqualizerProcessor,
      gsInsertion: s.gsInsertionBlock, xgReverb: s.xgReverbBlock, xgChorus: s.xgChorusBlock, xgVariation: s.xgVariationBlock,
      xgInsertion: s.xgInsertionBlocks,
    },
  };
  const channels = s.midiChannels.map((c, i) => {
    const live = synth.midiChannels[i];
    const p = live.preset;
    return {
      patch: c.patch, midiControllers: c.midiControllers, pitchWheels: c.pitchWheels, midiParameters: c.midiParameters,
      systemParameters: c.systemParameters, drumChannel: c.drumChannel, ...(c.drumChannel ? { drumParams: c.drumParams } : {}),
      preset: p ? { name: p.name, program: p.program, bankMSB: p.bankMSB, bankLSB: p.bankLSB, isGMGSDrum: p.isGMGSDrum, bank: bankId(p.parentSoundBank) } : null,
      polyPressures: live.polyPressures,
    };
  });
  return { song: json(song), channels: channels.map(json) };
}

const rows = [];
let last = { song: null, channels: [] };
let tick = null; // the tick whose events were dispatched last; null before the first event and after the end
function observe() {
  const now = held();
  const changed = {};
  if (now.song !== last.song) changed.song = JSON.parse(now.song);
  const channels = {};
  now.channels.forEach((text, i) => {
    if (text !== last.channels[i]) channels[i] = JSON.parse(text);
  });
  if (Object.keys(channels).length) changed.channels = channels;
  rows.push([tick, changed]);
  last = now;
}
const dispatch = sequencer.processEvent;
let started = false;
sequencer.processEvent = (event, track) => {
  if (!started) {
    started = true;
    tick = -1;
    observe(); // the start: what the engine holds before the song's first event
  } else if (tick !== null && event.ticks !== tick) observe();
  dispatch.call(sequencer, event, track);
  tick = event.ticks;
};
const finish = sequencer.songIsFinished;
sequencer.songIsFinished = (...args) => {
  if (tick !== null && tick >= 0) observe();
  tick = null;
  return finish.apply(sequencer, args);
};

sequencer.play();
for (let blocks = 0; !sequencer.isFinished && !sequencer.paused; blocks++) {
  if (blocks > ((sequencer.duration + 1) * job.rate) / SPESSA_BUFSIZE) throw new Error("The sequencer did not reach the end of the song");
  sequencer.processTick();
  synth.currentTime += SPESSA_BUFSIZE * synth.sampleTime;
}
if (tick !== null && tick >= 0) observe(); // a song the sequencer left without its own stop
process.stdout.write(JSON.stringify({ duration: sequencer.duration, ticks: rows }));
