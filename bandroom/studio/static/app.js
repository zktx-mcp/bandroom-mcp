// Bandroom studio: draws the song the server sends and sends back the person's
// selection, instrument changes, mix, tags and memos. Musical decisions (layout,
// compiling clips) happen in Python.

const $ = (id) => document.getElementById(id);

// Read the same theme as the controls, including after a system appearance change.
const theme = matchMedia("(prefers-color-scheme: light)");
let colors;
function palette() {
  const style = getComputedStyle(document.documentElement);
  colors = Object.fromEntries(["bg", "panel", "shade", "line", "text", "dim", "grid", "sub", "accent", "play", "tag", "picked",
    ...Array.from({ length: 8 }, (_, i) => `part${i}`)].map((key) => [key, style.getPropertyValue("--" + key).trim()]));
}
palette();
const BLACK = new Set([1, 3, 6, 8, 10]);
const RULER_H = 54;
const ROW_H = 50;
const KEY_H = 12;
const DRUM_KEY_H = 20;
const PX_PER_QUARTER = 28; // the piano roll's horizontal scale
const HEAD_W = 216;
const CURVE_ROW_H = 18;
const CURVE_MIN_H = 78;

// The layout sizes the canvases are drawn at, given to the stylesheet so the track heads line up with the lanes.
for (const [name, px] of [["--head-w", HEAD_W], ["--row-h", ROW_H], ["--ruler-h", RULER_H]]) document.documentElement.style.setProperty(name, `${px}px`);

let selected = null; // the id of the instrument track shown in the piano roll
let focusedVocal = null; // the id of the vocal track focused, shown on its guide's roll (``select``); null for an instrument track
// muted: ids of the tracks switched off, instrument and vocal, as the song read last says (``song.muted``, the mutes
// kept with the work); mutesKnown: whether it could say, and no write to the work has been made since that no read has
// followed (``readAfterWrite``). Only a song read, or such a write, changes them (``adoptMutes``); the person's mute is
// kept by the server first (``saveMute``) and read back. Play and the common audio output (what an AI hears, the WAV
// file) leave them out; the song and its MIDI export are untouched.
// The current song's tracks, instrument and vocal, in the song's track order (song.order), one head and one lane each,
// made when the song is read (`load`): {id, name, vocal, row}, its row of song.tracks or, for a vocal track, of
// song.vocals.
let lanes = [];
let laneRows = new Map(); // each lane's index by its track's id
let instruments = new Map(); // the rows of song.tracks by id
let vocalRows = new Map(); // the rows of song.vocals by id
// The lane of the current song's track with this id, instrument or vocal; -1 when the song has none.
export const trackRow = (id) => laneRows.get(id) ?? -1;
// The current song's instrument track with this id; undefined when the song has none.
export const trackWithId = (id) => instruments.get(id);
// The current song's vocal track with this id (its row of song.vocals); undefined when the song has none.
export const vocalWithId = (id) => vocalRows.get(id);

export const studio = {
  song: null, playhead: null, onSeek: null, onPlayhead: null, muted: new Set(), mutesKnown: false, onMute: null,
  focusTag: null, hoverTag: null, // creation revisions, stable across renames
  selectedTrack: () => selected, // the id of the instrument track shown in the piano roll
  focusedVocal: () => focusedVocal, // the id of the vocal track focused, or null
  lanes: () => lanes, // every track of the song shown, in track order
  mixView: false, // whether the heads pick tracks to mix (mix.js) instead of focusing them
};

// --- time ------------------------------------------------------------------
// Every series the server hands (held values, sounds, keys, mode messages, the time map) is a list of spans, [start
// tick, value, ...] in time order from tick 0, each holding until the next one starts: what holds where, "none"
// included, is decided where the series is made. The page only finds the span a tick falls in; null for an empty
// series.
export function spanAt(spans, tick) {
  return spans[lastStartAt(spans, tick)] ?? null;
}

// The index of the last of `rows` (each with its start in `column`, or each a start itself when `column` is null, in
// order of their start) that starts at or before `value`; -1 when none does.
function lastStartAt(rows, value, column = 0) {
  let lo = -1;
  let hi = rows.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if ((column === null ? rows[mid] : rows[mid][column]) <= value) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

// The server hands the song's time map (song.time_map): [tick, seconds, BPM from there on] at every tempo change and at
// the end. Between two of them seconds follow ticks in a straight line, so the page only interpolates, both ways, and
// keeps the song's time without adding up a tempo of its own.

// The two breakpoints of a time map around a value in a column (0: ticks, 1: seconds), the last span's for a value
// past the end.
function span(value, column, points) {
  const i = Math.max(0, Math.min(lastStartAt(points, value, column), points.length - 2));
  return [points[i], points[i + 1]];
}

function interpolate(value, from, to, points = studio.song?.time_map ?? []) {
  const [a, b] = span(value, from, points);
  if (!a) return 0;
  if (!b || b[from] === a[from]) return a[to];
  return a[to] + ((value - a[from]) * (b[to] - a[to])) / (b[from] - a[from]);
}

studio.toSeconds = (tick) => interpolate(tick, 0, 1);
studio.toTick = (seconds) => interpolate(seconds, 1, 0);
// The same through a time map the page keeps (a performance's, which the song read now may no longer have).
export const secondsIn = (timeMap, tick) => interpolate(tick, 0, 1, timeMap);
export const tickIn = (timeMap, seconds) => interpolate(seconds, 1, 0, timeMap);
studio.bpmAt = (tick) => spanAt(studio.song?.time_map ?? [], tick)?.[2]; // the BPM the time map gives from there on

// --- data ------------------------------------------------------------------

// One request to the studio server: its response, or the error the server answered with thrown (one that says what
// failed when it gave none).
export async function request(path, init) {
  const res = await fetch(path, init);
  if (res.ok) return res;
  const body = await res.json().catch(() => null);
  if (body?.error) throw { ...body.error, refused: res.status === 400, revision: body.revision };
  throw { code: `HTTP_${res.status}`, message: res.statusText || `The request to the studio server failed (HTTP ${res.status})` };
}

// A GET without a body, a POST with one: its JSON answer.
export async function api(path, body, signal) {
  const init = body === undefined ? { cache: "no-store" } : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  return (await request(path, { ...init, signal })).json();
}

// The bytes of an answer that carries a file the server made for the person (the WAV file, the RMIDI file).
export async function bytes(path) {
  return (await request(path, { cache: "no-store" })).arrayBuffer();
}

// A bank's soundfont file as it is ({soundfont, sha256}), read whole; `progress` is told the soundfont's name and the
// share read (0-1) when the size is known. Null when the soundfont's content is no longer the one the bank names:
// replaced since it was read.
export async function bankBytes(bank, progress = () => {}, signal) {
  const res = await request(`/api/soundfont?soundfont=${encodeURIComponent(bank.soundfont)}`, { cache: "no-store", signal });
  if (res.headers.get("X-Soundfont-Sha256") !== bank.sha256) {
    await res.body?.cancel();
    return null;
  }
  const total = Number(res.headers.get("Content-Length")) || 0;
  const name = decodeURIComponent(res.headers.get("X-Soundfont-Name") || "soundfont");
  const reader = res.body.getReader();
  const chunks = [];
  let loaded = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    loaded += value.length;
    if (total) progress(name, loaded / total);
  }
  const buffer = new Uint8Array(loaded);
  let offset = 0;
  for (const chunk of chunks) {
    buffer.set(chunk, offset);
    offset += chunk.length;
  }
  return buffer.buffer;
}

// A file the server made for the person (the RMIDI file, the WAV file), handed to the browser to save as `name`, of
// MIME type `type`: where it goes is the person's and their browser's, and the page never learns it. The temporary
// address goes once the browser has had time to take it.
export function saveFile(data, type, name) {
  const url = URL.createObjectURL(new Blob([data], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

// A response to the edit and a refresh of the picture are separate operations.
// A lost reply gives no permission to repeat a write. A saved edit clears what its source reported before.
// A change is of the song shown and names its project (``body.project``). What starts one is offered only while the song
// shown can be worked on (``studio.readiness``): Lock (``offerHeads``), the memo pad
// (tags.js), the sound picker's Apply (sounds.js). The server refuses one whose project it no longer has open.
export async function change(path, body, source, done, label = "Change") {
  let data;
  try {
    data = await api(path, body);
  } catch (err) {
    const reason = err.refused ? { ...err, message: `${label} refused. ${err.message}` } : {
      code: "UNCONFIRMED", message: `${label} may have been saved. ${err.message ?? err}`,
      hint: "Reload and check the song before trying again.",
    };
    showError(reason, source);
    return reason;
  }
  const saved = `${label} saved at revision ${data.revision}`;
  showError(null, source);
  done?.(data);
  try {
    await load();
  } catch (err) {
    showError({ code: "REFRESH_FAILED", message: `${saved}. Could not refresh the song. ${err.message ?? err}`,
      hint: "Reload to see the saved edit." }, Symbol("refresh"));
  }
}

// What went wrong, one line per source (the server, a soundfont, an action the person took). A line stays until its
// source reports that it is fine again, or the person dismisses it.
const errors = new Map();
export function showError(err, source) {
  if (err) errors.set(source, err);
  else if (!errors.delete(source)) return;
  const box = $("error");
  box.hidden = !errors.size;
  box.replaceChildren(
    ...[...errors].map(([from, e]) => {
      const row = document.createElement("div");
      row.className = "error-row";
      const text = document.createElement("span");
      text.textContent = `${e.code ?? "ERROR"}: ${e.message ?? e}${e.hint ? " — " + e.hint : ""}`;
      const close = document.createElement("button");
      close.type = "button";
      close.textContent = "✕";
      close.title = "Dismiss";
      close.setAttribute("aria-label", `Dismiss ${e.code ?? "error"}`);
      close.addEventListener("click", () => showError(null, from));
      row.append(text, close);
      return row;
    }),
  );
}

// The transport gives one stable entry to details. Announce changed warnings, never the clock or each poll.
function statusSummary() {
  const warnings = $("details").querySelectorAll(":is(#error, #wav-status, .not-ready, .confirmation):not([hidden])");
  const warning = Array.from(warnings, (el) => el.textContent).join(" ");
  const status = $("status");
  const progress = $("sound").dataset.progress;
  const result = !$("rmidi-result").hidden || !$("lyrics-sung").hidden;
  const label = warning ? "Warning" : result ? "Results" : "Status";
  status.classList.toggle("attention", !!warning);
  status.classList.toggle("loading", !!progress);
  status.querySelector("b").textContent = warning ? "⚠" : progress ? "◷" : result ? "▤" : "ⓘ";
  status.querySelector("span").textContent = progress || label;
  status.title = [progress && $("sound").textContent, warning].filter(Boolean).join(" · ") || `Studio ${label}`;
  status.setAttribute("aria-label", progress ? `${$("sound").textContent} · ${label}` : `Studio ${label}`);
  if ($("announcement").textContent !== warning) $("announcement").textContent = warning;
}
const messages = new MutationObserver(statusSummary);
messages.observe($("details"), { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "class", "data-progress"] });
statusSummary();
$("downloads").addEventListener("click", (event) => {
  if (event.target.closest("button:enabled, a[href]")) $("downloads").hidePopover();
});

// A request's query naming the project a song came with (``project``), which the server takes the request for: a
// download or a read for the song shown is done only for that project.
export const projectQuery = (project) => `project=${encodeURIComponent(JSON.stringify(project ?? null))}`;

async function load() {
  const song = await api(`/api/song?${projectQuery(tab)}`);
  // a track id is its project's own: the track shown is kept by id within one project only, judged against the song
  // this one replaces as it is now
  const sameProject = studio.isShown(song.project);
  studio.song = song;
  instruments = new Map(song.tracks.map((t) => [t.id, t]));
  vocalRows = new Map((song.vocals ?? []).map((v) => [v.id, v]));
  lanes = (song.order ?? []).map((id) => {
    const row = instruments.get(id) ?? vocalRows.get(id);
    return { id, name: row.track, vocal: !instruments.has(id), row };
  });
  laneRows = new Map(lanes.map((lane, i) => [lane.id, i]));
  const shownBefore = selected;
  // a vocal track focused stays focused while this song has it, within one project, on the roll of its guide as this
  // song has it (none when it has none); an instrument track focused stays while this song has it; otherwise the first
  // instrument track is focused
  if (!sameProject || !vocalRows.has(focusedVocal)) focusedVocal = null;
  if (focusedVocal !== null) selected = guideOf(focusedVocal);
  else if (!sameProject || !instruments.has(selected)) selected = song.tracks[0]?.id ?? null;
  // a read that says the work of the project a write left unread gives it back; one that cannot, or of another project, does not
  if (song.muted != null && unreadWork === JSON.stringify(song.project ?? null)) unreadWork = null;
  adoptMutes(song); // what is switched off is the song's answer, whichever project it is of
  // the lanes switched off are named by track id or "song", which another project's song has too: what was switched off,
  // also on the picture before while this song was being read, goes before this one is drawn
  if (!sameProject) hiddenCurves.clear();
  // a gesture pressed on the picture before is of that picture: it ends here when this song is another project's, or
  // has no bars to point at
  if (!sameProject || !takesGestures()) endGesture();
  // where it was, within this song, before it is drawn; another project's song starts where a page opened on it does
  if (studio.playhead != null) studio.playhead = sameProject ? inSong(studio.playhead) : null;
  if (!sameProject) $("view-curves").classList.add("open");
  render();
  drawWork(); // the work beside the title: the status's, only when it is this song's
  if (selected !== shownBefore) centerRollVertically();
  serving(studio.song.project);
  loadSelection();
  document.dispatchEvent(new CustomEvent("song", { detail: studio.song }));
}
studio.reload = load;
// Whether `project` (the open event log a server answer names) is the project of the song shown.
studio.isShown = (project) => studio.song != null && JSON.stringify(studio.song.project ?? null) === JSON.stringify(project ?? null);
studio.redraw = () => studio.song && drawArrange();
studio.render = () => studio.song && render(); // the whole picture again: the heads, the lanes and the piano roll

// The project the server named last, in its status or with the song: it can name another project before the song of
// that one is read. When that changes, the selection goes with the project before (``forgetSelection``) and a
// "project" event tells the memo pad, playback, the RMIDI check and the WAV download. ``studio.projectsServed``
// counts these changes: what was asked before the count changed was asked of another project, also when the same
// project is served again later.
let served;
let projectsServed = 0;
studio.projectsServed = () => projectsServed;
// What a request of the song shown, `what` ("RMIDI", "WAV"), is said to be of when its answer comes (rmidi.js,
// wav.js): ``title``, the title of the song it was asked for; ``earlier()``, null while no other project has been served
// since it was asked, else that title; ``failed(err)``, its failure as shown, named as that song's then, not taken for the
// song shown now.
export function askedOf(what) {
  const asked = projectsServed;
  const title = `${studio.song.info.title} · ${studio.song.file}`;
  const earlier = () => (asked === projectsServed ? null : title);
  return {
    title,
    downloads: studio.song.downloads,
    earlier,
    failed: (err) => (earlier() == null ? err : { ...err, message: `${what} of "${title}", a previously open work: ${err.message ?? err}` }),
  };
}
function serving(project) {
  const named = JSON.stringify(project ?? null);
  if (named !== served) {
    served = named;
    projectsServed++;
    document.dispatchEvent(new CustomEvent("project"));
    forgetSelection();
  }
  announce(); // what can be done follows the project served and the song shown (``load`` calls this too)
}
// Whether `project` is both the project of the song shown and the one the server named last.
studio.isCurrent = (project) => studio.isShown(project) && JSON.stringify(project ?? null) === served;

// --- readiness -----------------------------------------------------------------
// The one decision of whether what is done to the song shown can be done now (``studio.readiness``): null when it can,
// else why not, which a control that is off for it shows as its title. It can when the last status check succeeded
// (``checked``), a song is shown, and its project is the one the server names (``studio.isCurrent``). So nothing is
// done to a song before one is read, after the first read failed, while the server names another project and its
// song is not read (also when that read failed), or while the status cannot be checked (no answer, an error answer or
// one that cannot be read): a request then would go to a server that may no longer have the song shown, or none.
// What only looks at the song shown does not ask this, and stays while the status cannot be checked: what is done on the picture shown (scrolling, moving the playhead, choosing
// the track shown, Stop, typing in a draft) asks nothing of the project, and ``load`` puts it back when another
// project's song is drawn; what points at that project's own things (picking a tag, the memos' filters) asks that the
// song shown is the project served (``studio.isCurrent``). A song of the same project read again,
// or a read of it that failed, changes nothing here: the server still has that project, and says so in each answer.
// Each control that does such a thing is also off for its own reasons (a save of it waiting, no tracks), in its own
// code, which draws it from this and those together.
let checked = false;
studio.readiness = () =>
  !checked ? "The studio could not check its server's status. This comes back once a check succeeds."
  : !studio.song ? "The studio has not read the song yet."
  : !studio.isCurrent(studio.song.project) ? "The studio is reading the song of the project it has open now."
  : null;

// A control off with why, or on with its own title again (``why`` null).
export function offer(control, why) {
  control.dataset.title ??= control.title;
  control.disabled = !!why;
  control.title = why ?? control.dataset.title;
}

// After anything the readiness follows (an answer or not of a status check, the project served, the song shown): the
// controls of this script drawn from it, and a "readiness" event when it changed, for the others.
let announced;
function announce() {
  const why = studio.readiness();
  offerDownload(why);
  offerWorkLock();
  offerHeads();
  offerSelection();
  retireSelecting(); // a box being drawn that can no longer be sent goes
  pointHere(); // whether a press may select
  $("live").title = why ?? "The studio checks for changes every second";
  drawEngine();
  if (why === announced) return;
  announced = why;
  document.dispatchEvent(new CustomEvent("readiness"));
}

// --- the singing engine ----------------------------------------------------------
// Whether this computer's singing engine is ready, as the newest status says it: a fact apart from the song, its mutes
// and ``studio.readiness``, and one that only a new render asks (singing.js). Null when it is, else why not and what to
// do. It appears in Studio status, ready or not, in both views, even before the first vocal track. A
// "singing-engine" event tells a change of it, which can come with no change of the song.
let engine = { engine_ready: true };
let transcription = { engine_ready: true };
let separation = { engine_ready: true };
function whyUnavailable(item) {
  return item.engine_ready ? null : [item.engine_unavailable.message, item.engine_unavailable.hint].join(". ");
}
studio.engineWhy = () => whyUnavailable(engine);
let engineTold = null;

function downloadControl(id, title, endpoint, status) {
  const button = $("download-" + id);
  const text = $(button.getAttribute("aria-describedby"));
  let pending = false;
  function draw() {
    const item = status();
    const why = whyUnavailable(item) ?? title + ": ready";
    text.hidden = !checked;
    text.classList.toggle("not-ready", !!item.engine_warning);
    $(id + "-offer").hidden = !checked || !item.download_offer;
    button.disabled = pending || !item.download_offer || !!studio.readiness();
    if (text.textContent !== why) text.textContent = why;
  }
  button.addEventListener("click", async () => {
    if (button.disabled) return;
    pending = true;
    draw();
    showError(null, id);
    try {
      await api(endpoint, { project: studio.song.project, consent: status().download_offer });
    } catch (err) {
      showError(err.refused ? err : { code: "UNCONFIRMED", message: title + " download may have started. Check status before trying again." }, id);
    } finally {
      await poll();
      pending = false;
      draw();
    }
  });
  return draw;
}
const drawSinging = downloadControl("engine", "Singing engine", "/api/download_singing_engine", () => engine);
const drawTranscription = downloadControl("transcription", "Transcription", "/api/download_transcription", () => transcription);
const drawSeparation = downloadControl("separation", "Stem separation", "/api/download_separation", () => separation);
function drawEngine() {
  drawSinging();
  drawTranscription();
  drawSeparation();
  const why = studio.engineWhy();
  if (why === engineTold) return;
  engineTold = why;
  document.dispatchEvent(new CustomEvent("singing-engine"));
}

// The song's MIDI file, of its project: a link only while it can be downloaded (an address and a file name), none else.
function offerDownload(why) {
  const link = $("download");
  link.title = why ?? "Download MIDI";
  $("download-why").textContent = why ?? "";
  if (why) {
    link.removeAttribute("href");
    link.removeAttribute("download");
  } else {
    link.href = `/api/song.mid?${projectQuery(studio.song.project)}`;
    link.download = studio.song.downloads.mid;
  }
}

// The status checks asked so far: what one says is known to be read after everything answered before it was asked.
let statusAsked = 0;

// The newest status check whose outcome set ``checked``: an earlier one coming later says nothing.
let decided = 0;

// The first successful status binds this tab, including a page opened on the only work.
let tab = null;
const workLink = ({ file, id }) => `/?${new URLSearchParams({ file, work: id })}`;

// Links open ordinary tabs. A page never follows a selection made in another page or by MCP.
async function listWorks() {
  const dialog = $("works-dialog");
  const list = $("work-files");
  list.replaceChildren();
  const about = $("works-about");
  about.textContent = "Looking for works…";
  dialog.showModal();
  try {
    const { works, folder } = await api("/api/works");
    about.textContent = works.length ? `${folder} · ${tab ? "Open a work in a new tab" : "Choose a work"}`
      : `${folder} · Ask your assistant to create a work, then reopen Works.`;
    if (statusWork && studio.isShown(statusWork.project))
      about.textContent += ` — ${statusWork.target.path} · ${studio.song.info.title}`;
    for (const row of works) {
      const item = document.createElement(row.unavailable ? "div" : "a");
      if (row.unavailable) item.textContent = `${row.file} — ${row.unavailable.message}`;
      else {
        item.className = "button";
        item.href = workLink(row);
        if (tab) {
          item.target = "_blank";
          item.rel = "noopener";
        }
        item.textContent = row.file + (row.id === tab?.work ? " · This work" : "");
        item.addEventListener("click", () => dialog.close());
      }
      list.append(item);
    }
  } catch (err) {
    about.textContent = err.message ?? err;
  }
}
$("works").addEventListener("click", listWorks);

let locking = false;
studio.lockReason = () => studio.song?.work_locked ? "This work is locked. Unlock it to edit music or render vocals." : null;

function offerWorkLock() {
  const button = $("work-lock");
  const locked = !!studio.song?.work_locked;
  button.innerHTML = padlock(locked) + (locked ? "Unlock work" : "Lock work");
  button.setAttribute("aria-pressed", String(locked));
  button.dataset.title = locked ? "Work locked for you and the AI. Memos and mutes remain available."
    : "Protect this work from music edits, save points and new renders by you and the AI.";
  offer(button, studio.readiness() ?? (locking ? "Saving the work lock." : null));
}
$("work-lock").addEventListener("click", async () => {
  if (locking || studio.readiness()) return;
  locking = true;
  offerWorkLock();
  try {
    await change("/api/work_lock", { project: tab, work_locked: !studio.song.work_locked }, "work-lock", null, "Work lock");
  } finally {
    locking = false;
    offerWorkLock();
  }
});

// Never pair the current title with a status for another work.
let statusWork = null;
function drawWork() {
  const el = $("work-target");
  if (!statusWork || !studio.isShown(statusWork.project)) {
    el.textContent = el.title = "";
    $("works").title = "Works";
    $("works").removeAttribute("aria-description");
    return;
  }
  const { file, folder, path, made, origin } = statusWork.target;
  const title = studio.song.info.title;
  if (el.dataset.path === path && el.dataset.title === title && el.dataset.width === String(el.clientWidth) && el.hasChildNodes()) return;
  Object.assign(el.dataset, { path, title, width: el.clientWidth });
  const from = origin.kind === "copy" ? `Copied from ${origin.file}${origin.save_point ? ` at ${origin.save_point.name}` : ""}` : "New work";
  el.title = $("works").title = `Works · ${path} · ${studio.song.info.title} · ${from} · ${made}`;
  $("works").setAttribute("aria-description", `${folder} · ${file} · ${studio.song.info.title}`);
  // Preserve the beginning and end of a long filename. Works exposes the full path and title.
  const project = document.createElement("span");
  project.className = "fits";
  project.textContent = folder;
  const name = document.createElement("span");
  name.className = "fits";
  name.textContent = file;
  el.replaceChildren(project, " / ", name);
  if (name.scrollWidth > name.clientWidth) {
    const letters = Array.from(file.replace(/\.bandroom$/, ""));
    let n = Math.min(Math.ceil(letters.length / 2), Math.ceil(name.clientWidth / 8));
    name.textContent = letters.join("");
    while (name.scrollWidth > name.clientWidth && n > 1) {
      n--;
      name.textContent = letters.slice(0, n).join("") + "…" + letters.slice(-n).join("");
    }
  }
}

async function poll() {
  const asked = ++statusAsked;
  let statusRead = false;
  try {
    const query = tab ? `?${projectQuery(tab)}` : location.search;
    const { project, revision, performance, unavailable, work, work_target, engine_ready, engine_unavailable, engine_warning, download_offer, transcription: available, separation: stems } = await api(`/api/status${query}`);
    if (!tab) {
      tab = project;
      history.replaceState(null, "", workLink(work_target));
    }
    statusRead = true;
    if (asked > decided) {
      decided = asked;
      checked = true; // the status is read, whatever its song's read does below (``studio.readiness``)
      transcription = available;
      separation = stems;
      engine = { engine_ready, engine_unavailable, engine_warning, download_offer }; // drawn as the project served is announced
    }
    const changed = !studio.isCurrent(project);
    serving(project); // announces
    statusWork = { project, target: work_target };
    drawWork();
    // the picture is of one project (another may be served at this address later, whatever its revision) and follows
    // its log's revision; the sound and the held values follow the performance, which a soundfont replaced with no
    // change to the song changes too, and so does why there is none: a refusal that is no longer the one shown (a
    // soundfont put in place, another one missing) is read again, the same refusal again is not
    const playback = studio.song?.playback;
    const refusedOther = performance == null && JSON.stringify(unavailable ?? null) !== JSON.stringify(playback?.unavailable ?? null);
    // the work kept beside the song (sung lines kept, mutes set) follows its newest rows (a row put in place of another
    // has a new id), and whether it could be read;
    // while a write may have changed this project's work since it was read, it is read again whatever the status says
    // (``readAfterWrite``)
    const workOther = unreadWork === JSON.stringify(project ?? null) || JSON.stringify(work ?? null) !== JSON.stringify(studio.song?.work ?? null);
    if (changed || revision !== studio.song.revision || performance !== (playback.performance ?? null) || refusedOther || workOther)
      await load();
    setLive(true);
    showError(null, "server");
  } catch (err) {
    setLive(false);
    if (!tab && asked === 1 && err.refused) {
      await listWorks();
      if (err.code === "WORK_AMBIGUOUS") return;
    }
    if (tab && ["NO_WORK", "WORK_REPLACED", "PROJECT_REPLACED"].includes(err.code)) serving(null);
    // the status itself not read (no answer, an error answer or one that cannot be read): what the server has now is
    // not known (a failed read of the song after the status was read is said, and changes nothing here)
    if (!statusRead && asked > decided) {
      decided = asked;
      checked = false;
      announce();
    }
    // the server's own error as it answered it; else what is known: the studio did not get its update
    if (err.where === "work" || err.where === "file") {
      const file = tab?.file ?? new URLSearchParams(location.search).get("file");
      err = { ...err, hint: `${file ? `Check ${file}. ` : ""}Choose the intended file in Works.` };
    }
    showError(err.code ? err : { code: "NOT_SYNCED", message: "The studio could not update from its server", hint: "Is `bandroom-mcp studio` still running?" }, "server");
  }
}

function setLive(live) {
  $("live").classList.toggle("stale", !live);
  $("live").textContent = live ? "● synced" : "● not synced";
}

// --- helpers ---------------------------------------------------------------

const trackColor = (i) => colors[`part${i % 8}`];
const sectionColor = (name) => trackColor(studio.song.sections.findIndex((s) => s.section === name));
// A tag or memo shown when the deleted ones are not: the server's `shown`, read in this one place.
export const isLive = (item) => item.shown;
const totalTicks = () => studio.song.total_ticks || studio.song.ppq * 32; // a song with no bars yet is drawn eight 4/4 bars wide

// --- bars ------------------------------------------------------------------
// song.bars holds every bar as [start tick, beats in the bar, beat note value, ticks per beat, start in seconds], and
// song.bar_beats, row for row, where each of the bar's beats starts and then where the bar ends, both sent by the
// server. The page looks bars and beats up there and works none of them out, so a song whose time signature changes
// is drawn and counted right.

const rollScale = () => PX_PER_QUARTER / studio.song.ppq; // ppq, as the server hands it, is only the drawing scale here, never time
const barCount = () => studio.song?.bars?.length ?? 0;

// Index (0-based) of the bar a tick falls in; the last bar for ticks at or past the end.
function barIndexAt(tick) {
  return Math.max(0, lastStartAt(studio.song.bars, tick));
}
const barAt = (tick) => studio.song.bars[barIndexAt(tick)];
// Where the beats of the bar a tick falls in start, then where that bar ends (the last bar for ticks at or past the end).
const beatsAt = (tick) => studio.song.bar_beats[barIndexAt(tick)];
// Start tick of bar n (1-based); bar count + 1 is the end of the song.
const barStart = (n) => (n <= barCount() ? studio.song.bars[n - 1][0] : totalTicks());
studio.barTicksAt = (tick) => {
  if (!barCount()) return studio.song.ppq * 4; // no bars yet: the width of one drawn 4/4 bar
  const beats = beatsAt(tick);
  return beats[beats.length - 1] - beats[0];
};

const timeSigAt = (tick) => {
  if (!barCount()) return studio.song.info.time_sig;
  const bar = barAt(tick);
  return `${bar[1]}/${bar[2]}`;
};
const keyAt = (tick) => spanAt(studio.song.keys, tick)?.[1];

// Every beat line up to the end, with whether it starts a bar.
function beatLines() {
  const out = [];
  if (!barCount()) return out;
  for (const beats of studio.song.bar_beats) beats.slice(0, -1).forEach((tick, beat) => out.push({ tick, isBar: beat === 0 }));
  out.push({ tick: totalTicks(), isBar: true });
  return out;
}

function canvas2d(canvas, w, h) {
  const dpr = window.devicePixelRatio || 1;
  canvas.style.width = `${w}px`;
  canvas.style.height = `${h}px`;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.font = "11px -apple-system, BlinkMacSystemFont, sans-serif";
  ctx.textBaseline = "middle";
  return ctx;
}

// Text drawn on a canvas, shortened with an ellipsis to fit `width`: names are kept whole in the song and only
// shortened on screen, as the HTML text is with `text-overflow: ellipsis`.
function fitText(ctx, text, width) {
  if (ctx.measureText(text).width <= width) return text;
  let low = 0;
  let high = text.length;
  while (low < high) {
    const mid = Math.ceil((low + high) / 2);
    if (ctx.measureText(text.slice(0, mid) + "…").width <= width) low = mid;
    else high = mid - 1;
  }
  return low ? text.slice(0, low) + "…" : "";
}

function formatPosition(tick) {
  if (!barCount()) return "1 : 1";
  const beats = beatsAt(tick);
  // the beat it is in, counted from 1: the last start at or before it; the bar's last beat at or past its end
  const beat = Math.min(lastStartAt(beats, tick, null) + 1, beats.length - 1);
  return `${barIndexAt(tick) + 1} : ${Math.max(1, beat)}`;
}

// --- drawing ---------------------------------------------------------------

function render() {
  const p = studio.song.info;
  $("title").textContent = $("title").title = p.title; // shortened on screen, whole on hover
  // The system the synthesizer plays in, as it holds it: [tick, system] where it changes.
  const named = { gm: "General MIDI 1", gm2: "General MIDI 2", gs: "GS", xg: "XG" };
  const systems = studio.song.systems.map(([tick, system], i) => (i ? `${named[system] ?? system} from bar ${barIndexAt(tick) + 1}` : named[system] ?? system));
  $("revision").textContent = `Rev ${studio.song.revision}`;
  $("system").textContent = systems.length ? `Synthesizer · ${systems.join(", then ")}` : "";
  const differences = studio.song.soundfont_differences;
  const first = differences?.[0];
  showError(first ? {
    code: "SOUNDFONT",
    message: first.requested_lsb !== undefined
      ? `${first.track} at ${first.at} requested bank LSB ${first.requested_lsb} in ${first.requested}. The synthesizer selected LSB ${first.selected_lsb}.`
      : `${first.track} at ${first.at} requested ${first.requested}. ${first.selected ? `The synthesizer selected ${first.selected}.` : "No selection was confirmed."}`,
    hint: differences.length > 1 ? `${differences.length} selections differ or are unconfirmed. Ask the AI to check the MIDI for details.` : undefined,
  } : null, "soundfont-selection");
  showError(studio.song.held_unavailable ? { ...studio.song.held_unavailable, message: `What the synthesizer holds cannot be read: ${studio.song.held_unavailable.message}` } : null, "held");
  document.title = `${studio.song.file} · ${p.title} — Bandroom Studio`;
  renderHeads();
  layoutScore();
  drawArrange();
  drawRoll();
  syncPanels();
  updateSounding(); // the picker, if open, shows the song as it is now
  syncTransport();
}

// The padlock a lock button shows: shut while the AI is locked off the track, open otherwise.
const padlock = (shut) =>
  `<svg viewBox="0 0 12 14" width="12" height="14" aria-hidden="true"><path d="M3 6V4a3 3 0 0 1 6 0${shut ? "v2" : ""}" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="1" y="6" width="10" height="7" rx="1.5" fill="currentColor"/></svg>`;
// The speaker every mute shows (a head's and the one for every track): the part drawn is the button's state, its
// aria-pressed, as the stylesheet picks it: sounding (on), crossed (off), one wave (some tracks off), a question (what
// is switched off is not known).
const SPEAKER = `<svg viewBox="0 0 16 14" width="16" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round">`
  + `<path d="M1.5 5h3l4-3.5v11l-4-3.5h-3z" fill="currentColor" stroke="none"/><path class="on" d="M11 4.5a3.5 3.5 0 0 1 0 5M12.5 2.5a6.5 6.5 0 0 1 0 9"/>`
  + `<path class="off" d="M11 5l4 4M15 5l-4 4"/><path class="some" d="M11 4.5a3.5 3.5 0 0 1 0 5"/><path class="unknown" d="M11 5a2 2 0 1 1 2.5 1.9c-.5.2-.5.6-.5 1.1M13 10.6v.1"/></svg>`;

// A small button on a head: its own action only, by pointer or keys. It never focuses or picks its track, nor clears
// the bars selected (a button is not a press on the song).
function headButton(className, label, pressed, action) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.setAttribute("aria-label", label);
  button.title = button.dataset.title = label;
  if (pressed != null) button.setAttribute("aria-pressed", String(pressed));
  button.onclick = (e) => {
    e.stopPropagation(); // not a press on the head
    action();
  };
  return button;
}

// Track and Mix share the same independent controls. Pressing the name or its surrounding row focuses or picks it.
function renderHeads() {
  const heads = $("heads");
  const active = heads.contains(document.activeElement) ? document.activeElement : null;
  const row = active?.closest(".head")?.dataset.track;
  const control = active?.classList[0];
  const project = studio.song.project; // the project these rows, and what is done from them, are of
  heads.replaceChildren(
    ...lanes.map(({ id, name, vocal, row: t }, i) => {
      const el = document.createElement("div");
      const key = `track:${id}`;
      const focused = vocal ? focusedVocal === id : id === selected && focusedVocal === null;
      el.className = "head" + (vocal ? " vocal-head" : "") + (focused ? " selected" : "");
      el.dataset.track = id;
      el.style.borderLeftColor = trackColor(i);
      const muted = studio.muted.has(id);
      el.classList.toggle("muted", muted);
      el.innerHTML = `<button class="name fits"></button><div class="detail fits"></div>`;
      const mute = headButton("mute", muted ? `Unmute ${name}` : `Mute ${name}: Play and what an AI hears leave it out (the song is not changed)`,
        muted, () => saveMute([id], !muted, project));
      mute.innerHTML = SPEAKER;
      mute.dataset.track = id;
      el.prepend(mute);
      const nameEl = el.querySelector(".name");
      nameEl.textContent = nameEl.title = name;
      nameEl.setAttribute("aria-pressed", String(focused));
      el.onclick = (e) => studio.pressHead(key, e);
      const locked = t.owner === "human";
      const lock = headButton("lock", locked ? `Unlock ${name} for AI editing` : `Lock ${name} against AI edits`,
        locked, () => setOwner(id, !locked, project));
      lock.innerHTML = padlock(locked);
      lock.dataset.track = id;
      el.prepend(lock);
      if (!studio.mixView && !vocal && t.mix.volume === 0) {
        const zero = document.createElement("span");
        zero.className = "vol-zero";
        zero.textContent = "Vol 0";
        zero.title = `${name}: base volume is zero. Automation may override it. Change it in Mix.`;
        el.append(zero);
      }
      if (vocal) studio.vocalHead?.(el, t, project);
      else {
        el.querySelector(".detail").replaceChildren(instrumentPicker(t, project));
        el.title = headTitle(t);
      }
      studio.mixHead?.(el, key); // its level and whether it is picked, in the Mix view (mix.js)
      return el;
    }),
  );
  if (!lanes.length) heads.innerHTML = `<div class="head"><div class="detail">No tracks yet</div></div>`;
  offerHeads();
  if (row && control) heads.querySelector(`.head[data-track="${row}"] .${control}`)?.focus({ preventScroll: true });
}

// A track can skip its starting setting and still send explicit program changes, even at tick zero.
export const skipsStartingInstrument = (track) => track?.instrument_at_start === false;

// Where the track goes and what it sets there besides the sound's name: its port and channel, the further ones it sets up
// at its start (on its own port where one names none), the others it sends to, the tracks that share them, bank numbers
// that are not 0, tuning, modulation depth range, GS part settings, and its system exclusive and sequencer-specific events.
function channelNote(t) {
  const parts = [`Port ${t.port}, channel ${t.channel}`];
  const places = (channels) => channels.map((c) => `port ${c.port ?? t.port} channel ${c.channel}`).join(", ");
  if (t.setup_channels) parts.push(`also sets up ${places(t.setup_channels)}`);
  if (t.other_channels) parts.push(`also sends to ${places(t.other_channels)}`);
  if (t.shares_channel) parts.push(...Object.entries(t.shares_channel).map(([where, tracks]) => `shares ${where} with ${tracks.join(", ")}`));
  const skipped = skipsStartingInstrument(t);
  if (skipped) parts.push("starting instrument setting not sent");
  if (t.bank || t.bank_lsb) parts.push(`${skipped ? "Stored setting" : "Written at start"}: program ${t.program}, bank ${t.bank}, bank LSB ${t.bank_lsb}`);
  if (t.coarse_tuning != null) parts.push(`coarse tuning ${t.coarse_tuning > 0 ? "+" : ""}${t.coarse_tuning} semitones`);
  if (t.fine_tuning != null) parts.push(`fine tuning ${t.fine_tuning > 0 ? "+" : ""}${t.fine_tuning} cents`);
  if (t.modulation_depth_range != null) parts.push(`modulation depth range ${t.modulation_depth_range} semitones`);
  if (t.bends_beyond_range) {
    const { from, to, widest, bend_range } = t.bends_beyond_range;
    parts.push(`Between ${from} and ${to}, bends written up to ${widest} semitones play in a bend range of ${bend_range}, so they stop there`);
  }
  for (const [group, what] of Object.entries({ gs: "GS part settings", xg: "XG part settings", synthesizer: "synthesizer settings" }))
    if (t[group]) parts.push(`${what}: ${Object.keys(t[group]).join(", ")}`);
  const count = (n, what) => (n ? [`${n} ${what}${n > 1 ? "s" : ""}`] : []);
  const sent = (type) => (t.exclusive_played ?? []).filter(([, sentType]) => sentType === type).length; // what the file sends, not what is kept past the end
  parts.push(...count(sent("system_exclusive"), "system exclusive message"), ...count(sent("sequencer_specific"), "sequencer-specific event"));
  return parts.length ? `\n${parts.join("\n")}` : "";
}

// Lock or unlock a track: recorded in the song as the person, like any change. ``project``: the project of
// the row the person pressed, which the track id is of.
// A head's Lock can be pressed only while the song shown can be worked on (``studio.readiness``), and not while a lock or
// unlock of that track sent from there is waiting for its answer (``lockSaves``, by project and track id, which a
// redraw of the heads keeps; the other tracks' stay as they are). Its sound button opens the picker, and a vocal track's
// ⓘ reads what its render was given (vocals.js), only while the song can be worked on. Each mute is offered by its own
// rule (``muteWhy``). All drawn here (``offerHeads``), whenever the heads are drawn, the readiness is told
// (``announce``), a save is sent or answered, or a render is read (vocals.js).
const lockSaves = new Set();
const lockKey = (project, track) => `${JSON.stringify(project ?? null)} ${track}`;
const lockWhy = (project, track) =>
  studio.readiness() ?? studio.lockReason() ?? (lockSaves.has(lockKey(project, "all")) || lockSaves.has(lockKey(project, track)) ? "This track's lock is being saved." : null);

export function offerHeads() {
  if (!studio.song) return;
  for (const lock of document.querySelectorAll("#heads .lock")) offer(lock, lockWhy(studio.song.project, lock.dataset.track)); // the key reads the id as text either way
  for (const asks of document.querySelectorAll("#heads .instrument, #heads .info")) offer(asks, studio.readiness());
  for (const mute of document.querySelectorAll("#heads .mute")) {
    const id = Number(mute.dataset.track);
    offer(mute, muteWhy(studio.muted.has(id) ? [id] : []));
    if (!studio.mutesKnown) mute.removeAttribute("aria-pressed"); // not known: said neither on nor off
  }
  const button = $("lock-all");
  const count = lanes.filter(({ row }) => row.owner === "human").length;
  const all = count > 0 && count === lanes.length;
  const label = all ? "Unlock all tracks for AI editing" : `${count ? "Some tracks locked. " : ""}Lock all tracks against AI edits`;
  button.dataset.title = label;
  button.setAttribute("aria-label", label);
  button.setAttribute("aria-pressed", all ? "true" : count ? "mixed" : "false");
  button.innerHTML = padlock(all);
  offer(button, studio.readiness() ?? studio.lockReason() ?? (lockSaves.size ? "Saving track locks." : !lanes.length ? "No tracks." : null));
  button.onclick = () => setOwner("all", !all, studio.song.project);
  drawMuteAll();
}

// --- mutes ---------------------------------------------------------------------
// What is switched off is kept with the work, for Play and for what an AI hears alike, and only the song read says it
// (``adoptMutes``). A mute is offered while the song shown can be worked on, its mutes are known, no mute is being saved
// and no instance is being prepared to play (playback.js ``studio.playState``: whether it may play is decided by what
// is switched on before it is asked for, and again while it is prepared); it names the tracks by id, as the song shown has them.
// While the song plays, tracks (`on`: the ids a press would switch on) are switched on only when every render among them
// is read (vocals.js ``studio.renderWhy``): what plays goes on, and the press, for one track or all, is made whole or
// not at all. Every mute, and the choice before Play to switch vocal tracks off (singing.js), is offered by this one rule.
let muting = false;
export function muteWhy(on = []) {
  const why = studio.readiness();
  if (why) return why;
  if (!studio.mutesKnown) return "What is switched off cannot be read now.";
  if (muting) return "A mute is being saved.";
  const state = studio.playState?.();
  if (state === "preparing") return "The song is being prepared to play. Switch tracks on or off once it plays, or press Stop.";
  const unheard = state === "playing" ? on.map((id) => studio.renderWhy(id)).find(Boolean) : null;
  return unheard ? `${unheard} Switch it on once it is read, or press Stop first.` : null;
}

// The one change of the mutes: the song's answer. Every change goes to playback too (``studio.onMute``), so what plays
// and what the heads show are the same, and is told (a "mutes" event) to what else asks whether they are known. A song
// whose work could not be read (``muted`` null), or one of a project whose work a write may have changed since it was
// read (``unreadWork``), switches nothing on: its mutes are not known, shown as such on every mute, what plays stops and
// Play waits until a read says them (playback.js), and Sing waits too (singing.js).
function adoptMutes(song) {
  const known = song.muted != null && unreadWork !== JSON.stringify(song.project ?? null);
  const tracks = new Set(known ? song.muted : []);
  const same = (a, b) => a.size === b.size && [...a].every((x) => b.has(x));
  document.body.classList.toggle("mutes-unknown", !known);
  if (known === studio.mutesKnown && same(tracks, studio.muted)) return;
  studio.muted = tracks;
  studio.mutesKnown = known;
  studio.onMute?.();
  document.dispatchEvent(new CustomEvent("mutes"));
}

// A write to the work (a mute, a sung line) ends in one of three ways the page knows: refused (nothing was kept: what
// was read before still stands), saved (kept: the read that follows says the work as it is now; what plays goes on
// meanwhile), or unconfirmed (the reply was lost, or the server could not confirm it: it may have been kept). From the
// moment an outcome is unconfirmed, and from a saved one's read failing, what was read before is no evidence of the
// project's work (``unreadWork``): nothing is switched, sung or played on it, what plays stops (``adoptMutes``), and
// only a read of that same project that says its work gives it back (``load``; each status check reads again while it
// holds). A read whose work could not be read says nothing of it either (``muted`` null). ``outcome``: "refused",
// "saved" or "unconfirmed"; ``project``: the project written to. What the read failed with, or null.
let unreadWork = null; // the project (as JSON) whose work the page has not read since a write changed or may have changed it
function workUnread(project) {
  unreadWork = JSON.stringify(project ?? null);
  if (!studio.song) return;
  adoptMutes(studio.song);
  offerHeads();
}
export async function readAfterWrite(outcome, project) {
  if (outcome === "unconfirmed") workUnread(project); // before the read, however long it takes
  try {
    await load();
    return null;
  } catch (err) {
    if (outcome === "saved") workUnread(project);
    return err;
  }
}

// Switch tracks (by id, instrument and vocal) of the song of `project` off (`muted`) or on, all of them or none: kept by
// the server, then read back with the song. `all`: the gesture is every track, which the server refuses when the song
// has others now. A reply lost, or a save the server cannot confirm (WORK_UNCONFIRMED), is not taken as kept or as not
// kept: the song read after it says what is switched off (``readAfterWrite``).
export async function saveMute(tracks, muted, project = studio.song?.project, all = false) {
  if (muteWhy(muted ? [] : tracks)) return;
  muting = true;
  offerHeads();
  let failed = null;
  let outcome = "saved";
  try {
    await api("/api/mute", { project, tracks, muted, ...(all ? { all } : {}) });
  } catch (err) {
    outcome = err.refused && err.code !== "WORK_UNCONFIRMED" ? "refused" : "unconfirmed";
    failed = outcome === "refused" ? { ...err, message: `Mute refused. ${err.message}` } : {
      code: "UNCONFIRMED", message: `The mute may have been saved. ${err.message ?? err}`,
      hint: "Nothing is switched or played until what is switched off is read again; then the heads show it.",
    };
  } finally {
    muting = false;
  }
  showError(failed, "mute");
  const unread = await readAfterWrite(outcome, project);
  if (unread)
    showError({ code: "REFRESH_FAILED", message: `${outcome === "saved" ? "The mute was saved. " : ""}Could not read the song again. ${unread.message ?? unread}`,
      hint: outcome === "refused" ? "What is switched off is as it was. The studio reads the song again on its next check."
        : "What is switched off is not known until it is read: nothing is switched or played until then. The studio reads it again on its next check." }, Symbol("refresh"));
  offerHeads();
}
studio.saveMute = saveMute;
document.addEventListener("transport", offerHeads); // a preparation to play begins or ends (``muteWhy``)

// Every track of the song shown at once, instrument and vocal: pressed when all are switched off, mixed when some
// are, not pressed when none is, and none of these while what is switched off is not known (it then says why it is off).
// Its speaker shows which (``SPEAKER``). Before a song read says the mutes, they are not known, and every mute shows so.
$("mute-all").innerHTML = SPEAKER;
document.body.classList.toggle("mutes-unknown", !studio.mutesKnown);
function drawMuteAll() {
  const button = $("mute-all");
  if (!button || !studio.song) return;
  const tracks = lanes.map((lane) => lane.id);
  const off = tracks.filter((id) => studio.muted.has(id)).length;
  const pressed = tracks.length > 0 && off === tracks.length;
  const state = off === 0 ? "false" : pressed ? "true" : "mixed";
  if (studio.mutesKnown) button.setAttribute("aria-pressed", state);
  else button.removeAttribute("aria-pressed");
  const label = pressed ? "Unmute every track" : "Mute every track";
  button.setAttribute("aria-label", label);
  button.dataset.title = label;
  offer(button, muteWhy(pressed ? tracks : []) ?? (tracks.length ? null : "The song has no tracks."));
  button.onclick = () => saveMute(tracks, !pressed, studio.song.project, true);
}

async function setOwner(track, locked, project) {
  const key = lockKey(project, track);
  lockSaves.add(key);
  offerHeads();
  try {
    if (track === "all") await change("/api/track_locks", { tracks: lanes.map((t) => t.id), locked, project }, "track", null, "Track locks");
    else await change("/api/track", { track, owner: locked ? "human" : studio.song.main_agent, project }, "track", null, "Track lock");
  } finally {
    lockSaves.delete(key);
    offerHeads();
  }
}

// What a track's parts have selected where the playhead is, as the synthesizer holds it, for every display of it (the
// head's button and hover text, the piano roll's title, the picker's current mark): each part that receives the
// track's channels there, with its sound (a chosen preset, or null with a sound_reason distinguishing a miss, an
// unobserved selection and a sound that cannot be played). The list is empty where no part receives one. Null when what
// the synthesizer holds cannot be read.
export function soundsHere(t) {
  if (studio.song.held_unavailable) return null;
  return spanAt(t.sounds, studio.playhead ?? 0)?.[1] ?? [];
}

// What a track's head says of its sound where the playhead is (``soundsHere``): the name on its button, the soundfont
// file beside it, and the lines of its hover text. A part is named as the studio counts parts, from 1 (part 0 of the
// reads is Part 1). What a part selected is what a new attack there starts with, not what a sounding voice uses: a
// voice keeps the preset it started with, also when a later note takes it over, and the reads say nothing of voices
// (``held_limit``, the last line). A preset is given by where its soundfont files it: a kit of the drum bank by its
// program, any other preset by its program and bank, and whether the synthesizer takes it as a drum kit.
// The written starting instrument stays in the editing information even without a selection, with the soundfont it
// plays from as the work keeps it (``resource``), whichever soundfont is the default now. A track with notes that need a
// sound that cannot be played (``lacking``, `needed`), its own or that of a track it shares a channel with, is not
// played: its head says why. `needed` is null when the synthesizer's read failed, which alone tells whose notes need it.
function soundText(t) {
  const here = soundsHere(t);
  const kept = t.resource ? `requests ${t.resource.soundfont}` : "keeps no soundfont";
  const written = skipsStartingInstrument(t) ? "This track skips its starting instrument setting." : `Written at start: ${t.instrument_name}, ${kept}`;
  const lacks = (t.lacking ?? []).map((e) => `${e.track === t.track ? "" : `${e.track}'s sound, `}${e.soundfont ?? "No soundfont"}: ${e.message}`);
  if (t.lacking?.some((e) => e.needed))
    return { name: "cannot be played", file: null, lines: [...lacks, "It is not played: switch it off to play the rest.", written] };
  const unread = lacks.length ? ["Whose notes need that sound is not known, so the song is not played unless every instrument track is switched off."] : [];
  if (!here) return { name: "read unavailable", file: null, lines: ["What the synthesizer holds cannot be read.", ...lacks, ...unread, written] };
  const limit = studio.song.held_limit;
  if (!here.length) return { name: "not received", file: null, lines: [`No part receives ${t.receivers_by_channel ? "a channel it sends to" : `port ${t.port} channel ${t.channel}`} here.`, written, limit] };
  const numbers = (s) =>
    `program ${s.program}, bank ${s.bank}, bank LSB ${s.bank_lsb}${s.drum_bank ? " in the drum bank" : s.drums ? ", a drum kit to the synthesizer" : ""}`;
  const parts = here.map(({ part, sound, sound_reason }) => {
    const who = `Part ${part + 1}`;
    if (!sound) {
      if (sound_reason.code === "no_preset") {
        return { name: "no preset", file: null, line: `${who} found no preset for ${numbers(sound_reason.requested)}` };
      }
      if (sound_reason.message)
        return { name: "cannot be played", file: null, line: `${who} has a sound selected that cannot be played. ${sound_reason.soundfont ?? "No soundfont"}: ${sound_reason.message}` };
      return { name: "selection unknown", file: null, line: `${who} has no recorded selection here.` };
    }
    const file = sound.soundfont ?? null; // the file the preset came from, the default one too
    const locator = sound.drum_bank ? `drum bank, program ${sound.program}` : numbers(sound);
    return { name: sound.name, file, line: `${who} has selected ${sound.name}${file ? ` from ${file}` : ""} (${locator})` };
  });
  const files = [...new Set(parts.map((p) => p.file))];
  return { name: [...new Set(parts.map((p) => p.name))].join(" + "), file: files.length === 1 ? files[0] : null, lines: [...parts.map((p) => p.line), written, limit] };
}

// A track head's hover text: the track, its selection at the playhead, and what it sets on its channel.
function headTitle(t) {
  return `${t.track}\n${soundText(t).name}${channelNote(t)}${t.owner === "human" ? "\nlocked: the AI may not change it" : ""}${t.style ? "\n" + t.style : ""}`;
}

// The track's sound: a button that opens the sound picker (sounds.js). It names the selection where the
// playhead is; one from a soundfont other than the default one shows that soundfont's file.
function instrumentPicker(t, project) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "instrument fits";
  button.dataset.track = t.id;
  fillPicker(button, t);
  button.addEventListener("click", (e) => {
    e.stopPropagation(); // do not select the track
    studio.openSoundPicker?.(t, project);
  });
  return button;
}

function fillPicker(button, t) {
  const { name, file, lines } = soundText(t);
  const action = skipsStartingInstrument(t) ? `Preview sounds for ${t.track}.` : `Preview or change ${t.track}'s starting instrument. The notes stay.`;
  const title = `${lines.join("\n")}\n${action}`;
  const shown = `${name}|${file ?? ""}|${title}`; // all the button shows
  if (button.dataset.shown === shown) return;
  button.dataset.shown = shown;
  button.textContent = name;
  if (file) {
    const font = document.createElement("span");
    font.className = "instrument-font";
    font.textContent = file.split("/").pop();
    button.append(font);
  }
  button.dataset.title = title; // its own title, which it shows while it can be pressed (``offer``)
  if (!button.disabled) button.title = title;
}

// Every display of the selection where the playhead is, brought up to date: each head's button and hover
// text, and the sound picker's current mark when it is open.
function updateSounding() {
  for (const button of document.querySelectorAll("#heads .instrument")) {
    const t = trackWithId(Number(button.dataset.track));
    if (!t) continue;
    fillPicker(button, t);
    const head = button.closest(".head");
    const title = headTitle(t);
    if (head && head.title !== title) head.title = title;
  }
  studio.onSounding?.();
}

// Only the visible area needs a canvas. The ruler and lanes share bar edges, scroll and inverse hit testing.
// A short bar (including a partial imported bar) still has room for its number and memo button.
const score = $("score");
let scale;
function layoutScore() {
  const width = Math.max(1, score.clientWidth - HEAD_W);
  const total = totalTicks();
  const minWidth = 38 + 7 * String(barCount()).length;
  let end = 0;
  const edges = studio.song.bars.map(([start], i) => {
    const left = end;
    end += Math.max(minWidth, width * (barStart(i + 2) - start) / total);
    return [start, left];
  });
  if (!edges.length) edges.push([0, 0]);
  edges.push([total, end || width]);
  score.style.setProperty("--song-w", `${Math.max(width, Math.round(end))}px`);
  scale = { width, px: (tick) => interpolate(tick, 0, 1, edges), tick: (px) => interpolate(px, 1, 0, edges) };
  const marks = $("memo-marks");
  const focused = marks.contains(document.activeElement) ? document.activeElement.dataset.bar : null;
  const bars = new Set();
  for (const tag of studio.song.tags) {
    if (!isLive(tag)) continue;
    for (const [a, b] of tag.location?.ranges ?? []) for (let n = a; n <= b; n++) bars.add(n);
  }
  marks.replaceChildren(...[...bars].sort((a, b) => a - b).map((n) => {
    const button = headButton("memo-mark", `Memos at bar ${n}`, null, () => {
      if (studio.isCurrent(studio.song.project)) document.dispatchEvent(new CustomEvent("memo-bar", { detail: n }));
    });
    button.dataset.bar = n;
    button.style.left = `${edges[n][1] - 28}px`;
    button.innerHTML = '<svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M2 3h16v11H8l-5 4v-4H2zM5 7h10M5 10h6"/></svg>';
    return button;
  }));
  if (focused) marks.querySelector(`[data-bar="${focused}"]`)?.focus({ preventScroll: true });
}

function drawArrange() {
  if (!scale) return;
  const { width: w, px: x } = scale;
  const left = score.scrollLeft;
  const top = score.scrollTop;
  const h = Math.min(lanes.length * ROW_H, Math.max(score.clientHeight - RULER_H, 0));
  const ruler = canvas2d($("ruler"), w, RULER_H);
  const ctx = canvas2d($("arrange"), w, h);
  ruler.translate(-left, 0);
  ctx.translate(-left, -top);
  if (!barCount()) {
    ruler.fillStyle = colors.dim;
    ruler.fillText("Ask your assistant to set the song structure.", 12, RULER_H / 2);
    return;
  }
  for (const section of studio.song.sections) {
    const start = x(section.start_tick);
    const end = x(section.start_tick + section.ticks);
    if (start > left + w || end < left) continue;
    ruler.fillStyle = sectionColor(section.section);
    ruler.globalAlpha = .13;
    ruler.fillRect(start, 0, end - start - 1, 24);
    ruler.globalAlpha = 1;
    ruler.fillStyle = colors.text;
    const label = Math.max(start, left);
    ruler.fillText(fitText(ruler, `${section.section} · ${section.bars}`, end - label - 12), label + 6, 12);
  }
  const box = selectionBox();
  const first = barIndexAt(scale.tick(left));
  for (let i = first; i < barCount(); i++) {
    const bx = x(barStart(i + 1));
    if (bx > left + w) break;
    ruler.fillStyle = colors.grid;
    ruler.fillRect(bx, 24, 1, RULER_H - 24);
    ruler.fillStyle = colors.dim;
    ruler.fillText(String(i + 1), bx + 5, 39);
    ctx.fillStyle = colors.line;
    ctx.fillRect(bx, top, 1, h);
  }
  for (const id of new Set([studio.hoverTag, studio.focusTag])) {
    if (!id) continue;
    const tag = studio.song.tags.find((t) => t.created_at_revision === id);
    for (const [start, end] of tag?.location?.ranges ?? []) {
      const x0 = x(barStart(start)), width = x(barStart(end + 1)) - x0;
      ruler.fillStyle = colors.tag;
      ruler.fillRect(x0, 24, width, 3);
      ctx.fillStyle = colors.tag + "18";
      ctx.fillRect(x0, top, width, h);
    }
  }
  if (box) {
    ruler.fillStyle = colors.accent;
    const start = x(barStart(box.fromBar));
    ruler.fillRect(start, RULER_H - 3, x(barStart(box.toBar + 1)) - start, 3);
  }

  lanes.forEach(({ id, vocal, row: t }, i) => {
    const y = i * ROW_H;
    if (y + ROW_H < top || y > top + h) return;
    const focused = !studio.mixView && (vocal ? focusedVocal === id : id === selected && focusedVocal === null);
    if (focused) {
      ctx.fillStyle = colors.accent + "0e";
      ctx.fillRect(left, y, w, ROW_H);
    }
    ctx.fillStyle = colors.line;
    ctx.fillRect(left, y + ROW_H - 1, w, 1);
    const color = trackColor(i);
    ctx.globalAlpha = studio.muted.has(id) ? .42 : 1;
    if (vocal) studio.drawVocalLane?.(ctx, t, color, y, ROW_H, scale);
    else {
      let lo = 127, hi = 0;
      for (const note of t.notes) {
        lo = Math.min(lo, note[2]);
        hi = Math.max(hi, note[2]);
      }
      for (const s of studio.song.sections) {
        if (!t.clips[s.section]) continue;
        const x0 = x(s.start_tick) + 1;
        const x1 = x(s.start_tick + s.ticks) - 2;
        ctx.fillStyle = color + "24";
        ctx.fillRect(x0, y + 4, x1 - x0, ROW_H - 8);
        ctx.strokeStyle = color + "92";
        ctx.strokeRect(x0 + .5, y + 4.5, x1 - x0 - 1, ROW_H - 9);
      }
      ctx.fillStyle = color;
      for (const [start, dur, pitch] of t.notes) {
        const x0 = x(start), x1 = x(start + dur);
        if (x0 > left + w || x1 < left) continue;
        const ny = y + ROW_H - 10 - ((pitch - lo) / Math.max(1, hi - lo)) * (ROW_H - 18);
        ctx.fillRect(x0, ny, Math.max(x1 - x0, 1), 2);
      }
    }
    ctx.globalAlpha = 1;
    if (box?.tracks.includes(id)) {
      const x0 = x(barStart(box.fromBar)), width = x(barStart(box.toBar + 1)) - x0;
      ctx.fillStyle = colors.accent + "20";
      ctx.fillRect(x0, y, width, ROW_H);
      ctx.strokeStyle = colors.accent;
      ctx.lineWidth = 1.5;
      ctx.strokeRect(x0 + 1, y + 1, width - 2, ROW_H - 2);
    }
  });
  if (studio.playhead != null) {
    const px = x(studio.playhead);
    drawHead(ruler, px, RULER_H);
    ctx.fillStyle = colors.play;
    ctx.fillRect(px - .75, top, 1.5, h);
  }
}
score.addEventListener("scroll", drawArrange);

// The playhead line with a handle on top: the line can be dragged left and right.
function drawHead(ctx, px, h) {
  ctx.fillStyle = colors.play;
  ctx.fillRect(px - 0.75, 0, 1.5, h);
  ctx.beginPath();
  ctx.moveTo(px - 6, 0);
  ctx.lineTo(px + 6, 0);
  ctx.lineTo(px + 6, 6);
  ctx.lineTo(px, 12);
  ctx.lineTo(px - 6, 6);
  ctx.closePath();
  ctx.fill();
}

function rollRows(track) {
  if (!track) return [];
  const pitches = [...new Set(track.notes.map((n) => n[2]))];
  if (track.drums) {
    return pitches.sort((a, b) => b - a);
  }
  let lo = pitches.length ? Math.min(...pitches) - 3 : 48;
  let hi = pitches.length ? Math.max(...pitches) + 3 : 72;
  while (hi - lo < 24) {
    lo -= 1;
    hi += 1;
  }
  lo = Math.max(lo, 0);
  hi = Math.min(hi, 127);
  const rows = [];
  for (let p = hi; p >= lo; p--) rows.push(p);
  return rows;
}

// The same pitch names the server supplies for the score, including the pitches of drum keys.
const pitchName = (p) => studio.song.pitch_names[p];

function drawRoll() {
  const index = trackRow(selected); // its lane, for its color
  const track = trackWithId(selected);
  $("editor-title").textContent = $("editor-title").title = track ? `${track.track} — ${soundText(track).name}` : "Piano roll";
  const rows = rollRows(track);
  const kh = track?.drums ? DRUM_KEY_H : KEY_H;
  const rowOf = new Map(rows.map((p, i) => [p, i]));
  const h = Math.max(rows.length * kh, 1);
  const total = totalTicks();
  const scale = rollScale();
  const w = Math.max(0, $("roll-scroll").clientWidth - HEAD_W);
  if (!w) return drawCurves(); // refresh available lanes even when Memos covers the editor
  $("roll-surface").style.width = `${Math.max(w, Math.ceil(total * scale))}px`;

  // keys
  const keys = canvas2d($("keys"), HEAD_W, h);
  rows.forEach((p, i) => {
    const y = i * kh;
    keys.fillStyle = track.drums ? (i % 2 ? colors.shade : colors.panel) : BLACK.has(p % 12) ? colors.shade : colors.panel;
    keys.fillRect(0, y, HEAD_W, kh);
    keys.fillStyle = colors.line;
    keys.fillRect(0, y + kh - 1, HEAD_W, 1);
    // General MIDI's drum names only on a kit of a soundfont the person says is a General MIDI one: no other says what its keys are
    const drum = track.general_midi ? studio.song.drum_names[p] ?? "" : "";
    const label = track.drums ? `${drum} ${pitchName(p)}` : p % 12 === 0 ? pitchName(p) : "";
    if (label) {
      keys.fillStyle = colors.dim;
      keys.fillText(label.trim(), 8, y + kh / 2);
    }
  });

  // grid
  const ctx = canvas2d($("roll"), w, h);
  const left = rollOffset();
  ctx.translate(-left, 0);
  rows.forEach((p, i) => {
    ctx.fillStyle = !track.drums && BLACK.has(p % 12) ? colors.shade : colors.panel;
    ctx.fillRect(left, i * kh, w, kh);
    ctx.fillStyle = colors.sub;
    ctx.fillRect(left, i * kh + kh - 1, w, 1);
  });
  for (const line of beatLines()) {
    ctx.fillStyle = line.isBar ? colors.grid : colors.sub;
    ctx.fillRect(Math.round(line.tick * scale), 0, 1, h);
  }
  for (const s of studio.song.sections) {
    ctx.fillStyle = sectionColor(s.section);
    ctx.fillRect(Math.round(s.start_tick * scale), 0, 2, h);
  }

  // notes
  if (track) {
    const color = trackColor(index);
    for (const [start, dur, pitch, vel] of track.notes) {
      const row = rowOf.get(pitch);
      if (row === undefined) continue;
      ctx.globalAlpha = 0.45 + (vel / 127) * 0.55;
      ctx.fillStyle = color;
      ctx.fillRect(start * scale + 0.5, row * kh + 1, Math.max(dur * scale - 1, 2), kh - 2);
    }
    ctx.globalAlpha = 1;
  }

  if (studio.playhead != null) drawHead(ctx, studio.playhead * scale, h);
  drawCurves();
}

// --- automation ------------------------------------------------------------------
// Under the piano roll: what the synthesizer holds for the selected track besides
// its notes, and under that, what it holds for the whole song: the values the
// AI's performed read shows (the engine's), each as a lane, a value that stays
// the same as a flat one. A track's lanes are those of the parts that receive its
// channel (first, which parts those are), each named with its part when there
// are several, and each drawn only where its part receives the track's channel
// (its spans); and on the track, the channel mode messages the song sends there
// as a last row of marks. Each value holds until the next one, and a value a
// part no longer holds is not drawn from there. Every lane is drawn over the full
// height between its lowest and highest value; one with no range (a value that
// never changes, or that is not a number, such as the system) sits in the
// middle, marked where it changes.

// laneKey of automation switched off in a list, for the song shown: emptied when another project's song is read (load)
const hiddenCurves = new Set();

// The two panels: a track's channel, and the whole song.
const PANELS = {
  track: { box: "automation", keys: "curve-keys", lane: "curve-lane", scroll: "automation-scroll" },
  song: { box: "song-automation", keys: "song-keys", lane: "song-lane", scroll: "song-scroll" },
};

// A held value as the list shows it: a bend signed with two decimals, any other number to two decimals at most, a
// word as it is, a list of numbers as written.
const heldText = (name, value) =>
  typeof value !== "number" ? (typeof value === "string" ? value : JSON.stringify(value))
  : name === "bend" ? `${value > 0 ? "+" : ""}${value.toFixed(2)}` : String(Math.round(value * 100) / 100);

function drawCurves() {
  if (!studio.song) return;
  const track = trackWithId(selected);
  drawLanes(PANELS.track, track?.id, trackLanes(track), track?.mode_messages_played ?? []);
  const { lanes: held = [], settings } = studio.song.synthesizer ?? {};
  drawLanes(PANELS.song, "song", [...held, ...settingLanes(settings)], []);
  const toggle = $("view-curves");
  toggle.hidden = $("automation").hidden && $("song-automation").hidden;
  if (toggle.hidden) toggle.classList.remove("open");
}

// The synthesizer's own settings, of the song or of a track: each the same over the whole song.
const settingLanes = (settings) => Object.entries(settings ?? {}).map(([name, value]) => ({ name: `synthesizer ${name}`, points: [[0, value]] }));

// A track's lanes as the panel lists them: which parts receive the channel it sends to ("none" where no part does), a lane
// for each channel when it sends to several (``receivers_by_channel``), then the values of each of those parts, where the keys of a user drum set it struck were taken from and the synthesizer's own
// settings of each part, with the part in the name when there are several.
function trackLanes(track) {
  if (!track?.receivers.length) return [];
  const named = (parts) => (parts.length ? parts.map((p) => p + 1).join(", ") : "none");
  const byChannel = track.receivers_by_channel;
  const receiving = byChannel
    ? Object.keys(byChannel[0][1]).map((channel) => ({
        name: `parts receiving ${channel}`,
        points: byChannel.map(([tick, parts]) => [tick, named(parts[channel])]).filter(([, now], n, all) => !n || all[n - 1][1] !== now),
      }))
    : [{ name: "receiving parts", points: track.receivers.map(([tick, parts]) => [tick, named(parts)]) }];
  const own = Object.entries(track.synthesizer_settings ?? {}).flatMap(([part, settings]) => settingLanes(settings).map((c) => ({ ...c, part: Number(part) })));
  const held = [...track.lanes, ...(track.user_drum_keys ?? []), ...own];
  const several = new Set(held.map((c) => c.part)).size > 1;
  return [...receiving, ...held.map((c) => (several ? { ...c, label: `part ${c.part + 1} ${c.name}` } : c))];
}

// What switches a lane off in a panel: its owner, its part (when it is a part's) and its name.
const laneKey = (owner, c) => `${owner}:${c.part ?? ""}:${c.name}`;

// The stretches a lane has values in, as [start, end) ticks: a part's lane on a track only where the part receives the
// track's channel (its spans), any other lane over the whole song.
const laneSpans = (c) => c.spans ?? [[0, Infinity]];

// A lane's value at a tick; undefined outside its stretches.
function laneValue(c, tick) {
  if (!laneSpans(c).some(([start, end]) => start <= tick && tick < end)) return undefined;
  return spanAt(c.points, tick)?.[1];
}

// One panel's lanes: ``owner`` keys what is switched off, ``modes`` is a series of [tick, the messages sent there],
// null where none are.
function drawLanes(panel, owner, automation, modes) {
  const named = (messages) => messages.map((m) => m.replaceAll("_", " ")).join(", "); // one label for one tick's messages
  const sent = modes.filter(([, messages]) => messages); // where messages are sent: a mark each
  const box = $(panel.box);
  panel.owner = owner;
  panel.lanes = automation;
  box.hidden = !automation.length && !sent.length;
  if (!visible(panel.box)) {
    panel.hoverY = null;
    $(panel.keys).title = "";
    return;
  }
  // The full list sets the scroll extent and the shared vertical scale of every curve. Only the visible
  // rectangle needs pixels. The two canvases stay at the top of the viewport as their contents scroll.
  const plot = $(panel.scroll);
  const h = Math.max(CURVE_MIN_H, (automation.length + (sent.length ? 1 : 0)) * CURVE_ROW_H + 8);
  plot.style.height = `${h}px`;
  const height = Math.min(h, box.clientHeight);
  const w = plot.clientWidth;
  const top = box.scrollTop;
  const left = rollOffset();
  const scale = rollScale();
  const total = totalTicks();
  const pad = 6;
  const share = (c, v) => (c.max > c.min ? (v - c.min) / (c.max - c.min) : 0.5); // a curve with no room sits in the middle
  const y = (c, v) => pad + (1 - share(c, v)) * (h - 2 * pad);

  // the list: color, name, and the value where the playhead is; the name takes the room the value leaves, and the
  // whole name and value are given on hover (``curveAt``)
  const keys = canvas2d($(panel.keys), HEAD_W, height);
  keys.translate(0, -top);
  if (panel.hoverY != null) showLaneTitle(panel);
  for (let i = Math.max(0, curveRow(top)); i < automation.length && i <= curveRow(top + height); i++) {
    const c = automation[i];
    const off = hiddenCurves.has(laneKey(owner, c));
    const cy = 4 + i * CURVE_ROW_H + CURVE_ROW_H / 2;
    keys.globalAlpha = off ? 0.35 : 1;
    keys.fillStyle = trackColor(i);
    keys.fillRect(8, cy - 4, 8, 8);
    const value = laneValue(c, studio.playhead ?? 0);
    const shown = value == null ? "" : fitText(keys, heldText(c.name, value), 54);
    keys.fillStyle = colors.dim;
    keys.textAlign = "left";
    keys.fillText(fitText(keys, laneLabel(c), HEAD_W - 30 - (shown ? keys.measureText(shown).width + 8 : 0)), 22, cy);
    if (shown) {
      keys.textAlign = "right";
      keys.fillStyle = colors.text;
      keys.fillText(shown, HEAD_W - 8, cy);
    }
  }
  keys.globalAlpha = 1;
  if (sent.length) {
    const cy = 4 + automation.length * CURVE_ROW_H + CURVE_ROW_H / 2;
    keys.fillStyle = colors.text;
    keys.fillRect(11, cy - 5, 2, 10);
    keys.fillStyle = colors.dim;
    keys.textAlign = "left";
    keys.fillText("mode messages", 22, cy);
    const last = spanAt(modes, studio.playhead ?? 0)?.[1];
    if (last != null) {
      keys.textAlign = "right";
      keys.fillStyle = colors.text;
      keys.fillText(named(last), HEAD_W - 8, cy);
    }
  }

  // Draw all curves in the original song coordinates. Clipping to the viewport keeps steps that cross an
  // edge even when both their points are outside it, and preserves the gaps between reception spans.
  const ctx = canvas2d($(panel.lane), w, height);
  ctx.fillStyle = colors.bg;
  ctx.fillRect(0, 0, w, height);
  ctx.translate(-left, -top);
  for (const line of beatLines()) {
    ctx.fillStyle = line.isBar ? colors.grid : colors.sub;
    ctx.fillRect(Math.round(line.tick * scale), 0, 1, h);
  }
  for (const s of studio.song.sections) {
    ctx.fillStyle = sectionColor(s.section);
    ctx.fillRect(Math.round(s.start_tick * scale), 0, 2, h);
  }
  ctx.fillStyle = colors.line; // the middle: where a pitch bend rests
  ctx.fillRect(left, Math.round(h / 2), w, 1);
  automation.forEach((c, i) => {
    if (hiddenCurves.has(laneKey(owner, c)) || !c.points.length) return;
    const color = trackColor(i);
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    for (const [from, to] of laneSpans(c)) {
      let last = null; // the height of the value held up to here; null where the part holds none
      for (const [tick, value] of c.points) {
        if (tick < from || tick >= to) continue;
        if (last !== null) ctx.lineTo(tick * scale, last); // hold
        const next = value == null ? null : y(c, value);
        if (next !== null) (last === null ? ctx.moveTo(tick * scale, next) : ctx.lineTo(tick * scale, next)); // then step
        last = next;
      }
      if (last !== null) ctx.lineTo(Math.min(to, total) * scale, last); // held to the stretch's end
    }
    ctx.stroke();
    if (c.min === undefined) { // not a number: a step cannot show it, so each change is marked
      ctx.fillStyle = color;
      for (const [tick] of c.points.slice(1)) ctx.fillRect(Math.round(tick * scale) - 1, Math.round(y(c, 0)) - 5, 2, 10);
    }
  });
  // mode messages: a mark across the lane and the message's name
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  for (const [tick, messages] of sent) {
    const x = Math.round(tick * scale);
    ctx.fillStyle = colors.dim;
    ctx.fillRect(x, 0, 1, h);
    ctx.fillStyle = colors.text;
    ctx.fillText(named(messages), x + 3, 2 + automation.length * CURVE_ROW_H);
  }
  if (studio.playhead != null) {
    ctx.fillStyle = colors.play;
    ctx.fillRect(Math.round(studio.playhead * scale), 0, 1, h);
  }
}

const rollOffset = () => $("roll-scroll").scrollLeft;
$("roll-scroll").addEventListener("scroll", () => studio.song && drawRoll());

const laneLabel = (c) => c.label ?? c.name;
const curveRow = (y) => Math.floor((y - 4) / CURVE_ROW_H);

// The plot's top is the origin of the full list, even when its canvas shows only the lower rows.
function curveAt(panel, clientY) {
  return panel.lanes[curveRow(clientY - $(panel.scroll).getBoundingClientRect().top)];
}

function showLaneTitle(panel) {
  const curve = panel.hoverY == null ? null : curveAt(panel, panel.hoverY);
  const value = curve && laneValue(curve, studio.playhead ?? 0);
  const title = curve ? `${laneLabel(curve)}${value == null ? "" : `: ${heldText(curve.name, value)}`}` : "";
  if ($(panel.keys).title !== title) $(panel.keys).title = title;
}

for (const panel of Object.values(PANELS)) {
  // The plot container supplies the full height. It must let both sticky canvases follow the outer
  // panel's vertical scroll, so it clips without creating a second scroll container.
  $(panel.scroll).style.overflow = "clip";
  for (const id of [panel.keys, panel.lane]) Object.assign($(id).style, { position: "sticky", top: "0" });
  $(panel.box).addEventListener("scroll", drawCurves);
  // a click on a name switches its lane off or on
  $(panel.keys).addEventListener("click", (e) => {
    const curve = curveAt(panel, e.clientY);
    if (!curve) return;
    const key = laneKey(panel.owner, curve);
    if (!hiddenCurves.delete(key)) hiddenCurves.add(key);
    drawCurves();
  });
  // hovering a name gives it whole, with its value where the playhead is
  $(panel.keys).addEventListener("mousemove", (e) => {
    panel.hoverY = e.clientY;
    showLaneTitle(panel);
  });
  $(panel.keys).addEventListener("mouseleave", () => {
    panel.hoverY = null;
    showLaneTitle(panel);
  });
}

// --- interaction -------------------------------------------------------------

// The track focused: an instrument track (`id`), or a vocal track (`vocal`, by id) shown on the roll of its guide, the
// instrument track the song shown fits its lyrics to (`id`: ``guideOf``, null when it has none, so no other track's
// roll is shown for it). The whole focus is compared, so two vocal tracks on one guide are two focuses.
function select(id, vocal = null) {
  if (id === selected && vocal === focusedVocal) return;
  selected = id;
  focusedVocal = vocal;
  render();
  centerRollVertically();
  document.dispatchEvent(new CustomEvent("track-selected", { detail: id }));
}

// The guide of a vocal track of the song shown, by its id, or null for none.
const guideOf = (id) => vocalRows.get(id)?.guide_id ?? null;

// The track focused as its head names it ("track:<id>"), or null for none; and a track focused by that key (mix.js
// carries it between the views): a vocal track with its head, its own lyrics in the caption (lyrics.js) and Sing's
// target (singing.js).
studio.focusKey = () => (focusedVocal ?? selected) !== null ? `track:${focusedVocal ?? selected}` : null;
studio.focus = (key) => {
  const id = Number(key.slice("track:".length));
  return vocalRows.has(id) ? select(guideOf(id), id) : select(id);
};

// A press on a track's head: in the Mix view it picks the track to mix (mix.js ``studio.pickMix``), otherwise it
// focuses it.
studio.pressHead = (key, event) => (studio.mixView ? studio.pickMix(key, event) : studio.focus(key));

function centerRollVertically() {
  const track = trackWithId(selected);
  if (!track || !track.notes.length || track.drums) return;
  const rows = rollRows(track);
  const mid = track.notes.reduce((a, n) => a + n[2], 0) / track.notes.length;
  const row = rows.findIndex((p) => p <= mid);
  const roll = $("roll-scroll");
  roll.scrollTop = Math.max(row * KEY_H - roll.clientHeight / 2, 0);
}

// --- moving through the song -------------------------------------------------
// Ways to move: dragging the playhead line (in the track lanes, the piano roll
// or the automation lane); dragging along the bar ruler or sideways over the
// track lanes; clicking a track row (jumps to the start of that bar), the piano
// roll or the automation lane (jumps to the nearest beat).

const HEAD_GRAB_PX = 8; // how close to the line a press grabs it
const DRAG_PX = 4; // how far a press on a track lane moves sideways before it drags the playhead rather than clicks

export const inSong = (tick) => Math.max(0, Math.min(totalTicks(), tick)); // held within the song shown
const snapTo = (tick, step) => inSong(Math.round(tick / step) * step);
// The nearest beat line of the bar the tick is in, its end included; halfway between two, the later one.
function snapBeat(tick) {
  return inSong(beatsAt(tick).reduce((near, line) => (Math.abs(line - tick) <= Math.abs(near - tick) ? line : near)));
}
const snapLine = (tick) => snapTo(tick, studio.song.ppq / 4); // sixteenths of the drawing scale: smooth enough to aim

// Follow until the person browses. Remember the scroll position the page actually set (after
// clamping and pixel rounding). A different position, including a keyboard or scrollbar move,
// belongs to the person until the next Play. Neither a seek nor an internal restart is Play.
let followLeft = null;
studio.followOnPlay = () => { followLeft = score.scrollLeft; };
function observeScroll() {
  if (followLeft === null || score.scrollLeft === followLeft) return;
  // If the song shrank or the viewport grew, a browser can clamp the old position to the new end.
  const end = score.scrollWidth - score.clientWidth;
  followLeft = followLeft > end && Math.abs(score.scrollLeft - end) < 1 ? score.scrollLeft : null;
}
score.addEventListener("scroll", observeScroll);

function keepInView(tick) {
  if (gesture) return; // never change the coordinates under a pointer, including while scrubbing
  observeScroll(); // a manual scroll can precede delivery of its scroll event
  for (const [scroll, px] of [[score, scale.px(tick)], [$("roll-scroll"), tick * rollScale()]]) {
    if (scroll.clientWidth <= HEAD_W) continue;
    if (scroll === score && studio.playState?.() && followLeft === null) continue;
    if (px < scroll.scrollLeft || px > scroll.scrollLeft + scroll.clientWidth - HEAD_W - 20) {
      scroll.scrollLeft = Math.max(px - 40, 0);
      if (scroll === score && followLeft !== null) followLeft = score.scrollLeft;
    }
  }
}

// Bring a chosen passage into view without seeking or changing a score selection.
function revealBar(number) {
  if (!number || number > barCount()) return;
  followLeft = null;
  const start = scale.px(barStart(number));
  const end = scale.px(barStart(number + 1));
  if (start < score.scrollLeft || end > score.scrollLeft + score.clientWidth - HEAD_W) score.scrollLeft = start;
}
studio.revealBar = revealBar;

function seekTo(tick) {
  if (studio.onSeek) studio.onSeek(tick);
  keepInView(tick);
}

function clock(tick) {
  const seconds = Math.floor(studio.toSeconds(tick));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

// The transport and the header's key, tempo and time signature, where the playhead is.
function syncTransport() {
  const tick = studio.playhead ?? 0;
  $("position").textContent = formatPosition(tick);
  $("clock").textContent = `${clock(tick)} / ${clock(totalTicks())}`;
  const bpm = Math.round(studio.bpmAt(tick) * 10) / 10;
  $("tempo").textContent = `${Number.isFinite(bpm) ? bpm : studio.song.info.bpm} BPM`;
  $("meter").textContent = timeSigAt(tick);
  $("key").textContent = keyAt(tick) ?? studio.song.info.key;
}

// --- selecting a part to talk about ------------------------------------------
// Shift+click a track lane to select that bar, or Shift+drag over the lanes to
// select tracks and whole bars. The selection is saved for the AI
// (`get_selection`). Memo can use just its bars.

let selection = null; // {tracks: [track ids], from_bar, to_bar} as the server has it
// The box sent, drawn until its answer. A box not sent yet is the selecting gesture's own (``gesture.box``): it is drawn
// while that gesture lasts and goes with it, however it ends.
let pending = null;

const laneAt = (e) => {
  const rect = $("arrange").parentElement.getBoundingClientRect();
  const row = Math.floor((e.clientY - rect.top) / ROW_H);
  const bar = barIndexAt(Math.max(0, views.arrange.tick(e))) + 1;
  return { row: Math.max(0, Math.min(lanes.length - 1, row)), bar: Math.max(1, Math.min(barCount(), bar)) };
};

// Keep the exact IDs for a selection with gaps as well as a contiguous drag.
function selectionBox() {
  const box = gesture?.box ?? pending ?? (selection && { tracks: selection.tracks, fromBar: selection.from_bar, toBar: selection.to_bar });
  return box && box.fromBar <= barCount() ? { ...box, toBar: Math.min(box.toBar, barCount()) } : null;
}

// A box dragged from one lane to another, over the rows as the person saw them at the press (``ids``: the track ids of
// the rows then): its tracks are held by those ids from the press to the save.
function boxFrom(a, b, ids) {
  const fromRow = Math.min(a.row, b.row);
  const toRow = Math.max(a.row, b.row);
  return { fromBar: Math.min(a.bar, b.bar), toBar: Math.max(a.bar, b.bar), tracks: ids.slice(fromRow, toRow + 1) };
}

// A pending or failed selection cannot be used as a confirmed passage.
// Only an answer to the newest change, or to a read sent after it, is shown: an earlier one is out of date.
// A selection is of one project: what is known of it (``session``: the newest change sent, the changes not answered
// yet, whether the newest answer failed) is the project's the server names, and starts again empty when it names
// another (``forgetSelection``); an answer to a request of the one before changes nothing.
let shownSelection = null;
let sent = 0; // selection requests sent, numbering them
const newSession = () => ({ newest: 0, changing: 0, unknown: false });
let session = newSession();

const selectionState = () => (session.changing ? "changing" : session.unknown ? "unknown" : "known");
function offerSelection() {
  const why = studio.readiness();
  const unavailable = why ?? (!barCount() || !lanes.length ? "Select bars once the song has bars and tracks." : null);
  offer($("select-bars"), unavailable);
  offer($("select-apply"), unavailable);
  offer($("selection-clear"), why ?? (!selection ? "No bars selected." : null));
  offer($("selection-copy"), selectionState() !== "known" ? "Waiting for the saved selection." : !selection ? "No bars selected." : null);
}
studio.markedBars = () => selectionState() === "known" ? shownSelection : null;

// The box being saved stays drawn until its answer; a failed change reads what the server holds instead. ``project``: the project of
// the song the person did it on (a drag: the song at its press); the server refuses it when it has another open.
async function saveSelection(box, project = studio.song?.project ?? null) {
  const ours = session;
  const body = box ? { tracks: box.tracks, from_bar: box.fromBar, to_bar: box.toBar } : null; // by id: the rows the person saw
  const number = (ours.newest = ++sent);
  ours.changing += 1;
  offerSelection();
  try {
    const answer = (await api("/api/selection", { selection: body, project })).selection;
    if (ours !== session) return;
    ours.changing -= 1;
    if (number === ours.newest) {
      ours.unknown = false;
      showError(null, "selection");
      showError(null, "selection-read"); // what the server holds now is this answer
      showSelection(answer);
    } else offerSelection();
  } catch (err) {
    if (ours !== session) return;
    ours.changing -= 1;
    if (number === ours.newest) {
      ours.unknown = true;
      showError(err, "selection");
      loadSelection();
    }
    offerSelection();
  } finally {
    if (box && pending === box) {
      pending = null;
      drawArrange();
    }
  }
}

// Show the selection as described by the server, independent of memo drafts.
function showSelection(described) {
  shownSelection = described ?? null;
  $("selection-copy").textContent = "Copy";
  selection = described ? { tracks: described.track_ids, from_bar: described.from_bar, to_bar: described.to_bar } : null;
  const label = $("selection-text");
  if (described) {
    const where = described.sections.map((s) => `${s.section}${s.bars_in_section && !s.whole_section ? " " + s.bars_in_section : ""}`).join(", ");
    label.textContent = label.title = `Bars ${described.bars} · ${described.tracks.join(", ")} (${where})`;
  } else {
    label.textContent = label.title = "Shift+click or drag on a lane to mark bars";
  }
  offerSelection();
  studio.redraw();
}

async function loadSelection() {
  const ours = session;
  const number = ++sent;
  try {
    const answer = (await api(`/api/selection?${projectQuery(studio.song?.project)}`)).selection;
    if (ours !== session || number < ours.newest) return; // a change sent since has its own answer
    ours.unknown = false;
    showError(null, "selection-read");
    showSelection(answer);
  } catch (err) {
    // the poll reports a lost server; until a later answer, what the server holds is not known
    if (ours !== session || number < ours.newest) return;
    ours.unknown = true;
    // the server's refusal (a saved selection it cannot read), said apart from a failed change, which stays said
    if (err?.code) showError(err, "selection-read");
    offerSelection();
  }
}

// The server named another project: the selection shown, the box being saved and the answers still to come are the old
// one's, so they go (a box being drawn goes with its gesture, ``retireSelecting``); the new project's selection is read with its song (``load``). Until that song is
// shown, nothing selects or clears: there is no selection to clear, and a gesture on the old song changes no selection
// (``ofShown``).
function forgetSelection() {
  session = newSession();
  pending = null;
  showError(null, "selection");
  showError(null, "selection-read");
  $("select-dialog").close();
  $("copy-dialog").close();
  showSelection(null);
}

$("selection-clear").addEventListener("click", () => saveSelection(null));
$("select-bars").addEventListener("click", () => {
  const marked = studio.markedBars();
  const at = barIndexAt(studio.playhead ?? 0) + 1;
  const chosen = marked?.track_ids ?? [focusedVocal ?? selected];
  for (const end of ["from", "to"]) {
    const input = $("select-" + end);
    input.value = marked?.[end + "_bar"] ?? at;
    input.max = barCount();
  }
  $("select-error").textContent = "";
  $("select-tracks").replaceChildren(...lanes.map(({ id, name }) => {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = id;
    input.checked = chosen.includes(id);
    label.append(input, name);
    return label;
  }));
  $("select-dialog").showModal();
});
$("select-cancel").onclick = () => $("select-dialog").close();
$("select-form").onsubmit = (event) => {
  event.preventDefault();
  if (studio.readiness()) return;
  const tracks = Array.from($("select-tracks").querySelectorAll(":checked"), (el) => Number(el.value));
  const fromBar = $("select-from").valueAsNumber, toBar = $("select-to").valueAsNumber;
  if (!tracks.length || fromBar > toBar || toBar > barCount()) {
    $("select-error").textContent = "Choose tracks and a valid range.";
    return;
  }
  $("select-dialog").close();
  pending = { tracks, fromBar, toBar };
  saveSelection(pending);
  revealBar(fromBar);
  drawArrange();
};

let copied;
$("selection-copy").addEventListener("click", async (event) => {
  const marked = studio.markedBars();
  if (!marked) return;
  const button = event.currentTarget;
  const text = `${studio.song.file} · ${marked.labels.join(", ")}`;
  const ours = session;
  try {
    await navigator.clipboard.writeText(text);
    if (ours !== session || marked !== shownSelection) return;
    button.textContent = "Copied";
    clearTimeout(copied);
    copied = setTimeout(() => (button.textContent = "Copy"), 1200);
  } catch {
    if (ours !== session) return;
    $("copy-text").value = text;
    $("copy-dialog").showModal();
    $("copy-text").select();
  }
});

// A press anywhere else clears the selection. These keep it: the selection
// itself, the selection bar, the draft tag written for it, controls (play,
// on/off buttons, and a control's label, whose click is its own as
// well as its control's), moving the playhead (its line, the ruler or a
// drag over the lanes), so the selected part can be played back, and a dialog
// (anything in it, or around it while it is modal: it is over the song, not on
// it). Clearing is a request, made only while the song can be worked on
// (``studio.readiness``; the Clear button says why when it cannot). Where a press landed is judged on the path it was
// dispatched along (``composedPath``), not on where its target is once the handlers before this one ran: a head
// redrawn by the focus its own press changed is still the head pressed.
function clearUnlessInside(spot) {
  if (!selection || studio.readiness()) return;
  const box = selectionBox();
  const inside = spot && box && box.tracks.includes(lanes[spot.row]?.id) && spot.bar >= box.fromBar && spot.bar <= box.toBar;
  if (!inside) saveSelection(null);
}

document.addEventListener("click", (e) => {
  if (!selection || studio.readiness()) return;
  // a track's head focuses its track (the Track view) or picks it to mix (the Mix view), and the mix controls move the
  // mix: none of them is a press on the bars
  const keeps = "button, input, select, textarea, label, a, dialog, [popover], #selection, #memos, #score, #roll, .automation, #mix, #panels";
  if (e.composedPath().some((node) => node instanceof Element && node.matches(keeps))) return;
  saveSelection(null);
});

// --- pointer gestures on the timelines ---------------------------------------
// Each canvas maps a pointer to a tick its own way. A press starts one gesture,
// decided by where it lands (and Shift); moves carry it on and the release ends it.
//   select: with Shift on a track lane, wherever on it (the playhead too): click to select that bar,
//           drag to select tracks and whole bars
//   head:   on the playhead line: drag it
//   ruler:  on the bar ruler: jump there, then drag
//   lane:   on a track lane: drag sideways to move the playhead, or click to choose the track and jump to its bar
//   beat:   on the piano roll or the automation lane: jump to the nearest beat

function timelineView(id, arrangement = false) {
  const canvas = $(id);
  const rect = () => canvas.getBoundingClientRect();
  const tick = (e) => {
    const px = e.clientX - rect().left;
    return arrangement ? scale.tick(px + score.scrollLeft) : (px + rollOffset()) / rollScale();
  };
  const px = (t) => arrangement ? scale.px(t) - score.scrollLeft : t * rollScale() - rollOffset();
  return { canvas, rect, tick, px };
}
const views = {
  arrange: timelineView("arrange", true), ruler: timelineView("ruler", true),
  roll: timelineView("roll"), curves: timelineView("curve-lane"), song: timelineView("song-lane"),
};
const nearHead = (view, e) => studio.playhead != null && Math.abs(e.clientX - view.rect().left - view.px(studio.playhead)) <= HEAD_GRAB_PX;

// A gesture is of the song shown at its press, and of its project (``project``): the track ids it holds are
// that project's. Where a press lands decides its gesture whatever the project; it selects or clears a selection
// only while that project is the one served (``ofShown``). So on a song another project has replaced, or
// when that replacement comes during the gesture, a Shift press is still that gesture and
// does nothing (it does not move the playhead instead), and a navigating press moves the playhead and clears nothing.
// A gesture lasts only as long as the picture it was pressed on: its coordinates, bars and track ids are that song's.
// When a song of another project is drawn in its place, or a song with no bars to point at, the gesture going on ends
// there (``load`` → ``endGesture``): what it would still do, moving the playhead, choosing a track or a beat, is not
// done to the new song. Only the gesture ends: the canvas keeps the pointer it captured at the press until the button
// is let go or the pointer is cancelled, when the browser lets it go, so that release and its click stay the canvas's
// (a timeline, which clears no selection) and do nothing more. Within one project a song read again keeps the
// gesture, which goes on over it.
const ofShown = (gesture) => studio.isCurrent(gesture.project);
// Selecting is a request too: only while the song can be worked on (``studio.readiness``; also not while the server does
// not answer). Picking a tag and moving the playhead only look at the song shown, and stay.
const selects = (gesture) => ofShown(gesture) && !studio.readiness();
// Whether the song shown can take a gesture: it has bars to point at.
const takesGestures = () => !!studio.song?.sections.length && barCount() > 0;

// The gesture ends, with the box it was drawing (``gesture.box``, never sent); the caller draws the picture again.
function endGesture() {
  if (!gesture) return;
  const { view } = gesture;
  gesture = null;
  view.canvas.style.cursor = cursorOf(null);
}

// A selecting gesture that can no longer select (the status could not be checked, or named another project) ends at once,
// and its box with it: what is drawn is again the selection the server holds, which the AI reads. Nothing it drew is
// sent later, also when the server answers again before the release; the press stays the canvas's until the browser
// lets it go (``endGesture``), so its release and click do nothing more. A new press selects once it can.
function retireSelecting() {
  if (gesture?.kind !== "select" || selects(gesture)) return;
  const drew = !!gesture.box;
  endGesture();
  if (drew) drawArrange();
}
// The page is held now (progress.js): a gesture pressed before ends as above, whatever it is, and its release
// does nothing (its box is never sent).
document.addEventListener("page-held", () => {
  const drew = !!gesture?.box;
  endGesture();
  if (drew) drawArrange();
});

function gestureAt(view, e) {
  const project = studio.song.project;
  // the track ids of the rows as shown at the press, which a lane gesture holds to its end
  const ids = () => lanes.map((lane) => lane.id);
  if (view === views.arrange && e.shiftKey && lanes.length) return { kind: "select", from: laneAt(e), ids: ids(), project };
  if (nearHead(view, e)) return { kind: "head", project };
  if (view === views.ruler) return { kind: "ruler", project };
  if (view === views.arrange) return lanes.length ? { kind: "lane", from: laneAt(e), ids: ids(), x: e.clientX, project } : null;
  return { kind: "beat", project };
}

// The pointer over a timeline, by the gesture a press there would start (or the one going on): a selection that cannot
// be made now shows as not allowed. A press selects only if it could when it was made: its box (``gesture.box``) is
// begun there and only that box is moved and sent; a Shift press made while it could not has none, and moving it later
// begins none, also when the server answers again before the release (it stays a press that moves no playhead).
const cursorOf = (gesture) =>
  gesture?.kind === "select" ? ((gesture.view ? gesture.box : selects(gesture)) ? "crosshair" : "not-allowed")
  : ({ head: "ew-resize", ruler: "ew-resize" })[gesture?.kind] ?? "pointer";

let gesture = null; // {kind, view, ...} from press to release, or until its picture is replaced (``endGesture``)
let hovering = null; // where the pointer is over the track lanes, so pressing or letting go of Shift shows what a press would do

// A held Shift drag can extend past either edge. A cancelled or completed gesture owns no further frames.
function extendSelection(g, event) {
  g.pointer = event;
  g.box = boxFrom(g.from, laneAt(event), g.ids);
  drawArrange();
  if (g.frame) return;
  const r = score.getBoundingClientRect();
  const dx = event.clientX < r.left + HEAD_W + 10 ? -14 : event.clientX > r.left + score.clientWidth - 10 ? 14 : 0;
  const dy = event.clientY < r.top + RULER_H + 10 ? -8 : event.clientY > r.top + score.clientHeight - 10 ? 8 : 0;
  if (dx || dy) g.frame = requestAnimationFrame(() => {
    g.frame = null;
    if (gesture !== g) return;
    const { scrollLeft, scrollTop } = score;
    score.scrollBy(dx, dy);
    if (score.scrollLeft !== scrollLeft || score.scrollTop !== scrollTop) extendSelection(g, g.pointer);
  });
}

for (const view of Object.values(views)) {
  const canvas = view.canvas;
  canvas.addEventListener("pointerdown", (e) => {
    if (!takesGestures() || e.button !== 0) return;
    const started = gestureAt(view, e);
    if (!started) return;
    gesture = { ...started, view };
    canvas.setPointerCapture(e.pointerId);
    e.preventDefault();
    // a selection is admitted at its press, or never (``cursorOf``): a click selects the bar it lands on
    if (gesture.kind === "select" && selects(gesture)) gesture.box = boxFrom(gesture.from, gesture.from, gesture.ids);
    canvas.style.cursor = cursorOf(gesture);
    if (gesture.kind === "ruler") seekTo(snapLine(view.tick(e)));
    if (gesture.box) drawArrange();
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!studio.song?.sections.length) return;
    if (gesture?.view !== view) {
      if (view === views.arrange) hovering = { clientX: e.clientX, clientY: e.clientY, shiftKey: e.shiftKey };
      canvas.style.cursor = cursorOf(gestureAt(view, e));
      return;
    }
    if (gesture.kind === "head" || gesture.kind === "ruler") seekTo(snapLine(view.tick(e)));
    if (gesture.kind === "lane" && (gesture.dragged ||= Math.abs(e.clientX - gesture.x) >= DRAG_PX)) seekTo(snapLine(view.tick(e)));
    if (gesture.kind === "select" && gesture.box) extendSelection(gesture, e);
  });
  canvas.addEventListener("pointerleave", () => {
    if (view === views.arrange) hovering = null;
  });
  canvas.addEventListener("pointerup", (e) => {
    if (gesture?.view !== view) return;
    const done = gesture;
    gesture = null;
    const ours = ofShown(done);
    if ((done.kind === "head" || done.kind === "ruler" || done.dragged) && studio.playhead != null)
      keepInView(studio.playhead);
    if (done.kind === "beat") {
      if (ours) clearUnlessInside(null);
      seekTo(snapBeat(view.tick(e)));
    }
    if (done.kind === "select" && done.box) {
      if (selects(done)) saveSelection((pending = done.box), done.project); // drawn until the server answers
      else drawArrange(); // not sent: the box goes with its gesture
    }
    if (done.kind === "lane" && !done.dragged) { // a drag has moved the playhead already, and keeps the selection
      if (ours) clearUnlessInside(done.from);
      studio.focus(`track:${done.ids[done.from.row]}`); // instrument or vocal
      seekTo(barStart(done.from.bar));
    }
    // what a press here would do now, with Shift as it is at the release
    if (view === views.arrange) hovering = { clientX: e.clientX, clientY: e.clientY, shiftKey: e.shiftKey };
    canvas.style.cursor = cursorOf(gestureAt(view, e));
  });
  canvas.addEventListener("pointercancel", () => {
    if (gesture?.view !== view) return;
    const drew = !!gesture.box;
    gesture = null;
    canvas.style.cursor = cursorOf(null);
    if (drew) drawArrange(); // the box it was drawing, never sent
  });
}

// The cursor over the track lanes, for a pointer that has not moved: what the gesture going on does now, else what a
// press there would do. Pressing or letting go of Shift changes it, and so does the project served or the song shown
// (``announce``), which decide whether a selection can be made.
function pointHere() {
  if (gesture) gesture.view.canvas.style.cursor = cursorOf(gesture);
  else if (hovering && studio.song?.sections.length) views.arrange.canvas.style.cursor = cursorOf(gestureAt(views.arrange, hovering));
}
function shiftCursor(e) {
  if (e.key !== "Shift" || !hovering) return;
  hovering.shiftKey = e.shiftKey;
  pointHere();
}
document.addEventListener("keydown", shiftCursor);
document.addEventListener("keyup", shiftCursor);

export function redrawPlayhead({ follow = false } = {}) {
  if (!studio.song) return;
  drawArrange();
  if (visible("roll-scroll")) drawRoll();
  updateSounding();
  studio.onSendsHere?.(); // the Mix view's effect sends (mix.js)
  syncTransport();
  if (studio.onPlayhead) studio.onPlayhead(studio.playhead ?? 0);
  if (follow && studio.playhead != null) keepInView(studio.playhead);
}

// Native controls handle their own keyboard actions. Escape also belongs to the active draft or dialog.
const forSong = (e) => !e.defaultPrevented && !e.isComposing && !document.querySelector("dialog[open], :popover-open")
  && !e.target.closest?.("textarea, select, input, button, a, [role=slider], .memo-editor, .tag-draft");
document.addEventListener("keydown", (e) => {
  if (!forSong(e)) return;
  if (e.code === "Space") {
    e.preventDefault();
    if (!e.repeat) studio.togglePlay?.();
  } else if (e.key === "Escape" && selection && !studio.readiness()) saveSelection(null);
});

// The lower area changes presentation only. Keep the editor, scrollers and drafts mounted across widths.
const lower = $("lower");
const visible = (id) => $(id).getClientRects().length > 0;
const trackPanels = [$("view-lyrics"), $("view-curves")];
// The open class keeps the person's choice within Track. Both the action and the accessible
// state follow what is visible now, including when Memos or Mix covers the Track editor.
const panelShown = (button) => button.getAttribute("aria-controls").split(" ").some(visible);
export function syncPanels() {
  const open = visible("memos");
  $("memos-hide").setAttribute("aria-expanded", String(open));
  $("memos-hide").title = open ? "Hide memos" : "Show memos";
  $("editor-tab").setAttribute("aria-pressed", String(visible("editor")));
  for (const button of trackPanels) button.setAttribute("aria-expanded", String(panelShown(button)));
}
function setMemos(open) {
  if (visible("editor-tab")) lower.classList.toggle("notes", open);
  else lower.classList.toggle("folded", !open);
  syncPanels();
}
studio.showMemos = () => setMemos(true);
studio.showEditor = () => {
  if (visible("editor-tab")) setMemos(false);
  else syncPanels();
};
$("editor-tab").onclick = studio.showEditor;
$("memos-hide").onclick = () => setMemos(!visible("memos"));
syncPanels();
for (const button of trackPanels) {
  button.onclick = () => {
    button.classList.toggle("open", !panelShown(button));
    studio.showEditor();
    drawRoll();
  };
}
theme.addEventListener("change", () => {
  palette();
  studio.render();
});
window.addEventListener("resize", () => {
  syncPanels();
  drawWork();
});
new ResizeObserver(() => {
  if (!studio.song) return;
  layoutScore();
  drawArrange();
}).observe(score);
new ResizeObserver(() => studio.song && drawRoll()).observe($("roll-scroll"));

await poll(); // the first song, before the other parts of the studio start
if (tab || location.search || !$("works-dialog").open) setInterval(poll, 1000);
