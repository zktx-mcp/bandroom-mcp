// Independent player for the studio's performance: its banks, loaded in its order with their roles, and its schedule,
// each message handed to the vendored engine in turn with its origin, binding and kit, with neither the studio's
// dispatcher nor its reads. Resolve the browser's bare imports without changing any source in the vendored engine.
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
const { BasicPreset, BasicSoundBank, SoundBankLoader, SpessaSynthProcessor } =
  await import(new URL("spessasynth_core/index.js", vendor));

// The engine's own sample bank, its presets named and numbered as `sounds` give them, all on its one instrument, with
// `generators` sets global values, arrays set local values in zone order. Null removes global generators. The key range
// (generator 43: the highest key in the high byte, the lowest in the low one) is a global range.
function bankFile(sounds, generators = {}, dls = false) {
  const bank = SoundBankLoader.fromArrayBuffer(BasicSoundBank.getSampleSoundBankFile());
  const global = bank.instruments[0].globalZone;
  if (generators === null) global.generators.length = 0;
  else for (const [type, value] of Object.entries(generators)) {
    if (Array.isArray(value))
      value.forEach((n, i) => bank.instruments[0].zones[i].setGenerator(Number(type), n));
    else if (Number(type) === 43) global.keyRange = { min: value & 127, max: value >> 8 };
    else global.setGenerator(Number(type), value);
  }
  for (const [index, [name, program, bankNumber, lsb = 0]] of sounds.entries()) {
    const preset = index ? new BasicPreset(bank) : bank.presets[0];
    preset.name = name;
    preset.program = program;
    preset.isGMGSDrum = bankNumber === 128;
    preset.bankMSB = preset.isGMGSDrum ? 0 : bankNumber;
    preset.bankLSB = lsb;
    if (index) {
      preset.createZone(bank.instruments[0]);
      bank.addPresets(preset);
    }
  }
  bank.flush();
  return Buffer.from(dls ? bank.writeDLS() : bank.writeSF2()).toString("base64");
}

const bytes = encoded => Uint8Array.from(Buffer.from(encoded, "base64")).buffer;

async function play({ schedule, banks, channel }) {
  const synth = new SpessaSynthProcessor(48000);
  while (synth.midiChannels.length < (schedule.channels ?? 16)) synth.createMIDIChannel();
  const files = new Map();
  for (const { id, role, soundfont, data, bank_offset = 0 } of banks) {
    files.set(id, soundfont);
    synth.soundBankManager.addSoundBank(SoundBankLoader.fromArrayBuffer(bytes(data)), id, bank_offset, true, role);
  }
  await synth.ready;

  // The synthesizer's own settings are the dispatcher's to name for the engine; this player has no names for them.
  const { song = {}, parts = {} } = schedule.synthesizer ?? {};
  if (Object.keys(song).length || Object.keys(parts).length || (schedule.beside ?? []).some((item) => item.settings)) throw new Error("This player plays no synthesizer settings");

  // What the file does not have goes in between the messages: each before the message it names, or after the last.
  const steps = [
    ...schedule.messages.map((message, at) => ({ ...message, at, after: 1 })),
    ...(schedule.beside ?? []).map((item) => ({ ...item, at: item.before, after: 0 })),
  ].sort((a, b) => a.at - b.at || a.after - b.after);

  const states = {};
  for (const { tick, data, offset = 0, origin, binding, kit, key, bend, channel: bent } of steps) {
    // A meta event is the file's own: the receiver is never sent one, and what it holds there is read all the same.
    if (!data) synth.pitchWheel(bent, 8192 + bend, key);
    else if (data[0] !== 0xff) synth.processMessage(data, offset, { time: synth.currentTime, origin, binding, kit });
    const c = synth.midiChannels[channel];
    const p = c.preset;
    // Overwrite within a tick, never across ticks.
    states[tick] = {
      system: synth.midiParameters.system,
      master: synth.midiParameters.volume,
      reverb: synth.gsReverbProcessor.level,
      sound: p && {
        name: p.name, program: p.program, bank: p.bankMSB, bank_lsb: p.bankLSB,
        soundfont: files.get(p.soundBankID),
      },
      coarse_tuning: c.midiParameters.keyShift,
      bend_range: c.midiParameters.pitchWheelRange,
      pitch_wheel: c.midiParameters.pitchWheel,
      key_wheels: c.perNotePitch ? Array.from(c.pitchWheels) : null,
      pressure: c.midiParameters.pressure,
      key_pressure: Array.from(c.polyPressures),
      cc: Array.from(c.midiControllers.slice(0, 128), value => value >> 7),
      drums: Object.fromEntries([38, 42].map(key => {
        const drum = c.drumParams[key];
        return [key, { pitch: drum.pitchCoarse, level: drum.level }];
      })),
    };
  }
  return states;
}

const job = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(job.make ? bankFile(job.make, job.generators, job.dls) : await play(job)));
