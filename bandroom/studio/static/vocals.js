// The sung lines: each lyrics part of the song shown on a lane of its own below the tracks' (song.vocals: its track, its
// mix, how its line stands and the line it plays), with its waveform where the line is in the song, and its mute. The
// lanes and heads are apart from the tracks': no track row, lock, tag, selection or piano roll counts them.
//
// The samples of a kept line are read by its id, checked against the SHA-256 the song names for it, kept by that content
// (as the song processor holds them), and shared by the waveform and playback (``studio.vocalSamples``, which
// playback.js copies to the song processor). The page keeps only the lines the song shown plays, and none of a project
// no longer served. A line whose samples cannot be read says so on its head, with what to do.

import { projectQuery, request, showError, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const ROW_H = 36;
const WAVE = "#7bd88f";
const STATES = {
  current: "sung line ready",
  stale: "sung line out of date: sing it again (the words, voice, vocoder, notes or tempo changed)",
  none: "no sung line yet: Sing makes one",
  unreadable: "whether a sung line is kept cannot be read now",
};
const NEEDS = { fit: "a fit to its track's melody as it is", voice: "a voice", vocoder: "a vocoder" };

const samples = new Map(); // a line's content (its SHA-256) -> a promise of its samples (Float32Array)
const ready = new Map(); // the same key -> the samples, once read
const unread = new Map(); // the same key -> why its samples could not be read, until a read of them succeeds
const peaks = new Map(); // a kept line (by its id: its own place in the song) -> what it is drawn as at a width and song length

// A kept line's samples ({id, lyrics, sha256, samples} as the song names it), read once and kept while the song plays
// it, for the waveform and for Play alike. Every read's outcome is told here, whichever asked for it: a failure on the
// line's head and in the error line, a success clears both and draws the waveform. A failed read is tried again when
// asked again (Play, or the next song read).
studio.vocalSamples = (project, line) => {
  const key = line.sha256;
  if (!samples.has(key)) {
    const read = readSamples(project, line);
    samples.set(key, read);
    read.then((data) => {
      if (samples.get(key) !== read) return; // the song no longer plays it, or another project is served
      ready.set(key, data);
      if (unread.delete(key)) told();
      else studio.redraw?.();
    }, (err) => {
      if (samples.get(key) !== read) return;
      samples.delete(key);
      unread.set(key, { err, lyrics: line.lyrics });
      told();
    });
  }
  return samples.get(key);
};

// The lines whose samples cannot be read, as the error line and the heads say them.
function told() {
  const [failed] = unread.values();
  const err = failed?.err;
  showError(failed ? { code: err?.code ?? "RENDER_UNREADABLE", message: `The sung line of ${failed.lyrics} cannot be read. ${err?.message ?? err}`,
                       hint: err?.hint ?? "The studio reads it again with the next song read; Play needs it." } : null, "vocal");
  renderHeads();
}

async function readSamples(project, line) {
  const res = await request(`/api/sing/render?${projectQuery(project)}&render=${line.id}`, { cache: "no-store" });
  const data = await res.arrayBuffer();
  if (res.headers.get("X-Render-Sha256") !== line.sha256 || data.byteLength !== line.samples * 4)
    throw { code: "RENDER_CHANGED", message: `The sung line ${line.id} is not the one the song names`, hint: "The studio reads the song again on its next check." };
  const view = new DataView(data);
  return Float32Array.from({ length: line.samples }, (_, i) => view.getFloat32(i * 4, true)); // little-endian, as kept
}

// Each song read, the first one included (read before this module runs): only the lines the song shown plays are kept,
// of the project it is of, and the heads and lanes are drawn from it.
function adopt() {
  const song = studio.song;
  const wanted = new Set((song.vocals ?? []).filter((v) => v.current).map((v) => v.current.sha256));
  for (const key of [...samples.keys()]) if (!wanted.has(key)) samples.delete(key);
  for (const key of [...ready.keys()]) if (!wanted.has(key)) ready.delete(key);
  unread.clear(); // read again for this song read
  showError(null, "vocal");
  peaks.clear(); // the time map may be another
  renderHeads();
}
document.addEventListener("song", adopt);
document.addEventListener("project", () => {
  samples.clear();
  ready.clear();
  unread.clear();
  peaks.clear();
});
document.addEventListener("readiness", () => studio.offerMutes?.());

function renderHeads() {
  const heads = $("vocal-heads");
  const song = studio.song;
  const project = song.project;
  heads.replaceChildren(
    ...(song.vocals ?? []).map((v) => {
      const el = document.createElement("div");
      const muted = studio.mutedLyrics.has(v.lyrics);
      el.className = "head vocal-head";
      el.classList.toggle("muted", muted);
      el.innerHTML = `<button class="mute" type="button">M</button><div class="name fits"></div><div class="detail fits"></div>`;
      const button = el.querySelector(".mute");
      button.dataset.title = muted ? `Unmute ${v.lyrics}` : `Mute ${v.lyrics}: Play and what an AI hears leave its sung line out (the song is not changed)`;
      button.title = button.dataset.title;
      button.setAttribute("aria-pressed", String(muted));
      button.onclick = () => studio.saveMute([], [v.lyrics], !muted, project);
      el.querySelector(".name").textContent = v.lyrics;
      const needs = (v.needs ?? []).map((n) => NEEDS[n] ?? n);
      const failed = v.current && unread.get(v.current.sha256)?.err;
      el.classList.toggle("unread", !!failed);
      el.querySelector(".detail").textContent = failed ? "sung line cannot be read"
        : needs.length ? `needs ${needs.join(", ")}` : v.line === "current" ? `on ${v.track}` : v.line;
      el.title = [
        `${v.lyrics}${v.track ? `, sung on ${v.track}` : ""}`,
        needs.length ? `Before it can be sung it needs ${needs.join(", ")}.` : null,
        failed ? `Its sung line cannot be read: ${failed.message ?? failed}. ${failed.hint ?? "The studio reads it again with the next song read."}`
          : STATES[v.line] ?? v.line,
        v.current ? `Line ${v.current.id}, kept ${v.current.made}` : null, // which result plays, after a Sing or a save not confirmed
        `Mix: volume ${v.mix.volume}, pan ${v.mix.pan}${v.own_mix.length ? "" : " (the default)"}`,
      ].filter(Boolean).join("\n");
      return el;
    }),
  );
  studio.offerMutes?.();
  studio.redraw?.();
}

// The lanes, at the arrangement's width and song length (app.js drawArrange calls this), with the playhead.
studio.drawVocals = (w, total) => {
  const canvas = $("vocal-lanes");
  const vocals = studio.song.vocals ?? [];
  canvas.hidden = !vocals.length;
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const h = vocals.length * ROW_H;
  canvas.style.width = `${w}px`;
  canvas.style.height = `${h}px`;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#16191d";
  ctx.fillRect(0, 0, w, h);
  vocals.forEach((v, row) => {
    const y = row * ROW_H;
    ctx.fillStyle = "#2c3038";
    ctx.fillRect(0, y + ROW_H - 1, w, 1);
    if (!v.current) return;
    const key = v.current.sha256;
    const data = ready.get(key);
    if (data) return drawLine(ctx, v, data, w, total, y);
    // read once for this song read (``studio.vocalSamples`` draws it when it is here, and says a failure, which is not
    // asked again here until the next song read)
    if (samples.has(key) || unread.has(key)) return;
    studio.vocalSamples(studio.song.project, { id: v.current.id, lyrics: v.lyrics, sha256: key, samples: v.current.samples }).catch(() => {});
  });
  if (studio.playhead != null) {
    ctx.fillStyle = "#ffffff";
    ctx.fillRect((studio.playhead / total) * w - 0.75, 0, 1.5, h);
  }
};

// A line's waveform: each pixel column's lowest and highest sample, over the seconds the time map gives that column.
// The samples are shared by content; where they are drawn is the kept line's own (its id: its start and rate).
function drawLine(ctx, v, data, w, total, y) {
  const id = `${v.current.id}|${w}|${total}`;
  if (!peaks.has(id)) {
    const { seconds, rate } = v.current;
    const column = [];
    const first = Math.max(0, Math.floor((studio.toTick(seconds) / total) * w));
    const last = Math.min(w, Math.ceil((studio.toTick(seconds + data.length / rate) / total) * w));
    for (let px = first; px < last; px++) {
      const from = Math.max(0, Math.floor((studio.toSeconds((px / w) * total) - seconds) * rate));
      const to = Math.min(data.length, Math.ceil((studio.toSeconds(((px + 1) / w) * total) - seconds) * rate));
      let lo = 0;
      let hi = 0;
      for (let i = from; i < to; i++) {
        if (data[i] < lo) lo = data[i];
        if (data[i] > hi) hi = data[i];
      }
      if (to > from) column.push([px, lo, hi]);
    }
    peaks.set(id, column);
  }
  const mid = y + ROW_H / 2;
  const half = ROW_H / 2 - 3;
  ctx.globalAlpha = studio.mutedLyrics.has(v.lyrics) ? 0.3 : 1;
  ctx.fillStyle = WAVE;
  for (const [px, lo, hi] of peaks.get(id)) ctx.fillRect(px, mid - Math.min(1, hi) * half, 1, Math.max(1, (Math.min(1, hi) - Math.max(-1, lo)) * half));
  ctx.globalAlpha = 1;
}

// The song app.js read before this module ran: its heads and lanes now, not at the next change.
if (studio.song) adopt();
