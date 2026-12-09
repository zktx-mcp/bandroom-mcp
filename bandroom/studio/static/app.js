// Bandroom studio: draws the song the server sends and sends back the person's
// selection, instrument changes and undo/redo. Musical decisions (layout,
// compiling clips) happen in Python.

const $ = (id) => document.getElementById(id);

const TRACK_COLORS = ["#5aa9ff", "#f2a65a", "#7bd88f", "#c792ea", "#ff7a90", "#4fd1c5", "#e6c86e", "#9aa5ff"];
const SECTION_COLORS = ["#2d4566", "#4b3866", "#2c5a48", "#66502c", "#66303a", "#2c5866"];
const NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
const BLACK = new Set([1, 3, 6, 8, 10]);
const RULER_H = 36;
const ROW_H = 44;
const KEY_H = 12;
const DRUM_KEY_H = 20;
const PX_PER_QUARTER = 28; // the piano roll's horizontal scale
const HEAD_W = 200;
const CURVE_COLORS = ["#ffd166", "#6ee7b7", "#f472b6", "#93c5fd", "#fca5a5", "#c4b5fd", "#fdba74", "#a7f3d0"];
const CURVE_ROW_H = 16; // one name in the list beside the automation
const CURVE_MIN_H = 88;
const TAG_COLOR = "#e0b354";
const TAG_LIT = "#ffd98a";
const TAG_HIT = 7; // how far down from a lane's top a press picks its tag
let tagMarks = []; // where each tag is drawn, for picking it with the pointer

let song = null;
let selected = null;
// muted: ids of tracks switched off for listening. Only the studio's playback
// changes; the song and its MIDI export are untouched.
export const studio = {
  song: null, playhead: null, onSeek: null, onPlayhead: null, muted: new Set(), onMute: null,
  focusTag: null, hoverTag: null, // the tag picked in the memo pad or on the lanes, and the one under the pointer
};

// --- time ------------------------------------------------------------------
// The song's tempo may change, so seconds and ticks are converted through a
// table built from the tempo points the server sends (the same ones the MIDI
// carries): each row is where a tempo starts, in ticks and in seconds.

let tempoTable = [{ tick: 0, seconds: 0, perTick: 60 / (120 * 480) }];

function buildTempoTable(points, ppq) {
  const rows = [];
  let seconds = 0;
  points.forEach(([tick, micros], i) => {
    if (i) seconds += (tick - points[i - 1][0]) * rows[i - 1].perTick;
    rows.push({ tick, seconds, perTick: micros / 1e6 / ppq });
  });
  if (rows.length) tempoTable = rows;
}

function tempoRow(value, key) {
  let row = tempoTable[0];
  for (const next of tempoTable) {
    if (next[key] > value) break;
    row = next;
  }
  return row;
}

studio.toSeconds = (tick) => {
  const row = tempoRow(tick, "tick");
  return row.seconds + (tick - row.tick) * row.perTick;
};
studio.toTick = (seconds) => {
  const row = tempoRow(seconds, "seconds");
  return row.tick + (seconds - row.seconds) / row.perTick;
};
studio.bpmAt = (tick) => 60 / (tempoRow(tick, "tick").perTick * (song?.ppq || 480));

// --- data ------------------------------------------------------------------

async function getJSON(path) {
  const res = await fetch(path, { cache: "no-store" });
  const body = await res.json();
  if (!res.ok) throw body.error || { code: "HTTP_" + res.status, message: res.statusText };
  return body;
}

// Errors stay until the part that raised them clears its own (source).
export function showError(err, source = "app") {
  const el = $("error");
  if (!err) {
    if (el.dataset.source === source) el.hidden = true;
    return;
  }
  el.hidden = false;
  el.dataset.source = source;
  el.textContent = `${err.code ?? "ERROR"}: ${err.message ?? err}${err.hint ? " — " + err.hint : ""}`;
}

async function load() {
  song = await getJSON("/api/song");
  studio.song = song;
  buildTempoTable(song.tempo_points || [], song.ppq || 480);
  if (!song.tracks.some((t) => t.track === selected)) selected = song.tracks[0]?.track ?? null;
  for (const id of studio.muted) if (!song.tracks.some((t) => t.track === id)) studio.muted.delete(id);
  render();
  syncTransport();
  loadSelection();
  studio.selection = () => selection;
  studio.reload = load;
  studio.redraw = drawArrange;
  document.dispatchEvent(new CustomEvent("song", { detail: song }));
}

async function poll() {
  try {
    const { revision, can_undo, can_redo } = await getJSON("/api/status");
    $("undo").disabled = !can_undo;
    $("redo").disabled = !can_redo;
    $("live").classList.remove("stale");
    if (!song || revision !== song.revision) await load();
    showError(null, "poll");
  } catch (err) {
    $("live").classList.add("stale");
    showError(err.code ? err : { code: "OFFLINE", message: "Cannot reach the studio server", hint: "Is `bandroom studio` still running?" }, "poll");
  }
}

// --- helpers ---------------------------------------------------------------

const trackColor = (i) => TRACK_COLORS[i % TRACK_COLORS.length];
const sectionColor = (name) => {
  const names = [...new Set(song.sections.map((s) => s.name))];
  return SECTION_COLORS[names.indexOf(name) % SECTION_COLORS.length];
};
const pitchName = (p) => `${NAMES[p % 12]}${Math.floor(p / 12) - 1}`;
const totalTicks = () => song.total_ticks || (song.ppq || 480) * 32;

// --- bars ------------------------------------------------------------------
// song.bars holds every bar as [start tick, beats in the bar, beat note value],
// sent by the server. All bar and beat arithmetic goes through it, so a song
// whose time signature changes is drawn and counted right.

const rollScale = () => PX_PER_QUARTER / (song?.ppq || 480);
const barCount = () => song?.bars?.length ?? 0;
const beatTicks = (bar) => ((song.ppq || 480) * 4) / bar[2];

// Index (0-based) of the bar a tick falls in; the last bar for ticks at or past the end.
function barIndexAt(tick) {
  const bars = song.bars;
  let lo = 0, hi = bars.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (bars[mid][0] <= tick) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}
// Start tick of bar n (1-based); bar count + 1 is the end of the song.
const barStart = (n) => (n <= barCount() ? song.bars[n - 1][0] : totalTicks());
studio.barTicksAt = (tick) => {
  if (!barCount()) return (song?.ppq || 480) * 4;
  const bar = song.bars[barIndexAt(tick)];
  return bar[1] * beatTicks(bar);
};

const timeSigAt = (tick) => {
  if (!barCount()) return song.info.time_sig;
  const bar = song.bars[barIndexAt(tick)];
  return `${bar[1]}/${bar[2]}`;
};
const keyAt = (tick) => (song.keys || []).filter(([at]) => at <= tick).pop()?.[1] ?? song.info.key;

// Every beat line up to the end, with whether it starts a bar.
function beatLines() {
  const out = [];
  if (!barCount()) return out;
  song.bars.forEach((bar, i) => {
    for (let beat = 0; beat < bar[1]; beat++) out.push({ tick: bar[0] + beat * beatTicks(bar), isBar: beat === 0 });
  });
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

export function formatPosition(tick) {
  if (!barCount()) return "1 : 1";
  const i = barIndexAt(tick);
  const bar = song.bars[i];
  const beat = Math.min(bar[1], Math.floor((tick - bar[0]) / beatTicks(bar)) + 1);
  return `${i + 1} : ${Math.max(1, beat)}`;
}

// --- drawing ---------------------------------------------------------------

function render() {
  const p = song.info;
  $("title").textContent = p.title;
  $("meta").textContent = `${p.key} · ${p.bpm} BPM · ${p.time_sig}`;
  $("revision").textContent = `revision ${song.revision}`;
  document.title = `${p.title} — Bandroom Studio`;
  renderHeads();
  drawArrange();
  drawRoll();
}

function renderHeads() {
  const heads = $("heads");
  heads.replaceChildren(
    ...song.tracks.map((t, i) => {
      const el = document.createElement("div");
      el.className = "head" + (t.track === selected ? " selected" : "");
      el.style.borderLeftColor = trackColor(i);
      const muted = studio.muted.has(t.track);
      el.classList.toggle("muted", muted);
      el.innerHTML = `<button class="lock" type="button"></button><button class="mute" type="button"></button><div class="name"></div><div class="detail"></div>`;
      const button = el.querySelector(".mute");
      button.textContent = "M";
      button.title = muted ? `Unmute ${t.track}` : `Mute ${t.track} while listening (the song is not changed)`;
      button.setAttribute("aria-pressed", String(muted));
      button.onclick = (e) => {
        e.stopPropagation(); // do not select the track
        toggleMute(t.track);
        button.blur(); // give Space back to play/stop
      };
      const locked = t.owner === "human";
      const lock = el.querySelector(".lock");
      lock.textContent = locked ? "Locked" : "Lock";
      lock.title = locked ? `Unlock ${t.track}: the AI may change it again` : `Lock ${t.track}: the AI may no longer change it`;
      lock.setAttribute("aria-pressed", String(locked));
      lock.onclick = (e) => {
        e.stopPropagation(); // do not select the track
        setOwner(t.track, locked ? song.main_agent : "human", lock);
      };
      el.querySelector(".name").textContent = t.track;
      el.querySelector(".detail").replaceChildren(instrumentPicker(t));
      el.title = `${t.instrument_name}${channelNote(t)}${locked ? "\nlocked: the AI may not change it" : ""}${t.style ? "\n" + t.style : ""}`;
      el.onclick = () => select(t.track);
      return el;
    }),
  );
  if (!song.tracks.length) heads.innerHTML = `<div class="head"><div class="detail">No tracks yet</div></div>`;
}

// What the track sets on its channel besides the sound's name: bank numbers that are not 0, tuning, modulation depth range.
function channelNote(t) {
  const parts = [];
  if (t.bank || t.bank_lsb) parts.push(`program ${t.program}, bank ${t.bank}, bank LSB ${t.bank_lsb}`);
  if (t.coarse_tuning != null) parts.push(`coarse tuning ${t.coarse_tuning > 0 ? "+" : ""}${t.coarse_tuning} semitones`);
  if (t.fine_tuning != null) parts.push(`fine tuning ${t.fine_tuning > 0 ? "+" : ""}${t.fine_tuning} cents`);
  if (t.modulation_depth_range != null) parts.push(`modulation depth range ${t.modulation_depth_range} semitones`);
  return parts.length ? `\n${parts.join("\n")}` : "";
}

// Lock or unlock a track: recorded in the song as the person, and undone like any change.
async function setOwner(track, owner, button) {
  button.disabled = true;
  try {
    const res = await fetch("/api/track", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ track, owner }),
    });
    const data = await res.json();
    if (!res.ok) throw data.error;
    showError(data.export_warning ?? null, "track");
    await load();
  } catch (err) {
    showError(err, "track");
  } finally {
    button.disabled = false;
  }
}

// The track's sound: a button that opens the sound picker (sounds.js). A sound
// from a soundfont other than the default one shows that soundfont's file.
function instrumentPicker(t) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "instrument";
  button.textContent = t.instrument_name;
  if (t.soundfont) {
    const font = document.createElement("span");
    font.className = "instrument-font";
    font.textContent = t.soundfont.split("/").pop();
    button.append(font);
  }
  button.title = `${t.instrument_name}${t.soundfont ? ` from ${t.soundfont}` : ""}\nChange ${t.track}'s sound. The notes stay; the change is saved in the song.`;
  button.addEventListener("click", (e) => {
    e.stopPropagation(); // do not select the track
    studio.openSoundPicker?.(t);
    button.blur();
  });
  return button;
}

function toggleMute(id) {
  if (studio.muted.has(id)) studio.muted.delete(id);
  else studio.muted.add(id);
  if (studio.onMute) studio.onMute();
  renderHeads();
  drawArrange();
}

function drawArrange() {
  const canvas = $("arrange");
  const w = canvas.parentElement.clientWidth;
  const rows = Math.max(song.tracks.length, 1);
  const ctx = canvas2d(canvas, w, RULER_H + rows * ROW_H);
  const total = totalTicks();
  const x = (t) => (t / total) * w;

  ctx.fillStyle = "#1a1d22";
  ctx.fillRect(0, 0, w, RULER_H + rows * ROW_H);

  if (!song.sections.length) {
    ctx.fillStyle = "#8a909c";
    ctx.fillText("No song structure yet. Ask your assistant to set one.", 12, RULER_H / 2);
    return;
  }

  // ruler: sections on top, bar numbers below
  for (const s of song.sections) {
    const x0 = x(s.start_tick);
    const x1 = x(s.start_tick + s.ticks);
    ctx.fillStyle = sectionColor(s.name);
    ctx.fillRect(x0, 0, x1 - x0 - 1, 18);
    ctx.fillStyle = "#e8eaee";
    ctx.fillText(`${s.name} · ${s.bars}`, x0 + 6, 9);
  }
  const narrowest = Math.min(...song.bars.map((bar, i) => x(barStart(i + 2)) - x(bar[0])));
  const step = narrowest >= 22 ? 1 : narrowest >= 8 ? 4 : 8;
  ctx.fillStyle = "#8a909c";
  song.bars.forEach((bar, b) => {
    const bx = x(bar[0]);
    ctx.fillRect(bx, 18, 1, b % step === 0 ? 18 : 5);
    if (b % step === 0) ctx.fillText(String(b + 1), bx + 3, 28);
  });

  // lanes
  song.tracks.forEach((t, i) => {
    const y = RULER_H + i * ROW_H;
    ctx.fillStyle = t.track === selected ? "#232831" : i % 2 ? "#1c1f24" : "#1a1d22";
    ctx.fillRect(0, y, w, ROW_H);
    ctx.fillStyle = "#2c3038";
    ctx.fillRect(0, y + ROW_H - 1, w, 1);
    const color = trackColor(i);
    ctx.globalAlpha = studio.muted.has(t.track) ? 0.3 : 1;
    const pitches = t.notes.map((n) => n[2]);
    const lo = Math.min(...pitches);
    const span = Math.max(Math.max(...pitches) - lo, 1);
    for (const s of song.sections) {
      if (!t.clips[s.name]) continue;
      const x0 = x(s.start_tick) + 1;
      const x1 = x(s.start_tick + s.ticks) - 2;
      ctx.fillStyle = color + "33";
      ctx.fillRect(x0, y + 3, x1 - x0, ROW_H - 7);
      ctx.strokeStyle = color + "aa";
      ctx.strokeRect(x0 + 0.5, y + 3.5, x1 - x0 - 1, ROW_H - 8);
    }
    ctx.fillStyle = color;
    for (const [start, dur, pitch] of t.notes) {
      const ny = y + ROW_H - 8 - ((pitch - lo) / span) * (ROW_H - 14);
      ctx.fillRect(x(start), ny, Math.max(x(dur), 1), 1.5);
    }
  });

  ctx.globalAlpha = 1;

  // section boundaries over the lanes
  ctx.fillStyle = "#3a404b";
  for (const s of song.sections) ctx.fillRect(x(s.start_tick), RULER_H, 1, rows * ROW_H);

  // tags: a strip along the top of each tagged lane (or under the ruler for a tag on every track)
  tagMarks = [];
  for (const tag of song.tags || []) {
    const at = tag.location;
    if (tag.deleted || !at || at.missing) continue;
    const lit = studio.focusTag === tag.tag || studio.hoverTag === tag.tag;
    const lanes = at.tracks.length ? at.tracks.map((n) => song.tracks.findIndex((t) => t.track === n)).filter((i) => i >= 0) : [-1];
    for (const [first, last] of at.ranges) {
      const x0 = x(barStart(first));
      const x1 = x(barStart(last + 1));
      for (const row of lanes) {
        const y = row < 0 ? RULER_H - 4 : RULER_H + row * ROW_H;
        ctx.fillStyle = lit ? TAG_LIT : TAG_COLOR;
        ctx.fillRect(x0 + 1, y + 1, x1 - x0 - 2, lit ? 5 : 4);
        if (lit && row >= 0) {
          ctx.strokeStyle = TAG_LIT;
          ctx.lineWidth = 1.5;
          ctx.strokeRect(x0 + 1.25, y + 1.25, x1 - x0 - 2.5, ROW_H - 2.5);
          ctx.fillText(`#${tag.tag}`, x0 + 4, y + 13);
        }
        tagMarks.push({ tag: tag.tag, x0, x1, y0: y, y1: y + TAG_HIT });
      }
    }
  }

  const box = selectionBox();
  if (box) {
    const x0 = x(barStart(box.fromBar));
    const x1 = x(barStart(box.toBar + 1));
    const y0 = RULER_H + box.fromRow * ROW_H;
    const y1 = RULER_H + (box.toRow + 1) * ROW_H;
    ctx.fillStyle = "rgba(90, 169, 255, 0.18)";
    ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
    ctx.strokeStyle = "#5aa9ff";
    ctx.lineWidth = 1.5;
    ctx.strokeRect(x0 + 0.75, y0 + 0.75, x1 - x0 - 1.5, y1 - y0 - 1.5);
    ctx.fillRect(x0, 0, x1 - x0, RULER_H); // mark the bars on the ruler too
  }

  if (studio.playhead != null) drawHead(ctx, x(studio.playhead), RULER_H + rows * ROW_H);
}

// The playhead line with a handle on top: the line can be dragged left and right.
function drawHead(ctx, px, h) {
  ctx.fillStyle = "#ffffff";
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

function drawRoll() {
  const track = song.tracks.find((t) => t.track === selected);
  const index = song.tracks.indexOf(track);
  $("editor-title").textContent = track ? `${track.track} — ${track.instrument_name}` : "Piano roll";
  const rows = rollRows(track);
  const kh = track?.drums ? DRUM_KEY_H : KEY_H;
  const rowOf = new Map(rows.map((p, i) => [p, i]));
  const h = Math.max(rows.length * kh, 1);
  const total = totalTicks();
  const scale = rollScale();
  const w = Math.max(Math.ceil(total * scale), $("roll-scroll").clientWidth);

  // keys
  const keys = canvas2d($("keys"), HEAD_W, h);
  rows.forEach((p, i) => {
    const y = i * kh;
    keys.fillStyle = track.drums ? (i % 2 ? "#1c1f24" : "#20242a") : BLACK.has(p % 12) ? "#15171b" : "#2a2e36";
    keys.fillRect(0, y, HEAD_W, kh);
    keys.fillStyle = "#2c3038";
    keys.fillRect(0, y + kh - 1, HEAD_W, 1);
    const label = track.drums ? `${song.drum_names[p] ?? ""} ${pitchName(p)}` : p % 12 === 0 ? pitchName(p) : "";
    if (label) {
      keys.fillStyle = "#aab0bb";
      keys.fillText(label.trim(), 8, y + kh / 2);
    }
  });

  // grid
  const ctx = canvas2d($("roll"), w, h);
  rows.forEach((p, i) => {
    ctx.fillStyle = !track.drums && BLACK.has(p % 12) ? "#191b20" : "#1e2127";
    ctx.fillRect(0, i * kh, w, kh);
    ctx.fillStyle = "#24282f";
    ctx.fillRect(0, i * kh + kh - 1, w, 1);
  });
  for (const line of beatLines()) {
    ctx.fillStyle = line.isBar ? "#3a404b" : "#262a31";
    ctx.fillRect(Math.round(line.tick * scale), 0, 1, h);
  }
  for (const s of song.sections) {
    ctx.fillStyle = sectionColor(s.name);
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
  drawCurves(track, w, scale, total);
}

// --- automation ------------------------------------------------------------------
// Under the piano roll: what the selected track sends besides its notes
// (controllers, pitch bend, channel and key pressure, NRPN values), exactly as
// the MIDI carries it. Each value holds until the next one. Every curve is
// drawn over the full height between its own lowest and highest possible
// value. The track's channel mode messages are a last row of marks.

const hiddenCurves = new Set(); // "track:name" of automation switched off in the list

// The value in effect at a tick: the last point at or before it.
function curveValueAt(points, tick) {
  let lo = 0;
  let hi = points.length - 1;
  if (!points.length || points[0][0] > tick) return null;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (points[mid][0] <= tick) lo = mid;
    else hi = mid - 1;
  }
  return points[lo][1];
}

function drawCurves(track, w, scale, total) {
  const automation = track?.automation ?? [];
  const modes = []; // [tick, names]: messages on the same tick share one label
  for (const [tick, message] of track?.mode_messages ?? []) {
    const name = message.replaceAll("_", " ");
    if (modes.length && modes.at(-1)[0] === tick) modes.at(-1)[1] += `, ${name}`;
    else modes.push([tick, name]);
  }
  $("automation").hidden = !automation.length && !modes.length;
  if (!automation.length && !modes.length) return;
  const h = Math.max(CURVE_MIN_H, (automation.length + (modes.length ? 1 : 0)) * CURVE_ROW_H + 8);
  const pad = 6;
  const y = (c, v) => pad + (1 - (v - c.min) / (c.max - c.min)) * (h - 2 * pad);

  // the list: color, name, and the value where the playhead is
  const keys = canvas2d($("curve-keys"), HEAD_W, h);
  automation.forEach((c, i) => {
    const off = hiddenCurves.has(`${track.track}:${c.name}`);
    const cy = 4 + i * CURVE_ROW_H + CURVE_ROW_H / 2;
    keys.globalAlpha = off ? 0.35 : 1;
    keys.fillStyle = CURVE_COLORS[i % CURVE_COLORS.length];
    keys.fillRect(8, cy - 4, 8, 8);
    keys.fillStyle = "#aab0bb";
    keys.textAlign = "left";
    const label = c.description ? `${c.name} ${c.description}` : c.name;
    keys.fillText(c.automatic ? `${label} (automatic)` : label, 22, cy);
    const value = curveValueAt(c.points, studio.playhead ?? 0);
    if (value != null) {
      keys.textAlign = "right";
      keys.fillStyle = "#d7dbe2";
      keys.fillText(c.kind === "bend" ? `${value > 0 ? "+" : ""}${value.toFixed(2)}` : String(value), HEAD_W - 8, cy);
    }
  });
  keys.globalAlpha = 1;
  if (modes.length) {
    const cy = 4 + automation.length * CURVE_ROW_H + CURVE_ROW_H / 2;
    keys.fillStyle = "#e5e7eb";
    keys.fillRect(11, cy - 5, 2, 10);
    keys.fillStyle = "#aab0bb";
    keys.textAlign = "left";
    keys.fillText("mode messages", 22, cy);
    const last = curveValueAt(modes, studio.playhead ?? 0);
    if (last != null) {
      keys.textAlign = "right";
      keys.fillStyle = "#d7dbe2";
      keys.fillText(last, HEAD_W - 8, cy);
    }
  }

  // the lane
  const ctx = canvas2d($("curve-lane"), w, h);
  ctx.fillStyle = "#1a1c21";
  ctx.fillRect(0, 0, w, h);
  for (const line of beatLines()) {
    ctx.fillStyle = line.isBar ? "#3a404b" : "#23262d";
    ctx.fillRect(Math.round(line.tick * scale), 0, 1, h);
  }
  for (const s of song.sections) {
    ctx.fillStyle = sectionColor(s.name);
    ctx.fillRect(Math.round(s.start_tick * scale), 0, 2, h);
  }
  ctx.fillStyle = "#2c3038"; // the middle: where a pitch bend rests
  ctx.fillRect(0, Math.round(h / 2), w, 1);
  automation.forEach((c, i) => {
    if (hiddenCurves.has(`${track.track}:${c.name}`) || !c.points.length) return;
    ctx.strokeStyle = CURVE_COLORS[i % CURVE_COLORS.length];
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let last = y(c, c.points[0][1]);
    ctx.moveTo(c.points[0][0] * scale, last);
    for (const [tick, value] of c.points.slice(1)) {
      ctx.lineTo(tick * scale, last); // hold
      last = y(c, value);
      ctx.lineTo(tick * scale, last); // then step
    }
    ctx.lineTo(total * scale, last);
    ctx.stroke();
  });
  // mode messages: a mark across the lane and the message's name
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  for (const [tick, names] of modes) {
    const x = Math.round(tick * scale);
    ctx.fillStyle = "rgba(229, 231, 235, 0.55)";
    ctx.fillRect(x, 0, 1, h);
    ctx.fillStyle = "#e5e7eb";
    ctx.fillText(names, x + 3, 2 + automation.length * CURVE_ROW_H);
  }
  if (studio.playhead != null) {
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(Math.round(studio.playhead * scale), 0, 1, h);
  }
  $("automation-scroll").scrollLeft = $("roll-scroll").scrollLeft;
}

$("roll-scroll").addEventListener("scroll", () => {
  $("automation-scroll").scrollLeft = $("roll-scroll").scrollLeft;
});

$("curve-keys").addEventListener("click", (e) => {
  const track = song?.tracks.find((t) => t.track === selected);
  const curve = track?.automation?.[Math.floor((e.clientY - $("curve-keys").getBoundingClientRect().top - 4) / CURVE_ROW_H)];
  if (!curve) return;
  const key = `${track.track}:${curve.name}`;
  if (!hiddenCurves.delete(key)) hiddenCurves.add(key);
  drawRoll();
});

$("curve-lane").addEventListener("click", (e) => {
  if (!barCount()) return;
  seekTo(snapBeat((e.clientX - $("curve-lane").getBoundingClientRect().left) / rollScale()));
});

// --- interaction -------------------------------------------------------------

function select(id) {
  selected = id;
  render();
  centerRollVertically();
}

function centerRollVertically() {
  const track = song.tracks.find((t) => t.track === selected);
  if (!track || !track.notes.length || track.drums) return;
  const rows = rollRows(track);
  const mid = track.notes.reduce((a, n) => a + n[2], 0) / track.notes.length;
  const row = rows.findIndex((p) => p <= mid);
  const roll = document.querySelector(".roll");
  roll.scrollTop = Math.max(row * KEY_H - roll.clientHeight / 2, 0);
}

// --- moving through the song -------------------------------------------------
// Ways to move: dragging the playhead line in the track lanes or the piano
// roll; dragging along the bar ruler; clicking a track row (jumps to the start
// of that bar) or the piano roll.

const HEAD_GRAB_PX = 8; // how close to the line a press grabs it
let dragging = null; // the canvas whose playhead is being dragged
let dragged = false; // a drag just ended; the click that follows must not jump

const snapTo = (tick, step) => Math.max(0, Math.min(totalTicks(), Math.round(tick / step) * step));
// The nearest beat line, counting beats in the bar the tick is in.
function snapBeat(tick) {
  const bar = song.bars[barIndexAt(tick)];
  const step = beatTicks(bar);
  const snapped = bar[0] + Math.round((tick - bar[0]) / step) * step;
  return Math.max(0, Math.min(totalTicks(), snapped));
}
const snapLine = (tick) => snapTo(tick, (song.ppq || 480) / 4); // sixteenths: smooth enough to aim

function seekTo(tick) {
  if (studio.onSeek) studio.onSeek(tick);
  const scroll = $("roll-scroll");
  const px = tick * rollScale();
  if (px < scroll.scrollLeft || px > scroll.scrollLeft + scroll.clientWidth - 20) scroll.scrollLeft = Math.max(px - 40, 0);
}

function clock(tick) {
  const seconds = Math.floor(studio.toSeconds(tick));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function syncTransport() {
  const tick = studio.playhead ?? 0;
  $("position").textContent = formatPosition(tick);
  $("clock").textContent = `${clock(tick)} / ${clock(totalTicks())}`;
  const bpm = Math.round(studio.bpmAt(tick) * 10) / 10;
  $("meta").textContent = `${keyAt(tick)} · ${bpm} BPM · ${timeSigAt(tick)}`; // key, tempo and time signature where the playhead is
}


// Each canvas maps a pointer to a tick its own way.
const views = {
  arrange: {
    tick: (e) => ((e.clientX - $("arrange").getBoundingClientRect().left) / $("arrange").getBoundingClientRect().width) * totalTicks(),
    px: (tick) => (tick / totalTicks()) * $("arrange").getBoundingClientRect().width,
    ruler: (e) => e.clientY - $("arrange").getBoundingClientRect().top < RULER_H,
  },
  roll: {
    tick: (e) => (e.clientX - $("roll").getBoundingClientRect().left) / rollScale(),
    px: (tick) => tick * rollScale(),
    ruler: () => false,
  },
};

const nearHead = (view, e) => {
  if (studio.playhead == null) return false;
  const rect = $(view === views.arrange ? "arrange" : "roll").getBoundingClientRect();
  return Math.abs(e.clientX - rect.left - view.px(studio.playhead)) <= HEAD_GRAB_PX;
};

// --- undo and redo -----------------------------------------------------------
// Each press steps over one change to the song, whoever made it (the person or
// the AI). The step is recorded like any other change, so nothing is lost.

async function step(which) {
  const button = $(which);
  if (button.disabled) return;
  button.disabled = true;
  try {
    const res = await fetch(`/api/${which}`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw data.error;
    showError(data.export_warning ?? null, "history"); // the step was made; the MIDI file may not have followed
    $("undo").disabled = !data.can_undo;
    $("redo").disabled = !data.can_redo;
    await load();
  } catch (err) {
    showError(err, "history");
  }
  button.blur(); // give Space back to play/stop
}

$("undo").addEventListener("click", () => step("undo"));
$("redo").addEventListener("click", () => step("redo"));
document.addEventListener("keydown", (e) => {
  if (e.key.toLowerCase() !== "z" || !(e.metaKey || e.ctrlKey) || e.altKey) return;
  if (e.target.closest?.("input, select, textarea")) return;
  e.preventDefault();
  step(e.shiftKey ? "redo" : "undo");
});

// --- selecting a part to talk about ------------------------------------------
// Drag over the track lanes to select tracks and whole bars. The selection is
// saved for the AI (`get_selection`), so the person can say "make this part …".

let selection = null; // {tracks: [...], from_bar, to_bar} as the server has it
let selecting = null; // {row, bar} where the press started on a lane, until release
let pending = null; // the box being dragged

const laneAt = (e) => {
  const rect = $("arrange").getBoundingClientRect();
  const row = Math.floor((e.clientY - rect.top - RULER_H) / ROW_H);
  const bar = barIndexAt(Math.max(0, views.arrange.tick(e))) + 1;
  return { row: Math.max(0, Math.min(song.tracks.length - 1, row)), bar: Math.max(1, Math.min(barCount(), bar)) };
};

function selectionBox() {
  if (pending) return pending;
  if (!selection || !song) return null;
  const rows = selection.tracks.map((id) => song.tracks.findIndex((t) => t.track === id)).filter((i) => i >= 0);
  if (!rows.length) return null;
  return { fromRow: Math.min(...rows), toRow: Math.max(...rows), fromBar: selection.from_bar, toBar: selection.to_bar };
}

function boxFrom(a, b) {
  return { fromRow: Math.min(a.row, b.row), toRow: Math.max(a.row, b.row), fromBar: Math.min(a.bar, b.bar), toBar: Math.max(a.bar, b.bar) };
}

async function saveSelection(box) {
  const body = box
    ? { tracks: song.tracks.slice(box.fromRow, box.toRow + 1).map((t) => t.track), from_bar: box.fromBar, to_bar: box.toBar }
    : null;
  try {
    const res = await fetch("/api/selection", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ selection: body }),
    });
    const data = await res.json();
    if (!res.ok) throw data.error;
    showSelection(data.selection);
    showError(null, "selection");
  } catch (err) {
    showError(err, "selection");
  }
}

function showSelection(described) {
  selection = described ? { tracks: described.tracks, from_bar: Number(described.bars.split("-")[0]), to_bar: Number(described.bars.split("-").pop()) } : null;
  const bar = $("selection");
  bar.hidden = !described;
  if (described) {
    const where = described.sections.map((s) => `${s.section}${s.whole_section ? "" : " " + s.bars_in_section}`).join(", ");
    $("selection-text").textContent = `${described.tracks.join(", ")} · bars ${described.bars} (${where})`;
    $("selection-copy").dataset.text = described.labels.join(" ");
  }
  drawArrange();
}

async function loadSelection() {
  try {
    const res = await fetch("/api/selection", { cache: "no-store" });
    if (res.ok) showSelection((await res.json()).selection);
  } catch {
    /* the poll reports a lost server */
  }
}

$("selection-clear").addEventListener("click", (e) => {
  saveSelection(null);
  e.currentTarget.blur();
});
$("selection-copy").addEventListener("click", async (e) => {
  const button = e.currentTarget;
  await navigator.clipboard?.writeText(button.dataset.text || "");
  button.textContent = "Copied";
  setTimeout(() => (button.textContent = "Copy"), 1200);
  button.blur();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && selection) saveSelection(null);
});

// A press anywhere else clears the selection. These keep it: the selection
// itself, the selection bar, controls (play, undo/redo, on/off buttons), and
// moving the playhead (its line or the ruler), so the selected part can be
// played back.
function clearUnlessInside(spot) {
  if (!selection) return;
  const box = selectionBox();
  const inside = spot && box && spot.row >= box.fromRow && spot.row <= box.toRow && spot.bar >= box.fromBar && spot.bar <= box.toBar;
  if (!inside) saveSelection(null);
}

document.addEventListener("click", (e) => {
  if (!selection) return;
  if (e.target.closest("button, input, select, textarea, a, #selection, #arrange, #roll, #automation")) return;
  saveSelection(null);
});

for (const [id, view] of Object.entries(views)) {
  const canvas = $(id);
  canvas.addEventListener("pointerdown", (e) => {
    if (!song?.sections.length || e.button !== 0) return;
    const onLine = nearHead(view, e);
    if (view === views.arrange && !onLine) {
      const rect = canvas.getBoundingClientRect();
      const px = e.clientX - rect.left, py = e.clientY - rect.top;
      const mark = tagMarks.find((m) => px >= m.x0 && px <= m.x1 && py >= m.y0 && py <= m.y1);
      if (mark) {
        document.dispatchEvent(new CustomEvent("tag-picked", { detail: mark.tag }));
        dragged = true; // not a click that moves the playhead
        e.preventDefault();
        return;
      }
    }
    if (!onLine && !view.ruler(e)) {
      if (view === views.arrange && song.tracks.length) {
        selecting = laneAt(e);
        dragged = false;
        canvas.setPointerCapture(e.pointerId);
        e.preventDefault();
      }
      return; // a press without a drag is a click: handled by "click"
    }
    dragging = canvas;
    dragged = false;
    canvas.setPointerCapture(e.pointerId);
    // Grabbing the line keeps it where it is; pressing the ruler jumps there first.
    if (!onLine) seekTo(snapLine(view.tick(e)));
    e.preventDefault();
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!song) return;
    if (selecting && view === views.arrange) {
      const here = laneAt(e);
      if (pending || here.bar !== selecting.bar || here.row !== selecting.row) {
        dragged = true;
        pending = boxFrom(selecting, here);
        drawArrange();
      }
      return;
    }
    if (dragging === canvas) {
      dragged = true;
      seekTo(snapLine(view.tick(e)));
      return;
    }
    canvas.style.cursor = nearHead(view, e) || view.ruler(e) ? "ew-resize" : "pointer";
  });
  const end = () => {
    if (dragging === canvas) dragging = null;
    if (selecting && view === views.arrange) {
      const start = selecting;
      selecting = null;
      if (pending) {
        const box = pending;
        pending = null;
        saveSelection(box);
      } else {
        clearUnlessInside(start); // a plain click on a lane
      }
    }
  };
  canvas.addEventListener("pointerup", end);
  canvas.addEventListener("pointercancel", end);
}

$("arrange").addEventListener("click", (e) => {
  if (!song?.sections.length || views.arrange.ruler(e)) return;
  if (dragged) return void (dragged = false);
  const rect = e.currentTarget.getBoundingClientRect();
  const row = Math.floor((e.clientY - rect.top - RULER_H) / ROW_H);
  if (row >= 0 && song.tracks[row]) select(song.tracks[row].track);
  seekTo(barStart(barIndexAt(Math.max(0, views.arrange.tick(e))) + 1));
});

$("roll").addEventListener("click", (e) => {
  if (!barCount()) return;
  if (dragged) return void (dragged = false);
  clearUnlessInside(null);
  seekTo(snapBeat(views.roll.tick(e)));
});

export function redrawPlayhead({ follow = false } = {}) {
  if (!song) return;
  drawArrange();
  drawRoll();
  syncTransport();
  if (studio.onPlayhead) studio.onPlayhead(studio.playhead ?? 0);
  if (follow && studio.playhead != null) {
    // Keep the playhead in view: page the piano roll when it runs off the right edge.
    const scroll = $("roll-scroll");
    const px = studio.playhead * rollScale();
    if (px < scroll.scrollLeft || px > scroll.scrollLeft + scroll.clientWidth - 20) scroll.scrollLeft = Math.max(px - 40, 0);
  }
}

window.addEventListener("resize", () => song && render());

await load().catch((err) => showError(err));
centerRollVertically();
setInterval(poll, 1000);
