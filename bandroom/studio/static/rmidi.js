// Download the song as an RMIDI file (.rmi): the MIDI with a soundfont inside
// that holds the sounds the song uses, so it plays with them wherever it is
// opened. The server says which sounds to copy from which soundfont and where
// each goes (bandroom/export/rmidi.py); this builds the soundfont and the file.

import { BasicMIDI, BasicSoundBank, SoundBankCloner, SoundBankLoader } from "spessasynth_core";
import { showError } from "./app.js";

const $ = (id) => document.getElementById(id);

async function get(path, kind = "json") {
  const res = await fetch(path, { cache: "no-store" });
  if (!res.ok) throw (await res.json()).error;
  return kind === "json" ? res.json() : res.arrayBuffer();
}

// The preset a sound names in its soundfont, or the one the synthesizer would play for it.
function findPreset(source, s) {
  return (
    source.presets.find((p) => p.program === s.program && p.isGMGSDrum === s.drums && p.bankLSB === 0 && (s.drums || p.bankMSB === s.bank)) ??
    source.getPreset({ program: s.program, bankMSB: s.drums ? 0 : s.bank, bankLSB: 0, isGMGSDrum: s.drums }, "gs")
  );
}

export async function buildRmidi(progress) {
  const plan = await get("/api/rmidi");
  const midiData = await get("/api/rmidi.mid", "bytes");
  await BasicSoundBank.ready; // the decoder for compressed (.sf3) samples
  const bank = new BasicSoundBank();
  bank.soundBankInfo.name = plan.title;
  const byFont = Map.groupBy(plan.sounds, (s) => s.soundfont);
  for (const [soundfont, sounds] of byFont) {
    progress(`reading ${soundfont}`);
    const source = SoundBankLoader.fromArrayBuffer(await get(`/api/soundfont?soundfont=${encodeURIComponent(soundfont)}`, "bytes"));
    // One copy session per soundfont: two soundfonts' elements with the same name stay apart.
    const cloner = new SoundBankCloner(bank, { reuseByName: false, reuseChildren: "none", addToBank: true });
    for (const s of sounds) {
      const copy = cloner.clonePreset(findPreset(source, s));
      copy.program = s.to_program;
      copy.bankMSB = s.drums ? 0 : s.to_bank;
      copy.bankLSB = 0;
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
