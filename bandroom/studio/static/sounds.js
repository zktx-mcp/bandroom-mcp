// Choosing a track's sound: every soundfont under soundfonts/ (folders too) on
// the left, the chosen soundfont's sounds on the right, with search and a
// preview note. The choice goes to the server as the person, like any track
// change, by its numbers in the soundfont it was picked from.

import { api, change, showError, studio } from "./app.js";

const $ = (id) => document.getElementById(id);

// The picker while it is open: the track, the soundfonts listed, the one whose sounds are shown, the sound picked
// there (not applied yet) and whether the choice is being sent. Reset in one place, when the picker opens.
let picker = null;
const soundsOf = new Map(); // a soundfont as it is now (its path and when it changed) -> its sounds, read once
const fileOf = (soundfont) => `${soundfont}@${picker.soundfonts.find((f) => f.soundfont === soundfont)?.modified}`;

studio.openSoundPicker = async (t) => {
  picker = { track: t, soundfonts: [], shown: null, picked: null, sending: false };
  $("sounds-title").textContent = $("sounds-title").title = `Sound for ${t.track}`;
  $("sounds-search").value = "";
  $("sounds-fonts").replaceChildren();
  $("sounds-list").textContent = "reading…";
  renderUse();
  $("sounds-dialog").showModal();
  try {
    picker.soundfonts = (await api("/api/soundfonts")).soundfonts;
    const current = picker.soundfonts.find((f) => f.soundfont === t.soundfont) ?? picker.soundfonts.find((f) => f.default) ?? picker.soundfonts[0];
    renderSoundfonts();
    if (current) await showSoundfont(current.soundfont);
    $("sounds-search").focus();
  } catch (err) {
    $("sounds-list").textContent = err.message ?? String(err);
  }
};

function renderUse() {
  $("sounds-use").disabled = !picker?.picked || picker.sending;
}

function renderSoundfonts() {
  const list = $("sounds-fonts");
  list.replaceChildren();
  let folder = null;
  for (const f of picker.soundfonts) {
    if (f.folder !== folder) {
      folder = f.folder;
      const head = document.createElement("div");
      head.className = "sounds-folder";
      head.textContent = folder ? `${folder}/` : "soundfonts/";
      list.append(head);
    }
    const item = document.createElement("button");
    item.type = "button";
    item.className = "sounds-font";
    item.setAttribute("aria-pressed", String(f.soundfont === picker.shown));
    const file = f.soundfont.split("/").pop();
    const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
    const counts = f.error ? "cannot be read" : plural(f.sounds, "sound") + (f.drum_kits ? `, ${plural(f.drum_kits, "drum kit")}` : "");
    item.innerHTML = `<span class="sounds-font-name"></span><span class="hint"></span>`;
    item.firstChild.textContent = f.name + (f.default ? " (default)" : "");
    item.lastChild.textContent = `${file} · ${counts}`;
    item.title = [f.soundfont, f.copyright ? `© ${f.copyright}` : "", f.error ?? ""].filter(Boolean).join("\n");
    item.disabled = !!f.error;
    item.onclick = () => showSoundfont(f.soundfont);
    list.append(item);
  }
}

// Show a soundfont's sounds. A sound picked in another soundfont is let go: the pick is always one of the sounds shown.
async function showSoundfont(soundfont) {
  picker.shown = soundfont;
  picker.picked = null;
  renderUse();
  renderSoundfonts();
  const file = fileOf(soundfont); // before the wait: the picker may be another one after it
  if (!soundsOf.has(file)) {
    $("sounds-list").textContent = "reading…";
    try {
      soundsOf.set(file, (await api(`/api/sounds?soundfont=${encodeURIComponent(soundfont)}`)).sounds);
    } catch (err) {
      if (picker.shown === soundfont) $("sounds-list").textContent = err.message ?? String(err);
      return;
    }
  }
  if (picker.shown === soundfont) renderSounds();
}

function isCurrent(s) {
  const { track, shown } = picker;
  const sameFont = shown === track.soundfont || (!track.soundfont && picker.soundfonts.find((f) => f.soundfont === shown)?.default);
  // numbers with a bank LSB are never a soundfont's sound (the server's rule in tracks._instrument_item)
  return sameFont && !track.bank_lsb && s.program === track.program && s.drums === track.drums && (s.drums || s.bank === (track.bank ?? 0));
}

function renderSounds() {
  const { track, shown, picked } = picker;
  const query = $("sounds-search").value.trim().toLowerCase();
  const sounds = (soundsOf.get(fileOf(shown)) ?? []).filter((s) => s.drums === track.drums && (!query || s.name.toLowerCase().includes(query)));
  const list = $("sounds-list");
  list.replaceChildren();
  if (!sounds.length) {
    list.textContent = track.drums ? "No drum kits here." : "No sounds here.";
    return;
  }
  let group = null;
  let current = null;
  for (const s of sounds) {
    if (s.group !== group) {
      group = s.group;
      const head = document.createElement("div");
      head.className = "sounds-group";
      head.textContent = group;
      list.append(head);
    }
    const row = document.createElement("button");
    row.type = "button";
    row.className = "sounds-row";
    row.setAttribute("aria-pressed", String(picked === s));
    if (isCurrent(s)) {
      row.classList.add("current");
      row.title = "The track's sound now";
      current = row;
    }
    row.innerHTML = `<span></span><span class="hint"></span>`;
    row.firstChild.textContent = s.name;
    row.lastChild.textContent = s.drums ? `program ${s.program}` : `program ${s.program}${s.bank ? ` · bank ${s.bank}` : ""}`;
    row.title ||= "Click to hear it; double-click to use it";
    row.onclick = () => pick(s);
    row.ondblclick = () => apply();
    list.append(row);
  }
  if (current && !picked && !query) current.scrollIntoView({ block: "center" });
}

async function pick(s) {
  picker.picked = s;
  renderUse();
  renderSounds();
  try {
    await studio.previewSound({ soundfont: picker.shown, ...s });
    showError(null, "sound");
  } catch (err) {
    showError(err, "sound");
  }
}

// The picked sound by its numbers in the soundfont it was picked from; the server decides what that sound is.
async function apply() {
  const { track, shown, picked } = picker;
  if (!picked || picker.sending) return;
  picker.sending = true;
  renderUse();
  const instrument = picked.drums ? { program: picked.program, drums: true } : { program: picked.program, bank: picked.bank };
  await change("/api/track", { track: track.track, instrument, soundfont: shown }, "track", () => $("sounds-dialog").close());
  picker.sending = false;
  renderUse();
}

$("sounds-search").addEventListener("input", renderSounds);
$("sounds-search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") apply();
});
$("sounds-use").addEventListener("click", apply);
$("sounds-cancel").addEventListener("click", () => $("sounds-dialog").close());
