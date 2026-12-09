// Playback: the server's MIDI through SpessaSynth and the local soundfont.

import { Sequencer, WorkletSynthesizer } from "spessasynth_lib";
import { redrawPlayhead, showError, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const PROCESSOR = "/static/vendor/spessasynth_lib/spessasynth_processor.min.js";

let engine = null; // { ctx, synth, sequencer }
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

function loadInto(sequencer, midi) {
  return new Promise((resolve) => {
    sequencer.eventHandler.addEvent("songChange", "bandroom-load", () => {
      sequencer.eventHandler.removeEvent("songChange", "bandroom-load");
      resolve();
    });
    sequencer.loadNewSongList([midi]);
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
  const sequencer = new Sequencer(synth, { skipToFirstNoteOn: false });
  sequencer.loopCount = 0;
  await loadInto(sequencer, await songMidi());
  engine = { ctx, synth, sequencer };
  studio.engine = engine; // the running sound engine
  // What each channel is set to play right now: program, bank and the sound's name in the soundfont.
  studio.playing = () =>
    engine.synth.midiChannels.map((c, channel) => {
      const p = c._patch || {};
      return { channel, program: p.program, bank: p.bankMSB, bank_lsb: p.bankLSB, name: p.name, drums: !!p.isDrum };
    });
  applyMutes();
  status(font.name);
}

// Track on/off for listening: mute the track's MIDI channel in the synthesizer.
function applyMutes() {
  if (!engine || !studio.song) return;
  const off = new Set(studio.song.tracks.filter((t) => studio.muted.has(t.track)).map((t) => t.channel));
  for (const t of studio.song.tracks) {
    if (t.channel == null) continue;
    engine.synth.midiChannels[t.channel]?.setSystemParameter("isMuted", off.has(t.channel));
  }
}
studio.onMute = applyMutes;

async function reloadSong() {
  const { sequencer } = engine;
  const wasPlaying = !sequencer.paused;
  const tick = studio.playhead ?? toTick(sequencer.currentTime); // stay at the same place in the music, even if its tempo changed
  await loadInto(sequencer, await songMidi());
  applyMutes();
  sequencer.currentTime = Math.min(toSeconds(tick), sequencer.duration);
  if (wasPlaying) sequencer.play();
  else sequencer.pause();
}

// The sequencer takes a moment to act on a seek, and its clocks still report
// the old position meanwhile. For that moment the studio goes by where the
// person just put the playhead.
const SEEK_SETTLE_MS = 250;
let lastSeek = null; // { tick, at }

function tickLoop() {
  const { sequencer } = engine;
  const settling = lastSeek && performance.now() - lastSeek.at < SEEK_SETTLE_MS;
  if (settling) {
    const moved = sequencer.paused ? 0 : (performance.now() - lastSeek.at) / 1000;
    studio.playhead = toTick(toSeconds(lastSeek.tick) + moved);
  } else {
    studio.playhead = toTick(sequencer.paused ? sequencer.currentTime : sequencer.currentHighResolutionTime);
  }
  redrawPlayhead({ follow: true });
  if (sequencer.paused) {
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
  const { ctx, sequencer } = engine;
  await ctx.resume();
  // A position picked before the sound engine existed still counts.
  if (first && studio.playhead) sequencer.currentTime = toSeconds(studio.playhead);
  if (sequencer.paused) {
    if (sequencer.currentTime >= sequencer.duration - 0.05) sequencer.currentTime = 0;
    sequencer.play();
    setButton(true);
    if (!frame) frame = requestAnimationFrame(tickLoop);
  } else {
    sequencer.pause();
    setButton(false);
  }
}

studio.onSeek = (tick) => {
  studio.playhead = tick;
  lastSeek = { tick, at: performance.now() };
  if (engine) engine.sequencer.currentTime = toSeconds(tick);
  redrawPlayhead();
};

$("play").addEventListener("click", toggle);
document.addEventListener("keydown", (e) => {
  if (e.code === "Space" && e.target === document.body) {
    e.preventDefault();
    toggle();
  }
});
