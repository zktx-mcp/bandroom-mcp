// Independent player for the studio MIDI and banks. Resolve the browser's
// bare imports without changing any source in the vendored engine.
import { register } from "node:module";
import { readFileSync } from "node:fs";

const vendor = new URL("../bandroom/studio/static/vendor/", import.meta.url);
const imports = {
  "stb-vorbis": new URL("stb-vorbis/index.js", vendor).href,
  fflate: new URL("fflate/browser.js", vendor).href,
};
const hook = `const imports = ${JSON.stringify(imports)};
export function resolve(name, context, next) { return next(imports[name] ?? name, context); }`;
register("data:text/javascript," + encodeURIComponent(hook), import.meta.url);
const { BasicMIDI, BasicPreset, BasicSoundBank, SoundBankLoader, SpessaSynthProcessor, SpessaSynthSequencer } =
  await import(new URL("spessasynth_core/index.js", vendor));

function bankFile(sounds) {
  const bank = SoundBankLoader.fromArrayBuffer(BasicSoundBank.getSampleSoundBankFile());
  for (const [index, [name, program, bankNumber]] of sounds.entries()) {
    const preset = index ? new BasicPreset(bank) : bank.presets[0];
    preset.name = name;
    preset.program = program;
    preset.isGMGSDrum = bankNumber === 128;
    preset.bankMSB = preset.isGMGSDrum ? 0 : bankNumber;
    preset.bankLSB = 0;
    if (index) {
      preset.createZone(bank.instruments[0]);
      bank.addPresets(preset);
    }
  }
  bank.flush();
  return Buffer.from(bank.writeSF2()).toString("base64");
}

const bytes = encoded => Uint8Array.from(Buffer.from(encoded, "base64")).buffer;

async function play({ midi, banks, channel }) {
  const synth = new SpessaSynthProcessor(48000);
  const sources = new Map();
  for (const [file, data] of Object.entries(banks)) {
    const bank = SoundBankLoader.fromArrayBuffer(bytes(data));
    sources.set(bank, file);
    synth.soundBankManager.addSoundBank(bank, file);
  }
  await synth.ready;
  const seq = new SpessaSynthSequencer(synth);
  seq.skipToFirstNoteOn = false;
  seq.loopCount = 0;
  seq.loadNewSongList([BasicMIDI.fromArrayBuffer(bytes(midi))]);

  const states = {};
  const dispatch = seq.processEvent.bind(seq);
  seq.processEvent = (event, track) => {
    dispatch(event, track);
    const c = synth.midiChannels[channel];
    const p = c.preset;
    // Overwrite within a tick, never across ticks, even in the same block.
    // Copy the live values here, before the sequencer can stop and release pedals.
    states[event.ticks] = {
      system: synth.midiParameters.system,
      master: synth.midiParameters.volume,
      reverb: synth.gsReverbProcessor.level,
      sound: p && {
        name: p.name, program: p.program, bank: p.bankMSB, bank_lsb: p.bankLSB,
        soundfont: sources.get(p.parentSoundBank),
      },
      coarse_tuning: c.midiParameters.keyShift,
      bend_range: c.midiParameters.pitchWheelRange,
      pitch_wheel: c.midiParameters.pitchWheel,
      pressure: c.midiParameters.pressure,
      key_pressure: Array.from(c.polyPressures),
      cc: Array.from(c.midiControllers.slice(0, 128), value => value >> 7),
      drums: Object.fromEntries([38, 42].map(key => {
        const drum = c.drumParams[key];
        return [key, { pitch: drum.pitchCoarse, level: drum.level }];
      })),
    };
  };
  // Render into throwaway buffers. The server is free to advance without rendering.
  const left = new Float32Array(128), right = new Float32Array(128);
  seq.play();
  for (let block = 0; !seq.isFinished && !seq.paused; block++) {
    if (block > (seq.duration + 1) * 48000 / 128) throw Error("Sequencer did not finish");
    seq.processTick();
    synth.process(left, right, 0, 128);
  }
  return states;
}

const job = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(job.make ? bankFile(job.make) : await play(job)));
