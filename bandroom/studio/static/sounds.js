// Choosing a track's sound: every soundfont under soundfonts/ (folders too) on
// the left, the chosen soundfont's sounds on the right, with search and a
// preview note. The choice goes to the server as the person, like any track
// change, by its numbers in the soundfont it was picked from.

import { api, change, showError, soundHere, studio, trackWithId } from "./app.js";

const $ = (id) => document.getElementById(id);

// The picker while it is open: the track (its id: what it is in the song as it is now), the soundfonts listed, the
// one whose sounds are shown and the list shown (the sounds with the content they were read from: {soundfont, sha256,
// bank_id, bank_lsb, sounds}; a soundfont the studio gives no bank LSB has neither bank_id nor bank_lsb), the sound
// picked there (not applied yet) and whether the choice is being sent. Reset in one place, when the picker opens.
let picker = null;
// a soundfont as the synthesizer loads it, by its bank's id (its content and the bank LSB the studio gives it:
// "<path>@<sha256>#<bank_lsb>") -> the list read from it, read once. The list carries both, so a soundfont given
// another bank LSB is read again. A soundfont given no bank LSB has no id: its list is read each time it is shown.
const soundsOf = new Map();
const pickedTrack = () => trackWithId(picker.track);

studio.openSoundPicker = async (t) => {
  picker = { track: t.id, soundfonts: [], shown: null, list: null, picked: null, sending: false };
  $("sounds-title").textContent = $("sounds-title").title = `Sound for ${t.track}`;
  $("sounds-search").value = "";
  $("sounds-fonts").replaceChildren();
  $("sounds-list").textContent = "reading…";
  renderUse();
  $("sounds-dialog").showModal();
  try {
    picker.soundfonts = (await api("/api/soundfonts")).soundfonts;
    // the soundfont of the sound the track plays where the playhead is (the written one when that cannot be read)
    const track = pickedTrack(); // as the song is now, after the wait
    const font = track && soundHere(track).soundfont;
    const current = picker.soundfonts.find((f) => font && f.soundfont === font) ?? picker.soundfonts.find((f) => f.default) ?? picker.soundfonts[0];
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
  picker.list = null;
  picker.picked = null;
  renderUse();
  renderSoundfonts();
  const listed = picker.soundfonts.find((f) => f.soundfont === soundfont);
  let read = listed?.bank_id && soundsOf.get(listed.bank_id);
  if (!read) {
    $("sounds-list").textContent = "reading…";
    try {
      read = await api(`/api/sounds?soundfont=${encodeURIComponent(soundfont)}`); // the sounds with the content they are of
    } catch (err) {
      if (picker.shown === soundfont) $("sounds-list").textContent = err.message ?? String(err);
      return;
    }
    if (read.bank_id) soundsOf.set(read.bank_id, read);
    if (listed) Object.assign(listed, { sha256: read.sha256, bank_lsb: read.bank_lsb, bank_id: read.bank_id }); // the bank shown is the one read
  }
  if (picker.shown !== soundfont) return; // the picker moved on meanwhile
  picker.list = read;
  renderSounds();
}

// Whether a sound listed is the one the track plays where the playhead is: the server marks the preset the synthesizer
// assigned and each sound offered from a soundfont the studio gives a bank LSB alike (by the bank's id, the sound's
// name and its numbers there), whether or not the performance loads that bank; a sound with no mark is never the one.
function isCurrent(s) {
  const now = soundHere(pickedTrack()).sound;
  return !!now?.mark && now.mark === s.mark;
}

// The sound the current mark is drawn for, as a key: the mark is redrawn when the playhead or the song changes it.
const markedNow = () => {
  const track = pickedTrack();
  return JSON.stringify(track ? soundHere(track).sound : null);
};

studio.onSounding = () => {
  if (picker?.list && $("sounds-dialog").open && markedNow() !== picker.marked) renderSounds();
};

function renderSounds() {
  const { list: shown, picked } = picker;
  const track = pickedTrack();
  picker.marked = markedNow();
  const list = $("sounds-list");
  if (!track) {
    list.textContent = "The track is no longer in the song.";
    return;
  }
  if (!shown) return; // still reading
  const query = $("sounds-search").value.trim().toLowerCase();
  const sounds = shown.sounds.filter((s) => s.drums === track.drums && (!query || s.name.toLowerCase().includes(query)));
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
    const { bank_id: id, soundfont, sha256, bank_lsb } = picker.list;
    await studio.previewSound({ ...s, source: { id, soundfont, sha256, bank_lsb } }); // from the content the list was read from
    showError(null, "sound");
  } catch (err) {
    showError(err, "sound");
  }
}

// The picked sound by its numbers in the soundfont it was picked from, as the server lists them (``instrument``); the
// server decides what that sound is.
async function apply() {
  const { track, list: shown, picked } = picker;
  if (!picked || picker.sending) return;
  picker.sending = true;
  renderUse();
  await change("/api/track", { track, instrument: picked.instrument, soundfont: shown.soundfont }, "track", () => $("sounds-dialog").close()); // the track by its id
  picker.sending = false;
  renderUse();
}

$("sounds-search").addEventListener("input", renderSounds);
$("sounds-search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") apply();
});
$("sounds-use").addEventListener("click", apply);
$("sounds-cancel").addEventListener("click", () => $("sounds-dialog").close());
