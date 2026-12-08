// Playback: the server's MIDI through SpessaSynth and the local soundfont.

import { Sequencer, WorkletSynthesizer } from "spessasynth_lib";
import { redrawPlayhead, showError, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const PROCESSOR = "/static/vendor/spessasynth_lib/spessasynth_processor.min.js";

let engine = null; // { ctx, synth, seq }
let starting = null;
let frame = null;

// app.js loads the first song before this module runs; later changes arrive as events.
document.addEventListener("song", () => {
  if (engine) reloadSong();
});

// Seconds and ticks go through the song's tempo table (see app.js), so the playhead keeps time when the tempo changes.
const toTick = (seconds) => studio.toTick(seconds);
const toSeconds = (tick) => studio.toSeconds(tick);

function status(text) {
  $("sound").textContent = text;
}

async function fetchSoundfont() {
  const res = await fetch("/api/soundfont");
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw body.error || { code: "NO_SOUNDFONT", message: "Could not load the soundfont" };
  }
  const total = Number(res.headers.get("Content-Length")) || 0;
  const name = res.headers.get("X-Soundfont-Name") || "soundfont";
  const reader = res.body.getReader();
  const chunks = [];
  let loaded = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    loaded += value.length;
    if (total) status(`loading ${name} ${Math.round((loaded / total) * 100)}%`);
  }
  const buffer = new Uint8Array(loaded);
  let offset = 0;
  for (const chunk of chunks) {
    buffer.set(chunk, offset);
    offset += chunk.length;
  }
  return { data: buffer.buffer, name };
}

async function songMidi() {
  const res = await fetch("/api/song.mid", { cache: "no-store" });
  if (!res.ok) throw (await res.json()).error;
  return { binary: await res.arrayBuffer(), fileName: "common.mid" };
}

function loadInto(seq, midi) {
  return new Promise((resolve) => {
    seq.eventHandler.addEvent("songChange", "bandroom-load", () => {
      seq.eventHandler.removeEvent("songChange", "bandroom-load");
      resolve();
    });
    seq.loadNewSongList([midi]);
  });
}

async function start() {
  status("starting sound…");
  const ctx = new AudioContext();
  await ctx.audioWorklet.addModule(PROCESSOR);
  const font = await fetchSoundfont();
  const synth = new WorkletSynthesizer(ctx);
  await synth.soundBankManager.addSoundBank(font.data, "main");
  await synth.isReady;
  synth.connect(ctx.destination);
  const seq = new Sequencer(synth, { skipToFirstNoteOn: false });
  seq.loopCount = 0;
  await loadInto(seq, await songMidi());
  engine = { ctx, synth, seq };
  studio.engine = engine; // the running sound engine: what each channel plays can be read from it
  applyMutes();
  status(font.name);
}

// Track on/off for listening: mute the track's MIDI channel in the synthesizer.
function applyMutes() {
  if (!engine || !studio.song) return;
  const off = new Set(studio.song.tracks.filter((t) => studio.muted.has(t.id)).map((t) => t.channel));
  for (const t of studio.song.tracks) {
    if (t.channel == null) continue;
    engine.synth.midiChannels[t.channel]?.setSystemParameter("isMuted", off.has(t.channel));
  }
}
studio.onMute = applyMutes;

async function reloadSong() {
  const { seq } = engine;
  const wasPlaying = !seq.paused;
  const tick = studio.playhead ?? toTick(seq.currentTime); // stay at the same place in the music, even if its tempo changed
  await loadInto(seq, await songMidi());
  applyMutes();
  seq.currentTime = Math.min(toSeconds(tick), seq.duration);
  if (wasPlaying) seq.play();
  else seq.pause();
}

// The sequencer takes a moment to act on a seek, and its clocks still report
// the old position meanwhile. For that moment the screen goes by where the
// person just put the playhead.
const SEEK_SETTLE_MS = 250;
let lastSeek = null; // { tick, at }

function tickLoop() {
  const { seq } = engine;
  const settling = lastSeek && performance.now() - lastSeek.at < SEEK_SETTLE_MS;
  if (settling) {
    const moved = seq.paused ? 0 : (performance.now() - lastSeek.at) / 1000;
    studio.playhead = toTick(toSeconds(lastSeek.tick) + moved);
  } else {
    studio.playhead = toTick(seq.paused ? seq.currentTime : seq.currentHighResolutionTime);
  }
  redrawPlayhead({ follow: true });
  if (seq.paused) {
    frame = null;
    setButton(false);
    return;
  }
  frame = requestAnimationFrame(tickLoop);
}

function setButton(playing) {
  $("play").textContent = playing ? "■ Stop" : "▶ Play";
}

async function toggle() {
  if (!studio.song?.tracks.length) return;
  const first = !engine;
  try {
    if (!engine) {
      starting ??= start();
      await starting;
    }
  } catch (err) {
    starting = null;
    status("no sound");
    showError(err, "sound");
    return;
  }
  showError(null, "sound");
  const { ctx, seq } = engine;
  await ctx.resume();
  // A position picked before the sound engine existed still counts.
  if (first && studio.playhead) seq.currentTime = toSeconds(studio.playhead);
  if (seq.paused) {
    if (seq.currentTime >= seq.duration - 0.05) seq.currentTime = 0;
    seq.play();
    setButton(true);
    if (!frame) frame = requestAnimationFrame(tickLoop);
  } else {
    seq.pause();
    setButton(false);
  }
}

studio.onSeek = (tick) => {
  studio.playhead = tick;
  lastSeek = { tick, at: performance.now() };
  if (engine) engine.seq.currentTime = toSeconds(tick);
  redrawPlayhead();
};

$("play").addEventListener("click", toggle);
document.addEventListener("keydown", (e) => {
  if (e.code === "Space" && e.target === document.body) {
    e.preventDefault();
    toggle();
  }
});
