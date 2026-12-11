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
let tagMarks = []; // where each tag is drawn (by its revision), for picking it with the pointer

// The layout sizes the canvases are drawn at, given to the stylesheet so the track heads line up with the lanes.
for (const [name, px] of [["--head-w", HEAD_W], ["--row-h", ROW_H], ["--ruler-h", RULER_H]]) document.documentElement.style.setProperty(name, `${px}px`);

let song = null;
let selected = null;
// muted: ids of tracks switched off for listening. Only the studio's playback
// changes; the song and its MIDI export are untouched.
export const studio = {
  song: null, playhead: null, onSeek: null, onPlayhead: null, muted: new Set(), onMute: null,
  // The tag picked in the memo pad or on the lanes, and the one under the pointer. A tag is known by its revision
  // (the change that made it), which a rename keeps.
  focusTag: null, hoverTag: null,
  selectedTrack: () => selected, // the track shown in the piano roll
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

// One request to the studio server: its response, or the error the server answered with thrown (one that says what
// failed when it gave none).
export async function request(path, init) {
  const res = await fetch(path, init);
  if (res.ok) return res;
  const body = await res.json().catch(() => null);
  throw body?.error ?? { code: `HTTP_${res.status}`, message: res.statusText || "The studio server refused the request" };
}

// A GET without a body, a POST with one: its JSON answer.
export async function api(path, body) {
  const init = body === undefined ? { cache: "no-store" } : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  return (await request(path, init)).json();
}

// The bytes of a file the studio server makes (the song's MIDI, a soundfont).
export async function bytes(path) {
  return (await request(path, { cache: "no-store" })).arrayBuffer();
}

// A change the person makes: sent to the studio server, then the song read again. What went wrong is shown under
// source: the refusal, or the warning that common.mid did not follow the change. done(answer) runs before the song
// is drawn again.
export async function change(path, body, source, done) {
  try {
    const data = await api(path, body);
    showError(data.export_warning ?? null, source);
    done?.(data);
    await load();
  } catch (err) {
    showError(err, source);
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
      close.addEventListener("click", () => showError(null, from));
      row.append(text, close);
      return row;
    }),
  );
}

async function load() {
  song = await api("/api/song");
  studio.song = song;
  buildTempoTable(song.tempo_points || [], song.ppq || 480);
  const shownBefore = selected;
  if (!song.tracks.some((t) => t.track === selected)) selected = song.tracks[0]?.track ?? null;
  for (const id of studio.muted) if (!song.tracks.some((t) => t.track === id)) studio.muted.delete(id);
  render();
  if (selected !== shownBefore) centerRollVertically();
  loadSelection();
  document.dispatchEvent(new CustomEvent("song", { detail: song }));
}
studio.reload = load;
studio.selection = () => selection;
studio.redraw = () => song && drawArrange();

async function poll() {
  try {
    const { revision, can_undo, can_redo } = await api("/api/status");
    $("undo").disabled = !can_undo;
    $("redo").disabled = !can_redo;
    if (!song || revision !== song.revision) await load();
    setLive(true);
    showError(null, "server");
  } catch (err) {
    setLive(false);
    showError(err.code ? err : { code: "OFFLINE", message: "Cannot reach the studio server", hint: "Is `bandroom studio` still running?" }, "server");
  }
}

function setLive(live) {
  $("live").classList.toggle("stale", !live);
  $("live").textContent = live ? "● synced" : "● not synced";
}

// --- helpers ---------------------------------------------------------------

const trackColor = (i) => TRACK_COLORS[i % TRACK_COLORS.length];
// A track's color by its name; grey for a name the song does not have.
export const trackColorOf = (name) => {
  const i = (song?.tracks ?? []).findIndex((t) => t.track === name);
  return i < 0 ? "#8a909c" : trackColor(i);
};
const sectionColor = (name) => {
  const names = [...new Set(song.occurrences.map((s) => s.section))];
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
  const i = barIndexAt(tick);
  const bar = song.bars[i];
  const beat = Math.min(bar[1], Math.floor((tick - bar[0]) / beatTicks(bar)) + 1);
  return `${i + 1} : ${Math.max(1, beat)}`;
}

// --- drawing ---------------------------------------------------------------

function render() {
  const p = song.info;
  $("title").textContent = $("title").title = p.title; // shortened on screen, whole on hover
  // The song's reset messages as [tick, system], in the order they go out: they change what every track plays.
  const resets = p.reset_messages ?? [];
  const named = { gm: "General MIDI 1", gm2: "General MIDI 2", gs: "GS", xg: "XG" };
  $("revision").textContent = `revision ${song.revision}${resets.length ? ` · resets to ${resets.map(([, s]) => named[s]).join(", ")}` : ""}`;
  // General MIDI 1 is heard when a reset to it is not followed by another at the same tick.
  $("revision").title = resets.some(([tick, system], i) => system === "gm" && (resets[i + 1]?.[0] ?? Infinity) > tick)
    ? "After a reset to General MIDI 1 the studio plays only what General MIDI has: no instrument variations, sounds from other soundfonts, second drum track, effects or GS part settings."
    : "";
  document.title = `${p.title} — Bandroom Studio`;
  renderHeads();
  drawArrange();
  drawRoll();
  syncTransport();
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
      el.innerHTML = `<button class="lock" type="button"></button><button class="mute" type="button"></button><div class="name fits"></div><div class="detail fits"></div>`;
      const button = el.querySelector(".mute");
      button.textContent = "M";
      button.title = muted ? `Unmute ${t.track}` : `Mute ${t.track} while listening (the song is not changed)`;
      button.setAttribute("aria-pressed", String(muted));
      button.onclick = (e) => {
        e.stopPropagation(); // do not select the track
        toggleMute(t.track);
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
      el.title = `${t.track}\n${t.instrument_name}${channelNote(t)}${locked ? "\nlocked: the AI may not change it" : ""}${t.style ? "\n" + t.style : ""}`;
      el.onclick = () => select(t.track);
      return el;
    }),
  );
  if (!song.tracks.length) heads.innerHTML = `<div class="head"><div class="detail">No tracks yet</div></div>`;
}

// What the track sets on its channel besides the sound's name: bank numbers that are not 0, tuning, modulation depth range,
// GS part settings, and its system exclusive and sequencer-specific events.
function channelNote(t) {
  const parts = [];
  if (t.channel == null)
    parts.push(
      t.plays
        ? "finds no channel: the song has more playing tracks than a MIDI file carries, so the file is not rewritten until tracks are emptied, deleted or combined"
        : "plays nothing, so it gave its channel up: its sound settings are not sent",
    );
  if (t.bank || t.bank_lsb) parts.push(`program ${t.program}, bank ${t.bank ?? 0}, bank LSB ${t.bank_lsb ?? 0}`);
  if (t.coarse_tuning != null) parts.push(`coarse tuning ${t.coarse_tuning > 0 ? "+" : ""}${t.coarse_tuning} semitones`);
  if (t.fine_tuning != null) parts.push(`fine tuning ${t.fine_tuning > 0 ? "+" : ""}${t.fine_tuning} cents`);
  if (t.modulation_depth_range != null) parts.push(`modulation depth range ${t.modulation_depth_range} semitones`);
  if (t.gs) parts.push(`GS part settings: ${Object.keys(t.gs).join(", ")}`);
  const count = (n, what) => (n ? [`${n} ${what}${n > 1 ? "s" : ""}`] : []);
  const sent = (type) => (t.exclusive_played ?? []).filter(([, sentType]) => sentType === type).length; // what the file sends, not what is kept past the end
  parts.push(...count(sent("system_exclusive"), "system exclusive message"), ...count(sent("sequencer_specific"), "sequencer-specific event"));
  return parts.length ? `\n${parts.join("\n")}` : "";
}

// Lock or unlock a track: recorded in the song as the person, and undone like any change.
async function setOwner(track, owner, button) {
  button.disabled = true;
  await change("/api/track", { track, owner }, "track");
  button.disabled = false;
}

// The track's sound: a button that opens the sound picker (sounds.js). A sound
// from a soundfont other than the default one shows that soundfont's file.
function instrumentPicker(t) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "instrument fits";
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

  if (!song.occurrences.length) {
    ctx.fillStyle = "#8a909c";
    ctx.fillText("No song structure yet. Ask your assistant to set one.", 12, RULER_H / 2);
    return;
  }

  // ruler: sections on top, bar numbers below
  for (const s of song.occurrences) {
    const x0 = x(s.start_tick);
    const x1 = x(s.start_tick + s.ticks);
    ctx.fillStyle = sectionColor(s.section);
    ctx.fillRect(x0, 0, x1 - x0 - 1, 18);
    ctx.fillStyle = "#e8eaee";
    ctx.fillText(fitText(ctx, `${s.section} · ${s.bars}`, x1 - x0 - 12), x0 + 6, 9);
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
    for (const s of song.occurrences) {
      if (!t.clips[s.section]) continue;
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
  for (const s of song.occurrences) ctx.fillRect(x(s.start_tick), RULER_H, 1, rows * ROW_H);

  // tags: a strip along the top of each tagged lane (or under the ruler for a tag on every track)
  tagMarks = [];
  for (const tag of song.tags || []) {
    const at = tag.location;
    if (tag.deleted || !at || at.missing) continue;
    const lit = studio.focusTag === tag.created_at_revision || studio.hoverTag === tag.created_at_revision;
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
          ctx.fillText(fitText(ctx, `#${tag.tag}`, x1 - x0 - 8), x0 + 4, y + 13);
        }
        tagMarks.push({ tag: tag.created_at_revision, x0, x1, y0: y, y1: y + TAG_HIT });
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
  $("editor-title").textContent = $("editor-title").title = track ? `${track.track} — ${track.instrument_name}` : "Piano roll";
  const rows = rollRows(track);
  const kh = track?.drums ? DRUM_KEY_H : KEY_H;
  const rowOf = new Map(rows.map((p, i) => [p, i]));
  const h = Math.max(rows.length * kh, 1);
  const total = totalTicks();
  const scale = rollScale();
  const w = Math.max(Math.ceil(total * scale), $("roll-scroll").clientWidth - HEAD_W); // the keys take the left of the scroller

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
  for (const s of song.occurrences) {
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
  for (const [tick, message] of track?.mode_messages_played ?? []) {
    const name = message.replaceAll("_", " ");
    if (modes.length && modes.at(-1)[0] === tick) modes.at(-1)[1] += `, ${name}`;
    else modes.push([tick, name]);
  }
  $("automation").hidden = !automation.length && !modes.length;
  if (!automation.length && !modes.length) return;
  const h = Math.max(CURVE_MIN_H, (automation.length + (modes.length ? 1 : 0)) * CURVE_ROW_H + 8);
  const pad = 6;
  const share = (c, v) => (c.max > c.min ? (v - c.min) / (c.max - c.min) : 0.5); // a curve with no room (bend range 0) sits in the middle
  const y = (c, v) => pad + (1 - share(c, v)) * (h - 2 * pad);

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
      const shown = c.kind === "bend" ? `${value > 0 ? "+" : ""}${value.toFixed(2)}` : String(Math.round(value * 100) / 100);
      keys.fillText(shown, HEAD_W - 8, cy);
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
  for (const s of song.occurrences) {
    ctx.fillStyle = sectionColor(s.section);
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

// --- interaction -------------------------------------------------------------

function select(id) {
  if (id === selected) return;
  selected = id;
  render();
  centerRollVertically();
  document.dispatchEvent(new CustomEvent("track-selected", { detail: id }));
}

function centerRollVertically() {
  const track = song.tracks.find((t) => t.track === selected);
  if (!track || !track.notes.length || track.drums) return;
  const rows = rollRows(track);
  const mid = track.notes.reduce((a, n) => a + n[2], 0) / track.notes.length;
  const row = rows.findIndex((p) => p <= mid);
  const roll = $("roll-scroll");
  roll.scrollTop = Math.max(row * KEY_H - roll.clientHeight / 2, 0);
}

// --- moving through the song -------------------------------------------------
// Ways to move: dragging the playhead line (in the track lanes, the piano roll
// or the automation lane); dragging along the bar ruler; clicking a track row
// (jumps to the start of that bar), the piano roll or the automation lane
// (jumps to the nearest beat).

const HEAD_GRAB_PX = 8; // how close to the line a press grabs it

const snapTo = (tick, step) => Math.max(0, Math.min(totalTicks(), Math.round(tick / step) * step));
// The nearest beat line, counting beats in the bar the tick is in.
function snapBeat(tick) {
  const bar = song.bars[barIndexAt(tick)];
  const step = beatTicks(bar);
  const snapped = bar[0] + Math.round((tick - bar[0]) / step) * step;
  return Math.max(0, Math.min(totalTicks(), snapped));
}
const snapLine = (tick) => snapTo(tick, (song.ppq || 480) / 4); // sixteenths: smooth enough to aim

// Page the piano roll so a tick is in view. The keys stay over the left of the scroller, so the notes in view are
// those from scrollLeft to scrollLeft + clientWidth - HEAD_W.
function keepInView(tick) {
  const scroll = $("roll-scroll");
  const px = tick * rollScale();
  if (px < scroll.scrollLeft || px > scroll.scrollLeft + scroll.clientWidth - HEAD_W - 20) scroll.scrollLeft = Math.max(px - 40, 0);
}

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
  $("meta").textContent = `${keyAt(tick)} · ${bpm} BPM · ${timeSigAt(tick)}`;
}

// --- undo and redo -----------------------------------------------------------
// Each press steps over one change to the song, whoever made it (the person or
// the AI). The step is recorded like any other change, so nothing is lost.

async function step(which) {
  const button = $(which);
  if (button.disabled) return;
  button.disabled = true;
  await change(`/api/${which}`, {}, "history", (data) => {
    $("undo").disabled = !data.can_undo;
    $("redo").disabled = !data.can_redo;
  });
}

$("undo").addEventListener("click", () => step("undo"));
$("redo").addEventListener("click", () => step("redo"));

// --- selecting a part to talk about ------------------------------------------
// Drag over the track lanes to select tracks and whole bars. The selection is
// saved for the AI (`get_selection`), so the person can say "make this part …".

let selection = null; // {tracks: [...], from_bar, to_bar} as the server has it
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
    showSelection((await api("/api/selection", { selection: body })).selection);
    showError(null, "selection");
  } catch (err) {
    showError(err, "selection");
  }
}

function showSelection(described) {
  selection = described ? { tracks: described.tracks, from_bar: described.from_bar, to_bar: described.to_bar } : null;
  const bar = $("selection");
  bar.hidden = !described;
  if (described) {
    const where = described.sections.map((s) => `${s.section}${s.bars_in_section && !s.whole_section ? " " + s.bars_in_section : ""}`).join(", ");
    $("selection-text").textContent = $("selection-text").title = `bars ${described.bars} · ${described.tracks.join(", ")} (${where})`;
    $("selection-copy").dataset.text = described.labels.join(", ");
  }
  drawArrange();
}

async function loadSelection() {
  try {
    showSelection((await api("/api/selection")).selection);
  } catch {
    /* the poll reports a lost server */
  }
}

$("selection-clear").addEventListener("click", () => saveSelection(null));
$("selection-copy").addEventListener("click", async (e) => {
  const button = e.currentTarget;
  await navigator.clipboard?.writeText(button.dataset.text || "");
  button.textContent = "Copied";
  setTimeout(() => (button.textContent = "Copy"), 1200);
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

// --- pointer gestures on the timelines ---------------------------------------
// Each canvas maps a pointer to a tick its own way. A press starts one gesture,
// decided by where it lands; moves carry it on and the release ends it.
//   head:  on the playhead line: drag it
//   tag:   on a tag's strip: pick that tag
//   ruler: on the bar ruler: jump there, then drag
//   lane:  on a track lane: drag to select tracks and bars, or click to choose the track and jump to its bar
//   beat:  on the piano roll or the automation lane: jump to the nearest beat

function timelineView(id, pxPerTick) {
  const canvas = $(id);
  const rect = () => canvas.getBoundingClientRect();
  return { canvas, rect, tick: (e) => (e.clientX - rect().left) / pxPerTick(rect()), px: (tick) => tick * pxPerTick(rect()) };
}
const views = {
  arrange: timelineView("arrange", (rect) => rect.width / totalTicks()),
  roll: timelineView("roll", rollScale),
  curves: timelineView("curve-lane", rollScale),
};

const nearHead = (view, e) => studio.playhead != null && Math.abs(e.clientX - view.rect().left - view.px(studio.playhead)) <= HEAD_GRAB_PX;
const onRuler = (view, e) => view === views.arrange && e.clientY - view.rect().top < RULER_H;
function tagAt(view, e) {
  if (view !== views.arrange) return null;
  const px = e.clientX - view.rect().left, py = e.clientY - view.rect().top;
  return tagMarks.find((m) => px >= m.x0 && px <= m.x1 && py >= m.y0 && py <= m.y1)?.tag ?? null;
}

function gestureAt(view, e) {
  if (nearHead(view, e)) return { kind: "head" };
  const tag = tagAt(view, e);
  if (tag) return { kind: "tag", tag };
  if (onRuler(view, e)) return { kind: "ruler" };
  if (view === views.arrange) return song.tracks.length ? { kind: "lane", from: laneAt(e) } : null;
  return { kind: "beat" };
}

let gesture = null; // {kind, view, ...} from press to release

for (const view of Object.values(views)) {
  const canvas = view.canvas;
  canvas.addEventListener("pointerdown", (e) => {
    if (!song?.occurrences.length || !barCount() || e.button !== 0) return;
    const started = gestureAt(view, e);
    if (!started) return;
    gesture = { ...started, view };
    canvas.setPointerCapture(e.pointerId);
    e.preventDefault();
    if (gesture.kind === "ruler") seekTo(snapLine(view.tick(e)));
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!song?.occurrences.length) return;
    if (gesture?.view !== view) {
      const hovered = gestureAt(view, e)?.kind;
      canvas.style.cursor = hovered === "head" || hovered === "ruler" ? "ew-resize" : "pointer";
      return;
    }
    if (gesture.kind === "head" || gesture.kind === "ruler") seekTo(snapLine(view.tick(e)));
    if (gesture.kind === "lane") {
      const here = laneAt(e);
      if (pending || here.bar !== gesture.from.bar || here.row !== gesture.from.row) {
        pending = boxFrom(gesture.from, here);
        drawArrange();
      }
    }
  });
  canvas.addEventListener("pointerup", (e) => {
    if (gesture?.view !== view) return;
    const done = gesture;
    gesture = null;
    if (done.kind === "tag") document.dispatchEvent(new CustomEvent("tag-picked", { detail: done.tag }));
    if (done.kind === "beat") {
      clearUnlessInside(null);
      seekTo(snapBeat(view.tick(e)));
    }
    if (done.kind === "lane" && pending) {
      const box = pending;
      pending = null;
      saveSelection(box);
    } else if (done.kind === "lane") {
      clearUnlessInside(done.from);
      select(song.tracks[done.from.row].track);
      seekTo(barStart(done.from.bar));
    }
  });
  canvas.addEventListener("pointercancel", () => {
    if (gesture?.view !== view) return;
    gesture = null;
    if (pending) {
      pending = null;
      drawArrange();
    }
  });
}

export function redrawPlayhead({ follow = false } = {}) {
  if (!song) return;
  drawArrange();
  drawRoll();
  syncTransport();
  if (studio.onPlayhead) studio.onPlayhead(studio.playhead ?? 0);
  if (follow && studio.playhead != null) keepInView(studio.playhead);
}

// --- keys --------------------------------------------------------------------
// Space plays and stops, Cmd/Ctrl+Z undoes (with Shift, redoes), Esc clears the
// selection. They act on the song unless a dialog is open or the person is
// typing in a field; a focused button or box does not also act on Space.

const typing = (e) => e.target.matches?.("textarea, select, input:not([type=checkbox], [type=radio], [type=button])");
const forSong = (e) => !document.querySelector("dialog[open]") && !typing(e);

document.addEventListener("keydown", (e) => {
  if (!forSong(e)) return;
  if (e.code === "Space") {
    e.preventDefault();
    if (!e.repeat) studio.togglePlay?.();
  } else if (e.key === "Escape") {
    if (selection) saveSelection(null);
  } else if (e.key.toLowerCase() === "z" && (e.metaKey || e.ctrlKey) && !e.altKey) {
    e.preventDefault();
    step(e.shiftKey ? "redo" : "undo");
  }
});
document.addEventListener("keyup", (e) => {
  if (e.code === "Space" && forSong(e)) e.preventDefault();
});

window.addEventListener("resize", () => song && render());

await poll(); // the first song, before the other parts of the studio start
setInterval(poll, 1000);
