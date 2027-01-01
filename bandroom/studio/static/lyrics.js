// Karaoke caption: shows the line being sung and colors each syllable as the playhead passes it. It shows one source
// at a time, named in the selector beside it: a vocal track's lyrics fitted to its guide's melody as it is (the guide's
// `track.lyrics`), or a track's note lyrics (`track.note_lyrics`), each as the song sends them. The other vocal tracks
// (no words, not fitted, or fitted to a melody that changed or a guide that is gone: `song.vocals` ``fit``) are listed
// with how they stand and their words. A syllable ending in a space ends a word, one ending in a newline ends a line
// (the server gives every line ending as one newline). Focusing an instrument track shows what it guides: its first
// vocal track's lyrics, else its note lyrics; a vocal track focused (its head, or its lyrics chosen here) shows its
// lyrics, whatever was chosen before. Choosing a source focuses what it is of (lyrics: their vocal track; note lyrics:
// their track) and changes nothing else but what this page shows, so it is open whenever a song is shown, also while
// the studio is not ready to change the song (``studio.readiness``). The vocal track focused, when the caption shows it
// and it needs nothing more before it can be rendered (its ``needs``, decided in core.vocals: a fit current to its
// guide's melody that sings a note, a voice, and a vocoder for a DiffSinger one), is the one Sing sings (``studio.lyricsShown``, singing.js).
// Whether it plays its render is not this: a vocal track plays the render it keeps whatever its fit.

import { studio, syncPanels, trackWithId, vocalWithId } from "./app.js";

const box = document.getElementById("lyrics");
const nowEl = document.getElementById("lyrics-now");
const nextEl = document.getElementById("lyrics-next");
const sourceEl = document.getElementById("lyrics-source");

// Why a vocal track's lyrics are not sung on its guide now, by how its fit stands (`fit`), whether it has words
// (`text`), and whether its guide is gone (`guide` null).
const NOT_SUNG = {
  none: (v) => (v.text == null ? "No lyrics yet: ask your AI to write them." : "Not fitted to a melody yet: ask your AI to fit these lyrics."),
  stale: (v) => v.guide === null
    ? "The track these lyrics were fitted to is gone: ask your AI to fit them again."
    : `The melody of ${v.guide} changed since these lyrics were fitted: ask your AI to fit them again.`,
};

let sources = [];
let firstRead = true;
// The source shown, as chosen on a song of one project: {project, key}. Its key names a vocal track's lyrics or a
// track's note lyrics by the track's id, which a song of another project may have too, so it is kept only while the
// song shown is of the project it was chosen on (``studio.isShown``), whatever order the project and its song are read in.
let chosen = null;
const chosenKey = () => (chosen && studio.isShown(chosen.project) ? chosen.key : null);
let lines = [];
let shown = { now: -1, next: -1 }; // the indexes in `lines` the two slots show; -1 for an empty slot

// The voice and vocoder a vocal track names, as written (whether or not they are in resources/), each said for what it is.
const sungBy = (l) => `${l.voice ? ` · voice ${l.voice}` : ""}${l.vocoder ? ` · vocoder ${l.vocoder}` : ""}`;

function listSources(song) {
  const out = [];
  for (const t of song.tracks) {
    for (const l of t.lyrics) {
      out.push({ key: `track:${l.id}`, vocal: l.id, track: t.id, label: `${l.track} · ${t.track}${sungBy(l)}`, syllables: l.syllables });
    }
    if (t.note_lyrics.length) out.push({ key: `notes:${t.id}`, track: t.id, label: `${t.track} · note lyrics`, syllables: t.note_lyrics });
  }
  for (const v of song.vocals ?? []) {
    if (v.fit === "current") continue; // its guide lists it, with what it sings
    out.push({ key: `track:${v.id}`, vocal: v.id, track: v.guide_id, label: `${v.track} · ${v.text == null ? "no lyrics" : v.fit === "none" ? "not fitted" : "stale"}${sungBy(v)}`,
               notice: NOT_SUNG[v.fit](v), text: v.text ?? "" });
  }
  return out;
}

// What a track shows when it is selected: its first source; else the one shown stays (`kept`), or the first that is sung.
function defaultFor(trackId, kept) {
  return sources.find((s) => s.track === trackId && s.syllables)
    ?? sources.find((s) => s.key === kept)
    ?? sources.find((s) => s.syllables)
    ?? sources[0];
}

function build({ fromTrack = false } = {}) {
  const song = studio.song;
  if (!song) return;
  sources = listSources(song);
  const selected = trackWithId(studio.selectedTrack());
  const kept = chosenKey();
  // a vocal track focused shows its own lyrics, whichever others its guide guides (app.js ``studio.focusVocal``)
  const focused = studio.focusedVocal();
  const source = (focused != null && sources.find((s) => s.key === `track:${focused}`))
    || (!fromTrack && sources.find((s) => s.key === kept))
    || defaultFor(selected?.id, kept);
  chosen = source ? { project: song.project, key: source.key } : null;
  // the vocal track focused, shown, that Sing can render (it needs nothing more), of this song's project, with the input
  // its render is made from as shown (what Sing asks for and no other: /api/sing), or none (singing.js)
  const part = source?.vocal != null && source.vocal === focused ? vocalWithId(source.vocal) : null;
  studio.lyricsShown = part && !part.needs?.length ? { project: song.project, track: part.id, name: part.track, input: part.input } : null;
  document.dispatchEvent(new CustomEvent("lyrics-shown"));
  // a source shown for another track than the one focused (its guide focused, or kept from before) is shown, not chosen:
  // the selector names it in an option the list does not offer, so choosing it from the list is a choice as any other is
  const shownOnly = source != null && `track:${source.vocal ?? source.track}` !== studio.focusKey();
  sourceEl.replaceChildren(
    ...(shownOnly ? [Object.assign(new Option(source.label, "", true, true), { hidden: true })] : []),
    ...sources.map((s) => new Option(s.label, s.key, false, !shownOnly && s.key === source.key)),
  );
  lines = [];
  let line = null;
  for (const [start, dur, text] of source?.syllables ?? []) { // in the order the song sends them: the server's, kept as handed
    if (!line) lines.push((line = { start, end: start + dur, syllables: [] }));
    line.syllables.push({ start, end: start + dur, text: text.replace(/\n$/, "") });
    line.end = start + dur;
    if (text.endsWith("\n")) line = null;
  }
  // the lines shown were of the source before: both slots are emptied, so the ones these lines show are written anew, a
  // slot these lines leave empty shows nothing, and no notice or words of the source before stay
  fill(nowEl, (shown.now = -1));
  fill(nextEl, (shown.next = -1));
  const toggle = document.getElementById("view-lyrics");
  box.hidden = toggle.hidden = sources.length === 0;
  // A source change updates the caption, without reopening a panel the person closed.
  if (firstRead || !source) toggle.classList.toggle("open", !!source);
  syncPanels();
  firstRead = false;
  sourceEl.title = source?.label ?? "Lyrics source";
  box.classList.toggle("not-sung", Boolean(source?.notice));
  if (source?.notice) {
    nowEl.textContent = nowEl.title = source.notice;
    nextEl.textContent = source.text.replace(/\n+$/, "").replace(/\n/g, " / ");
    nextEl.title = source.text;
    return;
  }
  update(studio.playhead ?? 0);
}

function fill(el, index) {
  el.textContent = el.title = "";
  const line = lines[index];
  if (!line) return;
  el.title = line.syllables.map((s) => s.text).join("");
  for (const s of line.syllables) {
    const span = document.createElement("span");
    span.className = "syl";
    span.textContent = s.text;
    el.appendChild(span);
  }
}

function update(tick) {
  if (!lines.length || !studio.song) return;
  const bar = studio.barTicksAt(tick); // the length of the bar the playhead is in
  // The current line is the first one that has not finished yet; it appears a bar early.
  let now = lines.findIndex((l) => l.end > tick);
  if (now >= 0 && lines[now].start - tick > bar) now = -1;
  let next = now >= 0 ? now + 1 : lines.findIndex((l) => l.start > tick);
  if (next >= lines.length || (next >= 0 && lines[next].start - tick > bar * 4)) next = -1;

  if (now !== shown.now) fill(nowEl, (shown.now = now));
  if (next !== shown.next) fill(nextEl, (shown.next = next));
  if (now < 0) return;
  lines[now].syllables.forEach((s, i) => {
    const part = Math.max(0, Math.min(1, (tick - s.start) / (s.end - s.start)));
    nowEl.children[i].style.setProperty("--sung", `${Math.round(part * 100)}%`);
  });
}

sourceEl.addEventListener("change", () => {
  const key = sourceEl.value;
  // lyrics chosen here are of the vocal track focused (its head, its guide's roll, Sing's target); note lyrics, their track
  const source = sources.find((s) => s.key === key);
  if (!source) return; // the option naming the source shown only
  if (source.vocal != null) studio.focus(`track:${source.vocal}`);
  else if (source.track != null) studio.focus(`track:${source.track}`);
  chosen = { project: studio.song?.project, key }; // of the song shown, which the list was made from
  build();
});
document.addEventListener("project", () => { firstRead = true; });
document.addEventListener("song", () => build());
document.addEventListener("track-selected", () => build({ fromTrack: true }));
studio.onPlayhead = update;
build(); // the first song loaded before this script
