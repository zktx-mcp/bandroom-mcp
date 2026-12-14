// Download the song as an RMIDI file (.rmi): the MIDI with a soundfont inside
// that holds the sounds the song uses, so it plays with them wherever it is
// opened. The server gives, from one read, the MIDI and, for each sound, the
// preset the synthesizer assigned in the studio's performance, the bank it came
// from and the numbers its copy takes (bandroom/core/exports.py rmidi_plan);
// this copies those presets and builds the file. It resolves no sound itself.

import { BasicMIDI, BasicSoundBank, MIDIPatchTools, SoundBankCloner, SoundBankLoader } from "spessasynth_core";
import { api, bankBytes, fromBase64, showError } from "./app.js";

const $ = (id) => document.getElementById(id);

// A bank as the synthesizer held it: its soundfont at its bank LSB, refused when the file is not the one it read.
async function heldBank(bank) {
  const buffer = await bankBytes(bank);
  if (buffer === null) throw { code: "SOUNDFONT_CHANGED", message: `${bank.soundfont} changed since the studio read it`, hint: "Download again." };
  return SoundBankLoader.fromArrayBuffer(buffer);
}

// The preset the synthesizer assigned, by its name and numbers in that bank (the numbers as the engine compares them).
function heldPreset(source, wanted) {
  const preset = source.presets.find((p) => p.name === wanted.name && MIDIPatchTools.matches(p, wanted));
  if (!preset) throw { code: "SOUNDFONT_CHANGED", message: `${wanted.name} is not in the soundfont the studio read`, hint: "Download again." };
  return preset;
}

export async function buildRmidi(progress) {
  const plan = await api("/api/rmidi");
  const midiData = fromBase64(plan.midi); // the MIDI the plan's numbers are for
  await BasicSoundBank.ready; // the decoder for compressed (.sf3) samples
  const bank = new BasicSoundBank();
  bank.soundBankInfo.name = plan.title;
  const byBank = Map.groupBy(plan.sounds, (s) => s.bank.id);
  for (const sounds of byBank.values()) {
    progress(`reading ${sounds[0].bank.soundfont}`);
    const source = await heldBank(sounds[0].bank);
    // One copy session per soundfont: two soundfonts' elements with the same name stay apart.
    const cloner = new SoundBankCloner(bank, { reuseByName: false, reuseChildren: "none", addToBank: true });
    for (const s of sounds) {
      const copy = cloner.clonePreset(heldPreset(source, s.preset));
      // the numbers the MIDI inside selects the sound by, as the build chose them: applied as handed
      copy.program = s.to_program;
      copy.bankMSB = s.to_bank;
      copy.bankLSB = s.to_bank_lsb;
      copy.isGMGSDrum = s.drums;
    }
  }
  bank.flush();
  progress("keeping only the notes the song plays");
  const midi = BasicMIDI.fromArrayBuffer(midiData, "song.mid");
  bank.trim(midi.getUsedProgramsAndKeys(bank));
  progress("writing");
  const rmidi = midi.writeRMIDI(bank.writeSF2(), { soundBank: bank, metadata: { name: plan.title, software: "Bandroom" } });
  return { data: rmidi, name: plan.title };
}

$("download-rmidi").addEventListener("click", async () => {
  const button = $("download-rmidi");
  const label = button.textContent;
  button.disabled = true;
  try {
    const { data, name } = await buildRmidi((text) => (button.textContent = text + "…"));
    const url = URL.createObjectURL(new Blob([data], { type: "audio/rmid" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${name.replace(/[\\/:*?"<>|]/g, "_") || "song"}.rmi`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
    showError(null, "rmidi");
  } catch (err) {
    showError(err, "rmidi");
  } finally {
    button.textContent = label;
    button.disabled = false;
  }
});
