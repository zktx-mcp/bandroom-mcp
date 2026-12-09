// Playback: the server's MIDI through SpessaSynth and the project's soundfonts.
//
// A track may play from any soundfont under soundfonts/. The synthesizer holds
// them side by side: the server sends each one but the default with its presets
// moved to a bank LSB of its own, and the MIDI the studio plays selects that
// bank LSB on the track (see studio/server.py).

import { Sequencer, WorkletSynthesizer } from "spessasynth_lib";
import { redrawPlayhead, showError, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const PROCESSOR = "/static/vendor/spessasynth_lib/spessasynth_processor.min.js";

let engine = null; // { ctx, synth, sequencer }
let starting = null;
let frame = null;

// app.js loads the first song before this module runs; later changes arrive as events.
document.addEventListener("song", () => {
  if (engine) reloadSong().catch((err) => showError(err, "sound"));
});

// Seconds and ticks go through the song's tempo table (see app.js), so the playhead keeps time when the tempo changes.
const toTick = (seconds) => studio.toTick(seconds);
const toSeconds = (tick) => studio.toSeconds(tick);

function status(text) {
  $("sound").textContent = text;
}

// Fetch a soundfont (the default one without a name), moved to its bank LSB.
async function fetchSoundfont(soundfont = null, bankLsb = 0) {
  const query = soundfont ? `?soundfont=${encodeURIComponent(soundfont)}&bank_lsb=${bankLsb}` : "";
  const res = await fetch(`/api/soundfont${query}`);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw body.error || { code: "NO_SOUNDFONT", message: "Could not load the soundfont" };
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
  const res = await fetch("/api/playback.mid", { cache: "no-store" });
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
  engine = { ctx, synth, sequencer, loaded: new Map(), defaultName: font.name };
  await loadSongSoundfonts();
  await loadInto(sequencer, await songMidi());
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

// The soundfonts the song's tracks play from, each loaded once with the bank LSB the server gives it.
let soundfontList = null;
async function soundfontsByName(refresh = false) {
  if (!soundfontList || refresh) {
    const res = await fetch("/api/soundfonts", { cache: "no-store" });
    const data = await res.json();
    if (!res.ok) throw data.error;
    soundfontList = new Map(data.soundfonts.map((f) => [f.soundfont, f]));
  }
  return soundfontList;
}

// Load a soundfont other than the default one into the synthesizer, if it is not there yet. Returns its bank LSB.
async function useSoundfont(soundfont) {
  let found = (await soundfontsByName()).get(soundfont);
  if (!found) found = (await soundfontsByName(true)).get(soundfont); // added to the folder since
  if (!found) throw { code: "SOUNDFONT_MISSING", message: `No soundfont ${soundfont} in soundfonts/`, hint: "Put it back, or choose another sound for the track." };
  if (found.default || !found.bank_lsb) return 0;
  const id = `${soundfont}#${found.bank_lsb}`;
  if (!engine.loaded.has(id)) {
    const loading = fetchSoundfont(soundfont, found.bank_lsb).then((font) =>
      engine.synth.soundBankManager.addSoundBank(font.data, id, 0, false), // keep the song playing
    );
    engine.loaded.set(id, loading);
    try {
      await loading;
    } catch (err) {
      engine.loaded.delete(id);
      throw err;
    }
    status(engine.defaultName);
  }
  await engine.loaded.get(id);
  return found.bank_lsb;
}
studio.useSoundfont = async (soundfont) => {
  await ensureEngine();
  return soundfont ? useSoundfont(soundfont) : 0;
};

async function loadSongSoundfonts() {
  const wanted = new Set((studio.song?.tracks ?? []).flatMap((t) => t.soundfonts ?? []).filter(Boolean));
  for (const soundfont of wanted) {
    try {
      await useSoundfont(soundfont);
    } catch (err) {
      showError(err, "sound"); // the track plays from the default soundfont meanwhile
    }
  }
}

// Play a few notes with a sound, to hear it before choosing it: on a channel the song does not use, or, when the
// song uses all 16, on a 17th (the synthesizer has more than 16 channels; the song's MIDI uses only the first 16).
let previewOff = null;
function previewChannel() {
  const used = new Set((studio.song?.tracks ?? []).map((t) => t.channel));
  for (let channel = 15; channel >= 0; channel--) if (channel !== 9 && !used.has(channel)) return channel;
  return 16;
}
studio.previewSound = async ({ soundfont, program, bank, drums }) => {
  await ensureEngine();
  const lsb = soundfont ? await useSoundfont(soundfont) : 0;
  const { synth } = engine;
  if (previewOff) previewOff();
  const channel = previewChannel();
  while (synth.midiChannels.length <= channel) synth.addNewChannel();
  synth.midiChannels[channel].setDrums(!!drums);
  synth.controllerChange(channel, 0, drums ? 0 : (bank ?? 0));
  synth.controllerChange(channel, 32, lsb);
  synth.programChange(channel, program);
  const notes = drums ? [36, 42, 38, 42] : [60, 64, 67];
  notes.forEach((note, i) => setTimeout(() => synth.noteOn(channel, note, 100), drums ? i * 180 : 0));
  const stop = () => notes.forEach((note) => synth.noteOff(channel, note));
  const timer = setTimeout(stop, drums ? 900 : 1100);
  previewOff = () => {
    clearTimeout(timer);
    stop();
  };
};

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
  await loadSongSoundfonts();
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

// Start the sound engine if it is not running yet (it needs a click or key press first).
async function ensureEngine() {
  try {
    if (!engine) {
      starting ??= start();
      await starting;
    }
  } catch (err) {
    starting = null;
    status("no sound");
    throw err;
  }
  await engine.ctx.resume();
}

async function toggle() {
  if (!studio.song?.tracks.length) return;
  const first = !engine;
  try {
    await ensureEngine();
  } catch (err) {
    showError(err, "sound");
    return;
  }
  showError(null, "sound");
  const { sequencer } = engine;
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
