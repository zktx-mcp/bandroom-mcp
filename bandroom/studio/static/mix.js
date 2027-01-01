// The Mix view: the person picks tracks, instrument and vocal, by their heads and moves their mix, heard at once while
// it moves (playback.js ``studio.previewMix``; an instrument track's level only where its mix can be set so,
// ``studio.mixesLive``, which the panel says otherwise) and saved when it is let go as one change of the song (/api/mix).
// The levels shown are the song's (each track's effective mix as the song read gives it: song.tracks ``mix``,
// song.vocals ``mix``), except while a gesture moves them. The Track view is the heads as they focus a track (app.js
// ``studio.pressHead``), and the piano roll.
//
// Picking: a head picks its track, or lets it go; Shift picks the tracks from the one pressed last to this one, and
// Cmd/Ctrl+Shift adds them to the tracks picked. Select all and Clear. The tracks picked are kept in head order, by key
// ("track:<id>"), while the song shown is of the project they were picked in and has them.
//
// The volumes of several parts move together, by one calculation made here for every move: each part's level is its
// base times one factor, the factor that brings the part moved to the level it is moved to, held so that the highest
// base comes to 127 at most; a level at 0 stays 0, and any other is at least 1, rounded. The bases are the levels the
// parts had when they were picked, kept through this page's own saves and through picking the same parts again in the
// same work, so their ratios hold over many moves; they are taken again, as a new group, when other parts or another
// work's are picked, or when a song read gives a level other than the one this page wrote (a save answered) or read
// last: another change, the AI's. Only a song read judges levels, and a save answered is of the group its gesture
// moved: once another group is taken, the read after it takes that group's levels as saved. A part moved alone moves
// its volume, its pan, and its reverb, chorus and delay sends. Under the sends stands which of the song's effects each
// one reaches where the playhead is (song.sends_reach): the song's, the same for every track.
//
// A gesture is of the project, the parts picked, the level and the control (pointer or keys) it starts on, whatever
// song reads and redraws come while it lasts: no other starts until it ends, and it ends on the window, wherever the
// control drawn for it is then (a press let go, or a key; the window losing focus, or a pointer moved with no button
// down, lets go too). Letting go saves only the levels that differ from the song's, or that the song does not send (the
// song is the person's to mix, whoever plays a part), then the preview ends: the song read after the save, or after a save refused or not confirmed,
// is heard from then on. Escape ends a gesture with nothing saved. None starts while an instance is prepared to play
// (playback.js ``studio.playState``), and one under way when that starts ends with nothing saved, before the
// preparation is asked for.
//
// Switching views carries the part: the Mix view picks the part focused when none is picked, and the Track view focuses
// the one part picked; a part focused in the Track view is the one picked (app.js ``studio.focusKey``).

import { change, spanAt, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const MAX = 127;
const SENDS = ["reverb", "chorus", "delay"];
const LABELS = { volume: "Volume", pan: "Pan", reverb: "Reverb", chorus: "Chorus", delay: "Delay" };

let picked = { project: null, keys: [] };
let anchor = null; // the part pressed last, where a Shift range starts
// The parts picked as one group, by key: `base`, each one's volume when the group was taken, and `expected`, the volume
// this page last wrote (a save of a gesture on this group answered) or read of it. Taken again whole (``rebase``).
let group = { base: new Map(), expected: new Map() };
let sends = false; // the one track picked shows its sends
let info = ""; // why a move moved nothing
// { project, keys, ref: the part moved, level, input: "pointer" or "keys", group: the group it started on,
// values: the levels it moves to by key, factor, stop, saving }
let gesture = null;
const PREPARING = "The song is being prepared to play. Move levels once it plays, or press Stop.";
const HEARD_SAVED = "A track's level is heard once you let it go: this song sends system exclusive messages given as bytes, whose effect on the tracks only the synthesizer decides as it plays.";
// Why a level cannot be moved now, or null: the song cannot be worked on, or an instance is prepared to play.
const unmovable = () => studio.readiness() ?? studio.lockReason() ?? (studio.playState?.() === "preparing" ? PREPARING : null);
const cells = new Map(); // each head's level cell, by key, as the heads were drawn last

// Every track the song shown has, in head order (track order): its key, its id, whether it is a vocal track, its name
// and effective mix, with the levels among them the song does not send (`unsent`: of a track that leaves its instrument out
// at its start, the instrument's levels it does not set itself; its channel keeps what it has until one is moved).
function parts() {
  if (!studio.song) return [];
  return studio.lanes().map(({ id, name, vocal, row }) => ({ key: `track:${id}`, track: id, vocal, name, mix: row.mix, unsent: row.unsent_mix ?? [] }));
}
const partOf = (key) => parts().find((p) => p.key === key);
const pickedKeys = () => (studio.isShown(picked.project) ? picked.keys : []);
const clamp = (v) => Math.min(MAX, Math.max(0, v));
const shown = (v) => (v > 0 ? Math.max(1, Math.round(v)) : 0);
const panText = (v) => (v === 64 ? "C" : `${v < 64 ? "L" : "R"}${Math.abs(v - 64)}`);
const names = (keys) => (keys.length > 3 ? `${keys.length} parts` : keys.map((k) => partOf(k)?.name ?? k).join(" + "));

// The level a part shows: the one a gesture moves it to, else the song's.
function levelOf(key, level) {
  if (gesture?.level === level && gesture.values.has(key) && studio.isShown(gesture.project)) return gesture.values.get(key);
  return partOf(key)?.mix[level] ?? 0;
}

// The parts picked, in head order, with their bases and what this page read of them. Picking the parts already picked
// (Select all again, the same range) in the work they were picked in keeps their bases and what this page wrote or
// read of them; other parts, or another work's, take them again. A pick judges no level: each song read has judged
// the levels it gave as it came (below), and the song shown can still be the one read before a save this page made.
function choose(keys) {
  const order = parts().map((p) => p.key);
  const next = order.filter((k) => keys.includes(k));
  const same = studio.isShown(picked.project) && next.length === picked.keys.length && next.every((k, i) => k === picked.keys[i]);
  picked = { project: studio.song.project, keys: next };
  if (!same) rebase();
  sends = false;
  info = "";
  draw();
}

// The parts picked taken as a new group, at the levels of the song shown.
function rebase() {
  const levels = new Map(pickedKeys().map((key) => [key, partOf(key).mix.volume]));
  group = { base: levels, expected: new Map(levels) };
}

studio.pickMix = (key, e) => {
  const order = parts().map((p) => p.key);
  let keys = pickedKeys();
  if (e?.shiftKey && order.includes(anchor)) {
    const [from, to] = [order.indexOf(anchor), order.indexOf(key)].sort((a, b) => a - b);
    const range = order.slice(from, to + 1);
    keys = e.metaKey || e.ctrlKey ? [...keys, ...range] : range;
  } else {
    keys = keys.includes(key) ? keys.filter((k) => k !== key) : [...keys, key];
    anchor = key;
  }
  choose(keys);
};

// --- gestures ----------------------------------------------------------------------------------------------------------

// A gesture on a part's level from a control (`input`: "pointer" or "keys"): the parts picked (the part alone when it
// is not picked, which then is), of their group now. A key held moves the gesture it started on that part's level; no
// other gesture starts while one lasts or is being saved, or while a level cannot be moved (``unmovable``).
function begin(key, level, input) {
  if (gesture) return !gesture.saving && input === "keys" && gesture.input === input && gesture.ref === key && gesture.level === level ? gesture : null;
  const why = unmovable();
  if (why) {
    info = why;
    draw();
    return null;
  }
  if (!pickedKeys().includes(key)) choose([key]);
  const keys = pickedKeys();
  gesture = { project: studio.song.project, keys: level === "volume" && keys.length > 1 ? [...keys] : [key], ref: key, level, input,
              group, values: new Map(), factor: null, stop: null, saving: false };
  info = "";
  return gesture;
}

// The window's events a gesture ends by, wherever its control is drawn then (a redraw replaces it), with Escape, which
// ends it with nothing saved; removed when it ends (``stop``). Listened to as they go down to their targets, so a
// control's own blur (a redraw takes the focused one away) passes here too, and is not the window's.
function own(g, handlers) {
  const all = {
    ...handlers,
    blur: (e) => e.target === window && end(), // the window lost focus: no release or key up comes to it
    keydown: (k) => {
      if (k.key !== "Escape") return;
      k.preventDefault();
      k.stopPropagation();
      cancel();
    },
  };
  for (const [type, handler] of Object.entries(all)) window.addEventListener(type, handler, true);
  g.stop = () => {
    for (const [type, handler] of Object.entries(all)) window.removeEventListener(type, handler, true);
  };
}

// The part moved to `value`: the parts the gesture moves, at their levels, heard at once.
function move(value) {
  const g = gesture;
  if (!g || g.saving) return;
  if (g.keys.length === 1) g.values = new Map([[g.ref, Math.round(clamp(value))]]);
  else {
    const { base } = g.group;
    const from = base.get(g.ref);
    if (!from) {
      info = "A volume of 0 stays 0 when parts move together: move a part whose volume is not 0.";
      return draw();
    }
    const peak = Math.max(...g.keys.map((k) => base.get(k)));
    g.factor = Math.min(clamp(value) / from, MAX / peak);
    g.values = new Map(g.keys.map((k) => [k, shown(base.get(k) * g.factor)]));
  }
  studio.previewMix(mixOf(g, g.values));
  draw();
}

// Levels by key as the song (/api/mix: every track's by its id, each level by name) or the processor
// (``studio.previewMix``: an instrument track's by its id and controller, song.mix_levels; a vocal track's by its id and
// name) takes them.
function mixOf(g, values, { saved = false } = {}) {
  const tracks = {};
  const vocals = {};
  for (const [key, value] of values) {
    const part = partOf(key);
    if (!part) continue;
    const id = String(part.track);
    if (saved) tracks[id] = { [g.level]: value };
    else if (part.vocal) vocals[id] = { [g.level]: value };
    else tracks[id] = { [studio.song.mix_levels[g.level]]: value };
  }
  return saved ? { tracks } : { tracks, vocals };
}

// The gesture let go: the levels that differ from the song's, or that it does not send, saved, shown as they are saved until the song read after,
// then the preview ends (``studio.endMix``). The volumes saved are what this page wrote of the group the gesture moved
// once the save is answered, before the song is read after it (``change`` calls ``wrote`` then), while that group is
// the one picked; another group taken meanwhile (other parts picked, another work, another change read) is not
// changed, and the read after takes it again at the levels saved. A read before the answer, or after a save refused or
// not confirmed, is judged against what this page wrote or read before.
async function end() {
  const g = gesture;
  if (!g || g.saving) return;
  g.stop?.();
  const values = new Map([...g.values].filter(([key, value]) => partOf(key) && (partOf(key).mix[g.level] !== value || partOf(key).unsent.includes(g.level))));
  if (!values.size || !studio.isShown(g.project)) {
    gesture = null;
    studio.endMix();
    return draw();
  }
  g.saving = true;
  const wrote = () => {
    if (g.level === "volume" && g.group === group) for (const [key, value] of values) group.expected.set(key, value);
  };
  const { tracks } = mixOf(g, values, { saved: true });
  const failed = await change("/api/mix", { project: g.project, tracks }, "mix", wrote, "Mix");
  if (failed) {
    // refused, or not confirmed: the song as it is now
    try {
      await studio.reload();
    } catch {
      // the next status check reads it
    }
  }
  if (gesture === g) gesture = null;
  studio.endMix();
  draw();
}

function cancel() {
  if (!gesture || gesture.saving) return;
  gesture.stop?.();
  gesture = null;
  studio.endMix();
  draw();
}

// A pointer gesture on a level, followed on the window so a redraw while it lasts does not end it; let go when the
// press is, or when the pointer moves with it no longer down (it was let go outside the window). `valueAt(event)`: the
// level the pointer gives; `moves`: whether the press itself moves it (a slider's track) or only a drag does.
function drag(e, key, level, valueAt, moves) {
  if (e.button !== 0) return;
  e.preventDefault();
  e.stopPropagation();
  const g = begin(key, level, "pointer");
  if (!g) return;
  own(g, {
    pointermove: (m) => (m.buttons & 1 ? move(valueAt(m)) : end()),
    pointerup: () => end(),
    pointercancel: () => end(),
  });
  if (moves) move(valueAt(e));
}

// Keys on a focused level: arrows by 1, Page Up/Down by 10, Home and End; let go when the key is.
const STEPS = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageDown: -10, PageUp: 10 };
const stepKey = (e) => e.key in STEPS || e.key === "Home" || e.key === "End";
function keyed(el, key, level) {
  el.addEventListener("keydown", (e) => {
    if (!stepKey(e)) return;
    e.preventDefault();
    e.stopPropagation();
    const g = begin(key, level, "keys");
    if (!g) return;
    if (!g.stop) own(g, { keyup: (k) => stepKey(k) && end() });
    move(e.key === "Home" ? 0 : e.key === "End" ? MAX : levelOf(g.ref, level) + STEPS[e.key]);
  });
}

// --- drawing -------------------------------------------------------------------------------------------------------------

// A part's head in the Mix view (app.js and vocals.js call this as they draw it): its volume, dragged sideways.
studio.mixHead = (head, key) => {
  const part = partOf(key);
  if (!part) return;
  const cell = document.createElement("div");
  cell.className = "mix-level";
  cell.setAttribute("role", "slider");
  cell.tabIndex = 0;
  cell.setAttribute("aria-valuemin", "0");
  cell.setAttribute("aria-valuemax", String(MAX));
  cell.setAttribute("aria-label", `Volume · ${part.name}`);
  cell.title = `Volume of ${part.name}: drag sideways. The parts picked move together.`;
  cell.onclick = (e) => e.stopPropagation(); // a level, not a pick
  cell.onpointerdown = (e) => {
    const width = Math.max(cell.clientWidth, 1);
    const from = levelOf(key, "volume");
    drag(e, key, "volume", (m) => from + ((m.clientX - e.clientX) * MAX) / width, false);
  };
  keyed(cell, key, "volume");
  head.append(cell);
  cells.set(key, { head, cell });
  drawCell(key);
};

function drawCell(key) {
  const { head, cell } = cells.get(key);
  const value = levelOf(key, "volume");
  const selected = pickedKeys().includes(key);
  head.classList.toggle("picked", selected);
  if (studio.mixView) head.querySelector(".name").setAttribute("aria-pressed", String(selected));
  cell.textContent = String(value);
  cell.style.setProperty("--level", String(value / MAX));
  cell.setAttribute("aria-valuenow", String(value));
  cell.setAttribute("aria-disabled", String(!!unmovable()));
}

// A slider of the panel: the level of the part `key` names (for a linked volume, the part with the highest base, `ref`),
// with the other parts' levels as dots.
function slider(label, key, level, value, text, others = []) {
  const row = document.createElement("div");
  row.className = "mix-row";
  const name = document.createElement("span");
  name.className = "label";
  name.textContent = label;
  const track = document.createElement("div");
  track.className = "mix-slider";
  track.dataset.level = `${key} ${level}`;
  track.setAttribute("role", "slider");
  track.tabIndex = 0;
  track.setAttribute("aria-label", `${label} · ${names(pickedKeys())}`);
  track.setAttribute("aria-valuemin", "0");
  track.setAttribute("aria-valuemax", String(MAX));
  track.setAttribute("aria-valuenow", String(value));
  track.setAttribute("aria-valuetext", text);
  track.setAttribute("aria-disabled", String(!!unmovable()));
  track.title = unmovable() ?? "";
  const center = level === "pan" ? 64 : 0;
  const fill = document.createElement("span");
  fill.className = "fill";
  fill.style.left = `${(Math.min(center, value) / MAX) * 100}%`;
  fill.style.width = `${(Math.abs(value - center) / MAX) * 100}%`;
  track.append(fill);
  for (const other of others) {
    const dot = document.createElement("span");
    dot.className = "dot other";
    dot.style.left = `${(other / MAX) * 100}%`;
    track.append(dot);
  }
  const dot = document.createElement("span");
  dot.className = "dot";
  dot.style.left = `${(value / MAX) * 100}%`;
  track.append(dot);
  track.onpointerdown = (e) => {
    const box = track.getBoundingClientRect();
    drag(e, key, level, (m) => (Math.min(Math.max(m.clientX - box.left, 0), box.width) / Math.max(box.width, 1)) * MAX, true);
  };
  keyed(track, key, level);
  const shownValue = document.createElement("span");
  shownValue.className = "value";
  shownValue.textContent = text;
  row.append(name, track, shownValue);
  return row;
}

function button(label, title, action) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = label;
  b.title = title;
  b.onclick = action;
  return b;
}

// Which of the song's effects each send reaches where the playhead is, as the server read it of the synthesizer
// (song.sends_reach, [tick, effect] where it changes): "nothing" while it reaches none, null when it cannot be read.
function sendsHere() {
  const reach = studio.song.sends_reach;
  if (!reach) return "Which effects the sends reach cannot be read now.";
  const effect = (send) => spanAt(reach[send], studio.playhead ?? 0)[1].replace(/^xg_/, "XG ");
  return `In the song here: ${SENDS.map((send) => `${LABELS[send]} → ${effect(send)}`).join(" · ")}`;
}

// The playhead moved, or the song is drawn again: only that line follows it.
studio.onSendsHere = () => {
  const line = document.querySelector("#mix .mix-reach");
  const text = line && sendsHere();
  if (line && line.textContent !== text) line.textContent = text;
};

function drawPanel() {
  const panel = $("mix");
  const focused = document.activeElement?.closest?.("#mix [data-level]")?.dataset.level;
  const keys = pickedKeys();
  const title = document.createElement("div");
  title.className = "mix-title";
  const rows = [];
  if (!keys.length) {
    title.textContent = "Pick tracks by name to mix them; their volumes move together.";
    title.classList.add("hint");
  } else {
    const name = document.createElement("span");
    name.className = "name fits";
    name.textContent = names(keys);
    name.title = keys.map((k) => partOf(k)?.name ?? k).join(", ");
    const scope = document.createElement("span");
    scope.className = "hint";
    scope.textContent = "Whole song";
    title.append(name, scope);
    const one = keys.length === 1 ? partOf(keys[0]) : null;
    if (gesture?.factor != null && gesture.keys.length > 1 && studio.isShown(gesture.project)) {
      const factor = document.createElement("span");
      factor.className = "mix-factor";
      factor.textContent = `×${gesture.factor.toFixed(2)}`;
      title.append(factor);
    }
    if (one) {
      title.append(sends ? button("Back to levels", "Volume and pan", () => { sends = false; draw(); })
        : button("FX sends ›", `${one.name}'s reverb, chorus and delay sends`, () => { sends = true; draw(); }));
    }
    if (one && sends) {
      for (const level of SENDS) rows.push(slider(LABELS[level], one.key, level, levelOf(one.key, level), String(levelOf(one.key, level))));
      const reach = document.createElement("div");
      reach.className = "mix-reach hint";
      reach.textContent = sendsHere();
      if (!one.vocal) reach.title = "These are the song's. An insertion effect changes them for an instrument track. In GS, the effect's own sends replace the track's three. In XG, the track's reverb and chorus sends take the sound after the effect, and its delay send reaches nothing.";
      rows.push(reach);
    } else if (one) {
      const volume = levelOf(one.key, "volume");
      const pan = levelOf(one.key, "pan");
      rows.push(slider(LABELS.volume, one.key, "volume", volume, String(volume)), slider(LABELS.pan, one.key, "pan", pan, panText(pan)));
    } else {
      // the part with the highest base moves the rest; the highest level sets the slider, the others show as dots
      const { base } = group;
      const ref = keys.reduce((a, k) => ((base.get(k) ?? 0) > (base.get(a) ?? 0) ? k : a));
      const levels = keys.map((k) => levelOf(k, "volume"));
      const peak = Math.max(...levels);
      rows.push(slider("Linked volume", ref, "volume", peak, "0–127", levels.filter((v) => v < peak)));
    }
  }
  // why a move moved nothing; else, with an instrument track picked, when its level is heard only once let go
  // (playback.js ``studio.mixesLive``), and which levels shown the song does not send
  const unsent = keys.length === 1 ? (sends ? SENDS : ["volume", "pan"]).filter((level) => partOf(keys[0])?.unsent.includes(level)) : [];
  const note = info || [
    keys.some((k) => partOf(k) && !partOf(k).vocal) && studio.mixesLive && !studio.mixesLive() ? HEARD_SAVED : "",
    unsent.length ? `${unsent.map((level) => LABELS[level]).join(" and ")} not sent: this track plays with what its channel has until you move it here.` : "",
  ].filter(Boolean).join(" ");
  const told = document.createElement("div");
  told.className = "mix-info";
  told.hidden = !note;
  told.textContent = note;
  panel.replaceChildren(title, told, ...rows);
  if (focused) panel.querySelector(`[data-level="${CSS.escape(focused)}"]`)?.focus();
}

function draw() {
  for (const key of [...cells.keys()]) {
    if (cells.get(key).head.isConnected) drawCell(key);
    else cells.delete(key);
  }
  $("mix-all").disabled = !parts().length;
  $("mix-clear").disabled = !pickedKeys().length;
  drawPanel();
}

// --- the view ------------------------------------------------------------------------------------------------------------

// The part focused, picked alone, and where a Shift range starts.
function pickFocused() {
  const key = studio.focusKey();
  if (!key || !partOf(key)) return;
  anchor = key;
  choose([key]);
}

function view(mix) {
  studio.showEditor();
  if (studio.mixView === mix) return;
  cancel();
  const one = pickedKeys().length === 1 ? pickedKeys()[0] : null;
  studio.mixView = mix;
  $("editor-tab").textContent = mix ? "Mix" : "Piano roll";
  document.body.classList.toggle("mix-view", mix);
  $("view-track").setAttribute("aria-pressed", String(!mix));
  $("view-mix").setAttribute("aria-pressed", String(mix));
  if (mix && !pickedKeys().length) pickFocused();
  if (!mix && one) studio.focus(one);
  studio.render(); // the heads as this view draws them, and the piano roll at its size again
  draw();
}

$("view-track").addEventListener("click", () => view(false));
$("view-mix").addEventListener("click", () => view(true));
$("mix-all").addEventListener("click", () => choose(parts().map((p) => p.key)));
$("mix-clear").addEventListener("click", () => choose([]));

// Each song read: the parts it no longer has, or all when it is another work's, are let go (``choose``); otherwise the
// bases are taken again when it gives a level other than the one this page wrote or read last. The one place levels
// are judged.
document.addEventListener("song", () => {
  if (studio.lockReason()) cancel();
  const keys = pickedKeys().filter((k) => partOf(k));
  if (keys.length !== picked.keys.length || !studio.isShown(picked.project)) choose(keys);
  else if (keys.some((k) => partOf(k).mix.volume !== group.expected.get(k))) rebase();
  draw();
});
document.addEventListener("project", () => {
  cancel();
  picked = { project: null, keys: [] };
  anchor = null;
  rebase(); // none picked: an empty group
  draw();
});
document.addEventListener("readiness", () => draw());
// The page is held now (progress.js): a gesture under way ends with nothing saved, and its preview with it, as
// Escape ends it; one being saved goes on.
document.addEventListener("page-held", cancel);
// A part focused in the Track view is the one picked.
document.addEventListener("track-selected", () => {
  if (!studio.mixView) pickFocused();
});
// An instance prepared to play (playback.js tells this before it asks for the preparation): a gesture under way ends
// with nothing saved, and its preview with it; one being saved is no longer heard; no level moves until it plays.
document.addEventListener("transport", () => {
  const preparing = studio.playState?.() === "preparing";
  if (preparing && gesture) {
    if (gesture.saving) studio.endMix();
    else {
      cancel();
      info = PREPARING;
    }
  } else if (!preparing && info === PREPARING) info = "";
  draw();
});
if (studio.song) draw();
