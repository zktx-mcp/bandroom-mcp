// Choosing a track's sound: every soundfont under resources/ (folders too) on
// the left, the chosen soundfont's sounds on the right, with search and a
// preview note. The choice goes to the server as the person, like any track
// change, by its numbers in the soundfont it was picked from.

import { api, change, offer, projectQuery, skipsStartingInstrument, soundsHere, studio, trackWithId } from "./app.js";

const $ = (id) => document.getElementById(id);

// The picker while it is open: the track (its id: what it is in the song as it is now) and the project it is of (the
// song's when the picker opened), the soundfonts listed, the one whose sounds are shown and the list shown (the sounds
// with the content they were read from: {soundfont, sha256, bank_id, sounds}), the sound picked there (not applied yet)
// and what became of the choice sent (``sent``), and the track's name its heading gives (``renderTitle``). Reset in one place,
// when the picker opens.
// The whole choice is of that project: the lists it reads (soundfonts, sounds) name it (the server answers only for
// it), the track is found only while it is the project served and shown (``studio.isCurrent``), and the picker closes
// once another one is known ("project" event). It opens only while the song shown can be worked on (app.js
// ``offerHeads``), and its rows and Use are offered only while they can be used (``rowsWhy``; Use also not while the
// song is asked to play: ``useWhy``). A soundfont's bytes for
// a preview are asked for by path and used only when their content is the one the list named (``bankBytes``).
let picker = null;
// a soundfont as the synthesizer loads it, by its bank's id (its path and content: "<path>@<sha256>") -> the list
// read from it, read once: a soundfont replaced under the same path is read again, and one the project has since been
// told is General MIDI, or is not (``general_midi``), too, as its groups are other ones then.
const soundsOf = new Map();
const listKept = (listed) => {
  const kept = listed?.bank_id && soundsOf.get(listed.bank_id);
  return kept && kept.general_midi === listed.general_midi ? kept : null;
};
const pickedTrack = () => picker && studio.isCurrent(picker.project) ? trackWithId(picker.track) : null;
const dialog = $("sounds-dialog");
const active = (owner) => picker === owner && dialog.open;
const tell = (message) => { $("sounds-status").textContent = message; };

function stopPick() {
  picker.preview?.abort();
  picker.preview = null;
  tell("");
}

function release() {
  if (!picker) return;
  stopPick();
  picker.read?.abort();
  picker = null;
}

function closePicker() {
  release();
  dialog.close();
}

dialog.addEventListener("cancel", release);
dialog.addEventListener("close", () => { if (!dialog.open) release(); });
document.addEventListener("project", () => { if (picker && !studio.isCurrent(picker.project)) closePicker(); });

studio.openSoundPicker = async (t, project) => {
  release();
  const owner = picker = { track: t.id, project, soundfonts: [], shown: null, list: null, picked: null, sent: null,
    edit: Symbol("instrument"), read: new AbortController() };
  tell("");
  renderTitle(t.track);
  $("sounds-search").value = "";
  $("sounds-fonts").replaceChildren();
  $("sounds-list").textContent = "reading…";
  renderUse();
  $("sounds-dialog").showModal();
  try {
    const result = await api(`/api/soundfonts?${projectQuery(owner.project)}`, undefined, owner.read.signal);
    if (!active(owner)) return;
    owner.soundfonts = result.soundfonts;
    // the soundfont of a sound the track plays where the playhead is (the written one when none can be read)
    const track = pickedTrack(); // as the song is now, after the wait
    const font = track && ((soundsHere(track) ?? []).find(({ sound }) => sound?.soundfont)?.sound.soundfont ?? track.soundfont);
    const current = picker.soundfonts.find((f) => font && f.soundfont === font) ?? picker.soundfonts.find((f) => f.default) ?? picker.soundfonts[0];
    renderSoundfonts();
    if (current) await showSoundfont(current.soundfont);
    else $("sounds-list").textContent = "No soundfont in resources/."; // listed whole: a folder not listed is a row
    if (active(owner)) $("sounds-search").focus();
  } catch (err) {
    if (!active(owner)) return;
    $("sounds-list").textContent = err.message ?? String(err);
  }
};

const searchText = () => $("sounds-search").value.trim().toLowerCase();
const matches = (sound, track, query) => sound.drums === track.drums && (!query || sound.name.toLowerCase().includes(query));

// What became of the choice sent from this picker (``sent``): its answer still to come, or none came (app.js ``change``:
// UNCONFIRMED), so it may or may not be saved and is not sent again from here. A refused one is not kept: the person may
// choose again. A saved one closes the picker.
const SENT = {
  waiting: "The sound is being saved.",
  unconfirmed: "The sound may have been saved: no answer came. Reload and check the song before choosing again.",
};
// Why the soundfonts and sounds listed cannot be chosen, heard or used now, or null when they can: what became of the
// choice sent, or the song shown cannot be worked on (app.js ``studio.readiness``: the lists, the bytes and the change
// are the server's). Searching the list shown stays.
const rowsWhy = () => SENT[picker?.sent] ?? studio.readiness();
// Use, double-click and Enter all change the same starting setting. Preview is independent.
const useWhy = () => rowsWhy() ?? studio.lockReason() ?? (skipsStartingInstrument(pickedTrack())
  ? "Preview only. This track skips its starting instrument setting. Ask your assistant to edit the MIDI."
  : studio.playState?.() ? "Stop the song to use another sound." : null);

function eligible(sound) {
  const track = pickedTrack();
  return sound && track && !rowsWhy() && picker.list?.sounds.includes(sound) && matches(sound, track, searchText());
}

function renderUse() {
  const why = useWhy();
  $("sounds-use").disabled = !!why || !eligible(picker?.picked);
  $("sounds-use").title = why ?? "";
  const hint = why ?? "Use this sound or double-click to set the starting instrument. If the file changes, reopen the list.";
  if ($("sounds-hint").textContent !== hint) $("sounds-hint").textContent = hint;
}

// The rows offered as the lists are drawn, the choice is sent or answered and the readiness changes: off with why (a
// soundfont that cannot be read keeps its own).
function offerRows() {
  const why = rowsWhy();
  for (const item of $("sounds-fonts").querySelectorAll(".sounds-font")) if (!item.dataset.error) offer(item, why);
  for (const row of $("sounds-list").querySelectorAll(".sounds-row")) offer(row, why);
  renderUse();
}
// and when the song starts or stops being asked to play (``useWhy``)
for (const event of ["readiness", "transport"]) document.addEventListener(event, () => {
  if (picker && dialog.open) offerRows();
});

function renderSoundfonts() {
  const list = $("sounds-fonts");
  list.replaceChildren();
  let folder = null;
  for (const f of picker.soundfonts) {
    if (f.folder !== folder) {
      folder = f.folder;
      const head = document.createElement("div");
      head.className = "sounds-folder";
      head.textContent = folder ? `${folder}/` : "resources/";
      list.append(head);
    }
    const item = document.createElement("button");
    item.type = "button";
    item.className = "sounds-font";
    item.setAttribute("aria-pressed", String(f.soundfont === picker.shown));
    const file = f.soundfont.split("/").pop();
    const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
    const counts = f.error ? "cannot be read" : f.sounds == null ? "updated" : plural(f.sounds, "sound") + (f.drum_kits ? `, ${plural(f.drum_kits, "drum kit")}` : "");
    item.innerHTML = `<span class="sounds-font-name"></span><span class="hint"></span>`;
    item.firstChild.textContent = f.name + (f.default ? " (default)" : "");
    item.lastChild.textContent = `${file} · ${counts}`;
    item.title = [f.soundfont, f.copyright ? `© ${f.copyright}` : "", f.error ?? ""].filter(Boolean).join("\n");
    item.disabled = !!f.error;
    if (f.error) item.dataset.error = "1";
    item.onclick = () => showSoundfont(f.soundfont);
    list.append(item);
  }
  offerRows();
}

// Show a soundfont's sounds. A sound picked in another soundfont is let go: the pick is always one of the sounds shown.
async function showSoundfont(soundfont) {
  if (!picker || picker.sent) return;
  stopPick();
  picker.read.abort();
  const owner = picker;
  const readRequest = owner.read = new AbortController();
  const current = () => active(owner) && owner.read === readRequest;
  picker.shown = soundfont;
  picker.list = null;
  picker.picked = null;
  renderUse();
  renderSoundfonts();
  const listed = picker.soundfonts.find((f) => f.soundfont === soundfont);
  let read = listKept(listed);
  if (!read) {
    $("sounds-list").textContent = "reading…";
    try {
      read = await api(`/api/sounds?soundfont=${encodeURIComponent(soundfont)}&${projectQuery(owner.project)}`, undefined, readRequest.signal);
      if (!current()) return;
    } catch (err) {
      if (current()) $("sounds-list").textContent = err.message ?? String(err);
      return;
    }
    soundsOf.set(read.bank_id, read);
    if (listed) listed.general_midi = read.general_midi; // the newer of the two reads
    if (listed && listed.bank_id !== read.bank_id) {
      // The offer is newer than the folder row. Keep the path, discard obsolete metadata.
      Object.assign(listed, { bank_id: read.bank_id, sha256: read.sha256, name: soundfont,
        copyright: "", sounds: null, drum_kits: null });
      renderSoundfonts();
      tell("The file changed while the list loaded. These are the newly listed sounds.");
    }
  }
  if (!current()) return;
  picker.list = read;
  renderSounds();
}

// Whether a sound listed is one a part receiving the track's channel plays where the playhead is: the server marks the
// preset the synthesizer selected and each sound offered alike (by its soundfont's path and content, the sound's name
// and its numbers there); a sound with no mark is never the one.
function isCurrent(s) {
  return (soundsHere(pickedTrack()) ?? []).some(({ sound }) => !!sound?.mark && sound.mark === s.mark);
}

// The sounds the current mark is drawn for, and whether the track is in the song, as a key: the list is redrawn when the
// playhead or the song changes them, also when the track goes or comes back with no sounds read.
const markedNow = () => {
  const track = pickedTrack();
  return JSON.stringify(track ? [track.id, soundsHere(track)] : null);
};

// The heading names the track the choice is applied to, found as Apply finds it (``pickedTrack``): by its name now, and
// by the name it last had while it is not in the song (``named``: the one it was opened by, until it is found).
function renderTitle(named) {
  const track = pickedTrack();
  picker.named = track?.track ?? picker.named ?? named;
  const text = `Sound for ${picker.named}`;
  if ($("sounds-title").textContent !== text) $("sounds-title").textContent = $("sounds-title").title = text;
}

// With the playhead and with each song read: the track may be renamed, gone or no longer the project's, which leaves
// the mark as it was, so its name and whether the choice can be used are decided again each time.
studio.onSounding = () => {
  if (!picker || !$("sounds-dialog").open) return;
  renderTitle();
  if (picker.list && markedNow() !== picker.marked) renderSounds();
  else renderUse();
};

function renderSounds() {
  if (!picker) return;
  const { list: shown } = picker;
  const track = pickedTrack();
  const query = searchText();
  if (picker.picked && (!track || !matches(picker.picked, track, query))) {
    if (picker.preview) stopPick();
    picker.picked = null;
  }
  const { picked } = picker;
  renderUse();
  picker.marked = markedNow();
  const list = $("sounds-list");
  if (!track) {
    stopPick();
    list.textContent = "The track is no longer in the song.";
    return;
  }
  if (!shown) return; // still reading
  const sounds = shown.sounds.filter((s) => matches(s, track, query));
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
    row.title ||= "Click to preview";
    row.onclick = () => pick(s, row);
    row.ondblclick = () => { if (picker?.picked === s) apply(); };
    list.append(row);
  }
  offerRows();
  if (current && !picked && !query) current.scrollIntoView({ block: "center" });
}

async function pick(s, row) {
  if (!dialog.open || !eligible(s)) return;
  stopPick();
  const owner = picker;
  const preview = owner.preview = new AbortController();
  const current = () => active(owner) && owner.preview === preview;
  const status = (message) => { if (current()) tell(message); };
  owner.picked = s;
  renderUse();
  // Keep the actual button under the pointer for the second click.
  for (const item of $("sounds-list").querySelectorAll(".sounds-row"))
    item.setAttribute("aria-pressed", String(item === row));
  try {
    const { bank_id: id, soundfont, sha256 } = owner.list;
    status(`Loading ${s.name}…`);
    await studio.previewSound({ ...s, source: { id, soundfont, sha256 } }, preview.signal, status);
    status("");
  } catch (err) {
    status(`Preview failed for ${s.name}. ${err.message ?? err}`);
  }
}

// The picked sound by its numbers in the soundfont it was picked from, as the server lists them (``instrument``), with
// the content that list was read from (``sha256``): the server decides what that sound is, from that very file only, and
// refuses it (SOUNDFONT_CHANGED) when another file is at that path now.
async function apply() {
  if (!dialog.open || useWhy() || !eligible(picker?.picked)) return;
  const owner = picker;
  const { track, list: shown, picked } = owner;
  owner.sent = "waiting";
  stopPick();
  offerRows(); // nothing else is chosen or heard while it is saved
  const label = `Starting instrument for ${pickedTrack().track} (track ${track})`;
  tell(`Saving ${picked.name}…`);
  // Once submitted this is a song edit, independent of the dialog's lifetime.
  const error = await change("/api/track", { track, instrument: picked.instrument, soundfont: shown.soundfont, sha256: shown.sha256, project: owner.project },
    owner.edit, () => { if (active(owner)) closePicker(); }, label);
  if (!active(owner)) return;
  if (error) tell(`${error.message} ${error.hint ?? ""}`);
  owner.sent = error?.code === "UNCONFIRMED" ? "unconfirmed" : null; // the answer came: refused, or saved (closed above)
  offerRows();
}

$("sounds-search").addEventListener("input", renderSounds);
$("sounds-search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") apply();
});
$("sounds-use").addEventListener("click", apply);
$("sounds-cancel").addEventListener("click", closePicker);
