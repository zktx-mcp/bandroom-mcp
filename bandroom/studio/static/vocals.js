// What a vocal track's head and lane show of its render (song.vocals: its guide, its mix, how its render stands and
// the render it keeps). Its head and lane are among the tracks', in track order (app.js ``renderHeads``,
// ``drawArrange``): its name, mute and lock are drawn there with every track's; here its head says how its render
// stands, with an ⓘ button for its expression and what its render was sung from (``studio.vocalHead``), and its lane shows that
// render's waveform where it is in the song (``studio.drawVocalLane``).
//
// The samples of a render are read by its id, checked against the SHA-256 the song names for it, kept by that content
// (as the song processor holds them), and shared by the waveform and playback (``studio.vocalSamples``, which
// playback.js copies to the song processor). The page keeps only the renders the song shown plays, and none of a
// project no longer served. A render whose samples cannot be read says so on its track's head, with what to do.

import { api, offerHeads, projectQuery, request, showError, studio, vocalWithId } from "./app.js";

const $ = (id) => document.getElementById(id);
const STATES = {
  rendered: "rendered: it plays this render, whatever changed since (Sing renders it again)",
  none: "not rendered yet: switched on, Play and the WAV file wait for a render",
  unreadable: "whether it is rendered cannot be read now",
};
const REQUESTS = {
  pending: "waiting for a studio page",
  claimed: "taken by a studio page (not finished: a page closed meanwhile never finishes it)",
  withdrawn: "withdrawn: no page took it",
  finished: "finished",
};

// What a vocal track needs before it can be rendered at all (song.vocals ``needs``), as the heads and the choice before
// Play (singing.js) name it.
export const NEEDS = { fit: "lyrics fitted to its guide's melody as it is that sing a note", voice: "a voice", vocoder: "a vocoder for its DiffSinger voice" };

const samples = new Map(); // a line's content (its SHA-256) -> a promise of its samples (Float32Array)
const ready = new Map(); // the same key -> the samples, once read
const unread = new Map(); // the same key -> why its samples could not be read, until a read of them succeeds
// a song read's time map -> its kept lines (by id: each its own place in the song) -> what each is drawn as at a width
// and song length; a song read draws on its own time map, which may be another
const peaks = new WeakMap();

// A kept line's samples ({id, track, sha256, samples} as the song names it, with its vocal track's id), read once and
// kept while the song plays it, for the waveform and for Play alike. Every read's outcome is told here, whichever asked
// for it: a failure on its track's head and in the error line; a success clears both, draws the waveform and offers the
// mutes that waited for it (``studio.renderWhy``). A failed read is tried again when asked again (Play, or the next song
// read).
studio.vocalSamples = (project, line) => {
  const key = line.sha256;
  if (!samples.has(key)) {
    const read = readSamples(project, line);
    samples.set(key, read);
    read.then((data) => {
      if (samples.get(key) !== read) return; // the song no longer plays it, or another project is served
      ready.set(key, data);
      if (unread.delete(key)) told();
      else {
        studio.redraw?.();
        offerHeads();
      }
    }, (err) => {
      if (samples.get(key) !== read) return;
      samples.delete(key);
      unread.set(key, { err, track: line.track });
      told();
    });
  }
  return samples.get(key);
};
// The samples of a content the song shown keeps, when they are read already; null when they are not.
studio.vocalRead = (sha256) => ready.get(sha256) ?? null;
// Why the render the vocal track with this id keeps cannot be heard yet, or null: its samples are read, or it keeps none
// (Play asks about that first: singing.js ``studio.beforePlay``).
studio.renderWhy = (id) => {
  const { track, current } = vocalWithId(id) ?? {};
  if (!current || ready.has(current.sha256)) return null;
  return unread.has(current.sha256) ? `The render of ${track} cannot be read.` : `The render of ${track} is still being read.`;
};

// The lines whose samples cannot be read, as the error line and the heads say them.
function told() {
  const [failed] = unread.values();
  const err = failed?.err;
  const name = failed && vocalWithId(failed.track)?.track;
  showError(failed ? { code: err?.code ?? "RENDER_UNREADABLE", message: `The render of ${name ?? "a vocal track"} cannot be read. ${err?.message ?? err}`,
                       hint: err?.hint ?? "The studio reads it again with the next song read. While the track is switched on, Play needs it." } : null, "vocal");
  studio.render?.();
}

async function readSamples(project, line) {
  const res = await request(`/api/sing/render?${projectQuery(project)}&render=${line.id}`, { cache: "no-store" });
  const data = await res.arrayBuffer();
  if (res.headers.get("X-Render-Sha256") !== line.sha256 || data.byteLength !== line.samples * 4)
    throw { code: "RENDER_CHANGED", message: `The sung line ${line.id} is not the one the song names`, hint: "The studio reads the song again on its next check." };
  const view = new DataView(data);
  return Float32Array.from({ length: line.samples }, (_, i) => view.getFloat32(i * 4, true)); // little-endian, as kept
}

// What could not be read, no longer evidence (read again with a song read, or of a project no longer served), is
// retired with what was said of it: the error line and the heads (``told``), drawn again only when something was.
function forgetUnread() {
  if (!unread.size) return;
  unread.clear();
  told();
}

// Each song read: only the lines the song shown plays are kept, of the project it is of. Its heads and lanes are drawn
// with every track's before it is told (app.js ``load``); they are drawn again only when they said a render that could
// not be read, which this song read reads again.
function adopt() {
  const song = studio.song;
  const wanted = new Set((song.vocals ?? []).filter((v) => v.current).map((v) => v.current.sha256));
  for (const key of [...samples.keys()]) if (!wanted.has(key)) samples.delete(key);
  for (const key of [...ready.keys()]) if (!wanted.has(key)) ready.delete(key);
  forgetUnread();
}
document.addEventListener("song", adopt);
document.addEventListener("project", () => {
  samples.clear();
  ready.clear();
  forgetUnread();
});

// A vocal track's head (app.js ``renderHeads`` calls this as it draws it): how its render stands, or what it needs
// before it can be rendered, its hover text, and an ⓘ button for its expression and what the render it plays was sung from.
studio.vocalHead = (el, v, project) => {
  const needs = (v.needs ?? []).map((n) => NEEDS[n] ?? n);
  const failed = v.current && unread.get(v.current.sha256)?.err;
  const asked = v.request;
  el.classList.toggle("unread", !!failed);
  const detail = el.querySelector(".detail");
  detail.textContent = failed ? "render cannot be read"
    : v.line === "rendered" ? (v.guide ? `on ${v.guide}` : "rendered")
    : needs.length ? `needs ${needs.join(", ")}` : v.line === "none" ? "not rendered" : v.line;
  const info = document.createElement("button");
  info.type = "button";
  info.className = "info";
  info.textContent = "ⓘ";
  info.setAttribute("aria-label", `Singing details of ${v.track}`);
  info.title = `${v.track}: the expression written for it${v.current ? `, and what render ${v.current.id} was sung from` : ""}`;
  info.onclick = (e) => {
    e.stopPropagation(); // its own action: the track is not focused or picked by it
    showGiven(project, v);
    givenDialog.showModal();
  };
  detail.prepend(info);
  el.title = [
    `${v.track}${v.guide ? `, fitted to ${v.guide}` : ""}`,
    needs.length ? `Before it can be rendered it needs ${needs.join(", ")}.` : null,
    failed ? `Its render cannot be read: ${failed.message ?? failed}. ${failed.hint ?? "The studio reads it again with the next song read."}`
      : STATES[v.line] ?? v.line,
    v.current ? `Render ${v.current.id}, kept ${v.current.made}.` : null,
    asked ? `Sing request ${asked.id} by ${asked.agent}: ${REQUESTS[asked.state] ?? asked.state}${asked.since ? ` since ${asked.since}` : ""}`
      + `${asked.outcome ? ` (${asked.outcome.outcome}${asked.outcome.message ? `: ${asked.outcome.message}` : ""})` : ""}` : null,
    v.owner === "human" ? "locked: the AI may not change it or sing it" : null,
    `Mix: volume ${v.mix.volume}, pan ${v.mix.pan}, reverb ${v.mix.reverb}, chorus ${v.mix.chorus}, delay ${v.mix.delay}${v.own_mix.length ? "" : " (the default)"}`,
  ].filter(Boolean).join("\n");
};

// What a vocal track is sung with (``/api/sing/given``, the same as an AI's lyrics read gives it), read only while
// the person has its details open: the expression written for it now, what is kept for notes it
// does not sing, and of the render it plays, when it keeps one (core.vocals ``told_given``), its voice and any vocoder, how its words
// were said, whether its pitch was predicted, the engine's remarks, the expression it was sung with beside the lines of the
// engine's score for it, and each phrase's phonemes with the note of their word, their times on the song, their pitch and
// what the engine settled for each. What the engine's score had, not what is heard.
const givenDialog = $("given-dialog");
let givenAsked; // the newest request, including the revision and render the page showed when it asked
async function showGiven(project, v) {
  const asked = { track: v.id, revision: studio.song.revision, render: v.current?.id, line: v.line };
  givenAsked = asked;
  const current = () => givenDialog.open && asked === givenAsked;
  $("given-title").textContent = v.track;
  $("given-text").replaceChildren();
  $("given-status").textContent = "Reading…";
  let told;
  try {
    told = await api(`/api/sing/given?${projectQuery(project)}&track=${v.id}`);
  } catch (err) {
    if (current()) $("given-status").textContent = `${err?.code ?? "FAILED"}: ${err?.message ?? err}`;
    return;
  }
  if (!current()) return;
  $("given-title").textContent = renderTitle(told.name, told.render);
  $("given-status").textContent = told.given ? sungFrom(told.given)
    : told.given_unavailable ? `What it was sung from cannot be read now: ${told.given_unavailable.message}` : "It keeps no render.";
  const { notes, not_sung: notSung } = told.expression, sung = told.given?.expression;
  $("given-text").replaceChildren(...[
    ...under("Expression written now, for its next render", notes?.map(([number, at, set]) => `Note ${number} (${at}): ${inWords(set)}`)),
    ...under("Expression kept for notes it does not sing now", notSung?.map(({ pitch, at, section, occurrence, pass, set }) =>
      `${pitch}${section === null ? ", in an occurrence outside the current order" : ` at ${at} of ${section} (occurrence ${occurrence}, pass ${pass})`}: ${inWords(set)}`)),
    ...(told.given?.remarks ?? []),
    ...under("Expression this render was sung with, and the lines the engine's score had for it ([ticks from the note's start, value], read every 5 ticks)",
      sung?.notes.flatMap(([number, start, set, lines]) => [`Note ${number} (${start.toFixed(3)} s): ${inWords(set)}`,
        ...(Object.keys(lines).length ? [`· in the score: ${inWords(lines)}`] : [])])),
    ...under("What the voice's models say they take of it (the setting that is on)", Object.entries(sung?.switches ?? {}).map(([control, key]) => `${control}: ${key}`)),
    ...under("Phonemes, each with the note its word begins on and its place in the word", told.given?.phrases.map((phonemes, i) => `Phrase ${i + 1}: `
      + phonemes.map(([phoneme, start, end, low, high, note, index, settled]) => `${phoneme} (note ${note}, ${index}) ${start.toFixed(3)}–${end.toFixed(3)} s, `
        + `MIDI ${low === high ? low : `${low}–${high}`}${settled ? `, sung with ${inWords(settled)}` : ""}`).join(" · "))),
  ].map((text) => {
    const row = document.createElement("div");
    row.textContent = text;
    return row;
  }));
}

const renderTitle = (name, id) => id === null || id === undefined ? `${name}: not rendered` : `${name}: render ${id}`;
const under = (heading, rows) => rows?.length ? [`${heading}:`, ...rows] : [];
// What is written for a note, by control: its value, or its points as they are written.
const inWords = (set) => Object.entries(set).map(([control, value]) => `${control} ${typeof value === "object" ? JSON.stringify(value) : value}`).join(", ");

function sungFrom({ voice, vocoder, methods, voice_color: color, pitch }) {
  return `What it was sung from, not what is heard. Voice ${voice}${vocoder ? ` with the vocoder ${vocoder}` : ""}`
    + `${color ? `, color ${color}` : ""}; words said by ${[...new Set(Object.values(methods))].join(", ")}; pitch: ${pitch}.`;
}
const closeGiven = () => givenDialog.close();
$("given-close").addEventListener("click", closeGiven);
document.addEventListener("project", closeGiven);
document.addEventListener("song", () => {
  if (!givenDialog.open) return; // includes a native close with Escape
  const v = vocalWithId(givenAsked.track);
  if (!v) return closeGiven();
  // A new render can replace the old one without a song edit. A mute or a request alone changes neither.
  if (studio.song.revision !== givenAsked.revision || v.current?.id !== givenAsked.render || v.line !== givenAsked.line)
    showGiven(studio.song.project, v);
});

// A vocal track's lane (app.js ``drawArrange`` calls this as it draws it, at the arrangement's width and song length,
// with its alpha as the track is switched on or off): the waveform of the render it keeps, in its color.
studio.drawVocalLane = (ctx, v, color, y, h, w, total) => {
  const render = v.current;
  if (!render) return;
  const data = ready.get(render.sha256);
  if (data) drawLine(ctx, render, data, color, y, h, w, total);
  // read once for this song read (``studio.vocalSamples`` draws it when it is here, and says a failure, which is not
  // asked again here until the next song read)
  else if (!samples.has(render.sha256) && !unread.has(render.sha256))
    studio.vocalSamples(studio.song.project, { id: render.id, track: v.id, sha256: render.sha256, samples: render.samples }).catch(() => {});
};

// A render's waveform: each pixel column's lowest and highest sample, over the seconds the time map gives that column.
// The samples are shared by content; where they are drawn is the render's own (its id: its start and rate).
function drawLine(ctx, row, data, color, y, h, w, total) {
  const id = `${row.id}|${w}|${total}`;
  if (!peaks.has(studio.song.time_map)) peaks.set(studio.song.time_map, new Map());
  const drawn = peaks.get(studio.song.time_map);
  if (!drawn.has(id)) {
    const { seconds, rate } = row;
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
    drawn.set(id, column);
  }
  const mid = y + h / 2;
  const half = h / 2 - 4;
  ctx.fillStyle = color;
  for (const [px, lo, hi] of drawn.get(id)) ctx.fillRect(px, mid - Math.min(1, hi) * half, 1, Math.max(1, (Math.min(1, hi) - Math.max(-1, lo)) * half));
}

// The song app.js read before this module ran, drawn without what this module says: its heads and lanes now, not at
// the next change.
if (studio.song) studio.render?.();
