// Playback: the server's MIDI through SpessaSynth and the project's soundfonts.
//
// A track may play from any soundfont under soundfonts/. The synthesizer holds
// them side by side: the server sends each one but the default with its presets
// moved to a bank LSB of its own, and the MIDI the studio plays selects that
// bank LSB on the track (see studio/server.py). Which soundfont has which bank
// LSB follows the folder, so it is asked again before each MIDI the studio loads.

import { Sequencer, WorkletSynthesizer } from "spessasynth_lib";
import { api, apiError, redrawPlayhead, showError, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const PROCESSOR = "/static/vendor/spessasynth_lib/spessasynth_processor.min.js";

let engine = null; // { ctx, synth, sequencer, banks }, set once it can play the song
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

// Fetch a soundfont (the default one without a path) moved to its bank LSB, showing how far it has come.
async function fetchSoundfont(soundfont, bankLsb) {
  const res = await fetch(`/api/soundfont?bank_lsb=${bankLsb}${soundfont ? `&soundfont=${encodeURIComponent(soundfont)}` : ""}`);
  if (!res.ok) throw await apiError(res);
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
  return buffer.buffer;
}

async function songMidi() {
  const res = await fetch("/api/playback.mid", { cache: "no-store" });
  if (!res.ok) throw await apiError(res);
  return { binary: await res.arrayBuffer(), fileName: "common.mid" };
}

function loadInto(sequencer, midi) {
  return new Promise((resolve, reject) => {
    const settle = () => {
      sequencer.eventHandler.removeEvent("songChange", "bandroom-load");
      sequencer.eventHandler.removeEvent("midiError", "bandroom-load");
    };
    sequencer.eventHandler.addEvent("songChange", "bandroom-load", () => {
      settle();
      resolve();
    });
    sequencer.eventHandler.addEvent("midiError", "bandroom-load", (error) => {
      settle();
      reject({ code: "BAD_MIDI", message: `The synthesizer could not read the song's MIDI: ${error?.message ?? error}` });
    });
    sequencer.loadNewSongList([midi]);
  });
}

// --- soundfonts in the synthesizer ----------------------------------------------
// Each soundfont is held as one bank named "<path>#<bank LSB>". Before a MIDI is loaded the
// banks are brought in line with the folder as it is now: the default soundfont at bank LSB 0,
// each soundfont a track names (and one being previewed) at its own bank LSB. A bank whose
// soundfont is gone or has another bank LSB now is removed. A soundfont without a bank LSB of
// its own (past the 127th) plays from the default one, as the studio's MIDI selects it.

let syncing = Promise.resolve(); // one sync at a time: two would load the same soundfont twice

function syncBanks(target, extra = null) {
  syncing = syncing.catch(() => {}).then(() => alignBanks(target, extra));
  return syncing;
}

// Returns the bank LSB `extra` plays at, or null when it cannot be played.
async function alignBanks(target, extra) {
  const listed = (await api("/api/soundfonts")).soundfonts;
  const fallback = listed.find((f) => f.default);
  if (!fallback || fallback.error) {
    await fetchSoundfont(null, 0); // the server answers why the default soundfont cannot be played
    throw { code: "NO_SOUNDFONT", message: "The default soundfont cannot be played" };
  }
  const bank = (soundfont, lsb) => ({ id: `${soundfont}#${lsb}`, soundfont, lsb });
  const fallbackBank = bank(fallback.soundfont, 0);
  const playable = listed.filter((f) => !f.error);
  const bankOf = new Map(playable.map((f) => [f.soundfont, f.default || !f.bank_lsb ? fallbackBank : bank(f.soundfont, f.bank_lsb)]));
  const named = new Set((studio.song?.tracks ?? []).flatMap((t) => t.soundfonts ?? []).filter(Boolean));
  const missing = [...named].filter((f) => !bankOf.has(f));
  showError(missing.length ? { code: "SOUNDFONT_MISSING", message: `Soundfont ${missing.join(", ")} is not in soundfonts/ or cannot be read; those tracks play from the default one`, hint: "Put it back, or choose another sound for the track." } : null, "soundfont");
  const wanted = [fallback.soundfont, ...named, ...(extra ? [extra] : [])].filter((f) => bankOf.has(f));
  for (const soundfont of wanted) {
    const { id, soundfont: file, lsb } = bankOf.get(soundfont); // a soundfont without a bank LSB of its own is the default one's bank
    if (target.banks.has(id)) continue;
    await target.synth.soundBankManager.addSoundBank(await fetchSoundfont(file, lsb), id);
    target.banks.add(id);
  }
  const current = new Set([...bankOf.values()].map((b) => b.id));
  for (const id of target.banks) {
    if (current.has(id)) continue;
    await target.synth.soundBankManager.deleteSoundBank(id);
    target.banks.delete(id);
  }
  status(fallback.name);
  return bankOf.get(extra)?.lsb ?? null;
}

// --- the engine -------------------------------------------------------------------

async function start() {
  status("starting sound…");
  const ctx = new AudioContext();
  try {
    await ctx.audioWorklet.addModule(PROCESSOR);
    const synth = new WorkletSynthesizer(ctx);
    const made = { ctx, synth, sequencer: null, banks: new Set() };
    await syncBanks(made);
    await synth.isReady;
    synth.connect(ctx.destination);
    made.sequencer = new Sequencer(synth, { skipToFirstNoteOn: false });
    made.sequencer.loopCount = 0;
    await loadInto(made.sequencer, await songMidi());
    engine = made;
    applyMutes();
  } catch (err) {
    ctx.close();
    throw err;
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
  const lsb = await syncBanks(engine, soundfont);
  if (lsb == null) throw { code: "SOUNDFONT_MISSING", message: `No soundfont ${soundfont} in soundfonts/`, hint: "Choose another soundfont." };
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
  await syncBanks(engine);
  await loadInto(sequencer, await songMidi());
  applyMutes();
  sequencer.currentTime = Math.min(toSeconds(tick), sequencer.duration);
  if (wasPlaying) sequencer.play();
  else sequencer.pause();
  showError(null, "sound");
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
    status("no sound");
    throw err;
  } finally {
    starting = null;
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

studio.togglePlay = toggle;
$("play").addEventListener("click", toggle);
