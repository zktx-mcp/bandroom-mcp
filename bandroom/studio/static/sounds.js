// Choosing a track's sound: every soundfont under soundfonts/ (folders too) on
// the left, the chosen soundfont's sounds on the right, with search and a
// preview note. The choice goes to the server as the person, like any track change.

import { showError, studio } from "./app.js";

const $ = (id) => document.getElementById(id);

// General MIDI families, eight programs each, for grouping a soundfont's sounds.
const FAMILIES = ["Piano", "Chromatic percussion", "Organ", "Guitar", "Bass", "Strings", "Ensemble", "Brass",
  "Reed", "Pipe", "Synth lead", "Synth pad", "Synth effects", "Ethnic", "Percussive", "Sound effects"];

let track = null; // the track whose sound is being chosen
let soundfonts = []; // the list from /api/soundfonts
let shown = null; // the soundfont whose sounds are listed
let picked = null; // the sound picked in the list, not applied yet
const soundsOf = new Map(); // soundfont -> its sounds, read once

async function getJson(path) {
  const res = await fetch(path, { cache: "no-store" });
  const data = await res.json();
  if (!res.ok) throw data.error;
  return data;
}

studio.openSoundPicker = async (t) => {
  track = t;
  picked = null;
  $("sounds-title").textContent = `Sound for ${t.track}`;
  $("sounds-search").value = "";
  $("sounds-dialog").showModal();
  try {
    soundfonts = (await getJson("/api/soundfonts")).soundfonts;
    const current = soundfonts.find((f) => f.soundfont === t.soundfont) ?? soundfonts.find((f) => f.default) ?? soundfonts[0];
    renderSoundfonts();
    if (current) await showSoundfont(current.soundfont);
    $("sounds-search").focus();
  } catch (err) {
    $("sounds-list").textContent = err.message ?? String(err);
  }
};

function renderSoundfonts() {
  const list = $("sounds-fonts");
  list.replaceChildren();
  let folder = null;
  for (const f of soundfonts) {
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
    item.setAttribute("aria-pressed", String(f.soundfont === shown));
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

async function showSoundfont(soundfont) {
  shown = soundfont;
  renderSoundfonts();
  if (!soundsOf.has(soundfont)) {
    $("sounds-list").textContent = "reading…";
    soundsOf.set(soundfont, (await getJson(`/api/sounds?soundfont=${encodeURIComponent(soundfont)}`)).sounds);
  }
  renderSounds();
}

function isCurrent(s) {
  const sameFont = (shown === track.soundfont) || (!track.soundfont && soundfonts.find((f) => f.soundfont === shown)?.default);
  return sameFont && s.program === track.program && s.drums === track.drums && (s.drums || s.bank === (track.bank ?? 0));
}

function renderSounds() {
  const query = $("sounds-search").value.trim().toLowerCase();
  const sounds = (soundsOf.get(shown) ?? []).filter((s) => s.drums === track.drums && (!query || s.name.toLowerCase().includes(query)));
  const list = $("sounds-list");
  list.replaceChildren();
  if (!sounds.length) {
    list.textContent = track.drums ? "No drum kits here." : "No sounds here.";
    return;
  }
  let group = null;
  let current = null;
  for (const s of sounds) {
    const name = s.drums ? "Drum kits" : FAMILIES[Math.floor(s.program / 8)];
    if (name !== group) {
      group = name;
      const head = document.createElement("div");
      head.className = "sounds-group";
      head.textContent = name;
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
  picked = s;
  $("sounds-use").disabled = false;
  renderSounds();
  try {
    await studio.previewSound({ soundfont: isDefault(shown) ? null : shown, ...s });
    showError(null, "sound");
  } catch (err) {
    showError(err, "sound");
  }
}

const isDefault = (soundfont) => !!soundfonts.find((f) => f.soundfont === soundfont)?.default;

async function apply() {
  if (!picked) return;
  const body = { track: track.track };
  if (isDefault(shown)) {
    // the default soundfont: a General MIDI sound by its number, any other by its name
    body.instrument = !picked.drums && !picked.bank ? picked.program : picked.drums && picked.program === 0 ? "drums" : picked.name;
  } else {
    body.instrument = picked.name;
    body.soundfont = shown;
  }
  $("sounds-use").disabled = true;
  try {
    const res = await fetch("/api/track", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json();
    if (!res.ok) throw data.error;
    showError(data.export_warning ?? null, "track");
    $("sounds-dialog").close();
    await studio.reload(); // show and play the new sound now
  } catch (err) {
    showError(err, "track");
    $("sounds-use").disabled = false;
  }
}

$("sounds-search").addEventListener("input", renderSounds);
$("sounds-search").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && picked) apply();
});
$("sounds-use").addEventListener("click", apply);
$("sounds-cancel").addEventListener("click", () => $("sounds-dialog").close());
