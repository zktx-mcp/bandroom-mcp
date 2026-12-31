// The same browser import map resolves Core for both server readers. No sound is rendered on file intake.
import { register } from "node:module";
import { readFileSync } from "node:fs";

const studio = new URL("../studio/", import.meta.url);
const imports = JSON.parse(readFileSync(new URL("static/vendor/imports.json", studio), "utf8"));
const files = Object.fromEntries(Object.entries(imports).map(([name, path]) => [name, new URL(path.replace(/^\//, ""), studio).href]));
const hook = `const files = ${JSON.stringify(files)};
export function resolve(name, context, next) { return next(files[name] ?? name, context); }`;
register("data:text/javascript," + encodeURIComponent(hook), import.meta.url);
export const core = await import("spessasynth_core");
const { BasicMIDI, SoundBankLoader, SoundBankManager } = core;

export function unpack(bytes) {
  const input = Uint8Array.from(bytes).buffer;
  const { data, bank, dbnk } = BasicMIDI.extractRMIDI(input);
  // Core alone resolves omitted DBNK, including legacy DLS files. Its SMF playback projection is not the score.
  const offset = bank ? dbnk ?? BasicMIDI.fromArrayBuffer(input).bankOffset : 0;
  return { size: data.length, offset, bytes: bank ? Buffer.concat([data, new Uint8Array(bank)]) : data };
}

export function presets(bytes, offset = 0) {
  const bank = SoundBankLoader.fromArrayBuffer(Uint8Array.from(bytes).buffer);
  const { name, copyright } = bank.soundBankInfo;
  let headers = bank.presets;
  if (offset) {
    const manager = new SoundBankManager(() => {});
    manager.addSoundBank(bank, "embedded", offset);
    headers = manager.selectablePresetList;
  }
  return { name, copyright, sounds: headers.map(p => [p.name, p.program, p.isGMGSDrum ? 128 : p.bankMSB, p.bankLSB]) };
}
