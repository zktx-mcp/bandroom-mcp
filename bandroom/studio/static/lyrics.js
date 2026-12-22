// Karaoke caption: shows the line being sung and colors each syllable as the
// playhead passes it. Lyrics come with the song (`track.lyrics`); a syllable
// ending in a space ends a word, one ending in a newline ends a line. One
// track's lyrics are shown: the selected track's, or the first track's that has any.

import { studio, trackWithId } from "./app.js";

const box = document.getElementById("lyrics");
const nowEl = document.getElementById("lyrics-now");
const nextEl = document.getElementById("lyrics-next");

let lines = [];
let shown = { now: -1, next: -1 }; // the indexes in `lines` the two slots show; -1 for an empty slot

function build() {
  const song = studio.song;
  if (!song) return;
  const selected = trackWithId(studio.selectedTrack());
  const track = selected?.lyrics?.length ? selected : song.tracks.find((t) => t.lyrics?.length);
  const syllables = track?.lyrics ?? []; // in the order the song sends them: the server's, kept as handed
  lines = [];
  let line = null;
  for (const [start, dur, text] of syllables) {
    if (!line) lines.push((line = { start, end: start + dur, syllables: [] }));
    line.syllables.push({ start, end: start + dur, text: text.replace(/\n$/, "") });
    line.end = start + dur;
    if (text.endsWith("\n")) line = null;
  }
  // the lines shown were of the lines before: both slots are emptied, so the ones these lines show are written anew and
  // a slot these lines leave empty shows nothing
  fill(nowEl, (shown.now = -1));
  fill(nextEl, (shown.next = -1));
  box.hidden = lines.length === 0;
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

document.addEventListener("song", build);
document.addEventListener("track-selected", build);
studio.onPlayhead = update;
build(); // the first song loaded before this script
