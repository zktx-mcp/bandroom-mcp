// Playback: the song as the studio performs it, through SpessaSynth and the project's soundfonts.
//
// A track may name any soundfont under soundfonts/. The synthesizer holds several
// side by side: the server gives soundfonts other than the default one bank LSBs
// of their own, as far as it assigns them, and a performance holds the default
// one and each readable one the song names that has a bank LSB, sent with its
// presets moved there; the MIDI the studio plays selects that bank LSB on the
// track (see studio/server.py). The server decides the
// performance, the MIDI and the banks it is played with, and hands both over
// with the song, from the same read (song.playback); it is loaded with each
// song the studio reads.

import { MIDIControllers } from "spessasynth_core";
import { Sequencer, WorkletSynthesizer } from "spessasynth_lib";
import { bankBytes, fromBase64, redrawPlayhead, showError, studio } from "./app.js";
import { workletModule } from "./engine/engine.js";
import { SEQUENCER_START } from "./engine/sequencer.js";

const $ = (id) => document.getElementById(id);

let engine = null; // { ctx, synth, sequencer, performance }, set once it can play the song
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
// Each soundfont is held as one bank named "<path>@<its SHA-256>#<bank LSB>". The song is played with exactly the
// banks of its performance, in its order: the synthesizer picks a preset across every bank it holds, so a bank the
// performance does not name could change what plays. A sound tried in the picker loads its soundfont's bank too,
// until the song is loaded again.

let syncing = Promise.resolve(); // one change of banks at a time: two would load the same soundfont twice

function syncBanks(target, change) {
  syncing = syncing.catch(() => {}).then(() => change(target));
  return syncing;
}

// Load a bank unless the synthesizer holds it. False when the soundfont's content is not the one named: replaced since
// it was read.
async function addBank(target, bank) {
  const manager = target.synth.soundBankManager;
  if (manager.priorityOrder.includes(bank.id)) return true;
  const buffer = await bankBytes(bank, (name, share) => status(`loading ${name} ${Math.round(share * 100)}%`));
  if (buffer === null) return false;
  await manager.addSoundBank(buffer, bank.id);
  return true;
}

// Hold the banks of a performance, exactly and in its order.
async function holdBanks(target, banks) {
  for (const bank of banks) if (!(await addBank(target, bank))) return false;
  const manager = target.synth.soundBankManager;
  const named = banks.map((b) => b.id);
  for (const id of manager.priorityOrder) if (!named.includes(id)) await manager.deleteSoundBank(id);
  manager.priorityOrder = named;
  return true;
}

// A performance (song.playback) with its banks held: the MIDI to load. A soundfont replaced while it loads makes
// another performance, which the studio's next check of the song brings.
async function loadPerformance(target, played) {
  if (!(await syncBanks(target, (t) => holdBanks(t, played.banks))))
    throw { code: "SOUNDFONT_CHANGED", message: "A soundfont changed while the studio loaded it", hint: "The studio loads it again on its next check of the song." };
  // what the server found when it decided this performance (its missing and unassigned soundfonts), shown with it
  const { missing, unassigned } = played;
  showError(missing.length ? { code: "SOUNDFONT_MISSING", message: `Soundfont ${missing.join(", ")} was not in soundfonts/ or could not be read, so this performance holds no bank for it`, hint: "Put it back, or choose another sound for the track." } : null, "soundfont");
  showError(
    unassigned.length
      ? { code: "SOUNDFONT_UNASSIGNED", message: `Soundfont ${unassigned.join(", ")} was given no bank LSB in the studio, so this performance holds no bank for it`, hint: "Choose another sound for the track." }
      : null,
    "soundfont bank",
  );
  status(played.banks[0].name);
  return { binary: fromBase64(played.midi), fileName: "common.mid" };
}

// Hold the bank a sound tried in the picker is listed from, as the server named it ({id, soundfont, sha256, bank_lsb}).
// One at another bank LSB than 0 is loaded unless held; false when the soundfont's content is no longer the one listed.
// Nothing is loaded for the default soundfont's position (bank LSB 0), whose bank every performance holds, nor for a
// soundfont the studio gives no bank LSB (no id): its sound is sent as the studio's route sends it, at bank LSB 0.
// Neither checks which content the performance holds there.
const previewBank = (bank) => async (target) => {
  if (!bank.id || bank.bank_lsb === 0) return true;
  const held = await addBank(target, bank);
  status(target.performance.banks[0].name); // the loading line gives way to the song's soundfont again
  return held;
};

// The one decision whether the engine holds the performance the studio asks for (song.playback). Every path that
// loads, starts or resumes the song goes through it: Play, the preview and the reload on a song event. It loads the
// requested performance when the engine holds another one (a reload always loads it), and records the performance as
// held only once the sequencer has loaded its MIDI. When the studio has no performance to play, it stops the engine
// and refuses. True when it loaded.
async function holdRequested(target, { reload = false } = {}) {
  const played = studio.song.playback;
  if (played.unavailable) {
    target.performance = null;
    if (!target.sequencer.paused) {
      target.sequencer.pause();
      setButton(false);
    }
    throw played.unavailable;
  }
  if (!reload && target.performance?.performance === played.performance) return false;
  target.performance = null; // nothing is held as the requested performance until it has loaded
  await loadInto(target.sequencer, await loadPerformance(target, played));
  target.performance = played;
  applyMutes(target);
  return true;
}

// --- the engine -------------------------------------------------------------------

async function start() {
  status("starting sound…");
  const ctx = new AudioContext();
  try {
    await ctx.audioWorklet.addModule(await workletModule());
    const synth = new WorkletSynthesizer(ctx);
    const made = { ctx, synth, sequencer: null, performance: null };
    await synth.isReady;
    synth.connect(ctx.destination);
    made.sequencer = Object.assign(new Sequencer(synth), SEQUENCER_START);
    await holdRequested(made);
    engine = made;
  } catch (err) {
    ctx.close();
    throw err;
  }
}

// Play a few notes with a sound, to hear it before choosing it: on a channel the song does not use, or, when the
// song uses all of a MIDI file's channels (song.channels), on the next one (the synthesizer has more; the song's MIDI
// uses only those).
let previewOff = null;
function previewChannel() {
  const used = new Set(studio.song.tracks.map((t) => t.channel));
  for (let channel = studio.song.channels - 1; channel >= 0; channel--) if (!used.has(channel)) return channel;
  return studio.song.channels;
}
// The sound is sent by the numbers the server gives for it (``patch``: program, bank MSB and bank LSB on the studio's
// route) and as a drum kit or not.
studio.previewSound = async ({ source, patch, drums }) => {
  await ensureEngine();
  await holdRequested(engine);
  if (!(await syncBanks(engine, previewBank(source))))
    throw { code: "SOUNDFONT_CHANGED", message: `Soundfont ${source.soundfont} changed since its sounds were listed`, hint: "Open the sound picker again." };
  const { synth } = engine;
  if (previewOff) previewOff();
  const channel = previewChannel();
  while (synth.midiChannels.length <= channel) synth.addNewChannel();
  synth.midiChannels[channel].setDrums(!!drums);
  synth.controllerChange(channel, MIDIControllers.bankSelect, patch.bank);
  synth.controllerChange(channel, MIDIControllers.bankSelectLSB, patch.bank_lsb);
  synth.programChange(channel, patch.program);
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
function applyMutes(target = engine) {
  if (!target || !studio.song) return;
  const off = new Set(studio.song.tracks.filter((t) => studio.muted.has(t.id)).map((t) => t.channel));
  for (const t of studio.song.tracks) {
    if (t.channel == null) continue;
    target.synth.midiChannels[t.channel]?.setSystemParameter("isMuted", off.has(t.channel));
  }
}
studio.onMute = () => applyMutes();

async function reloadSong() {
  const { sequencer } = engine;
  const wasPlaying = !sequencer.paused;
  const tick = studio.playhead ?? toTick(sequencer.currentTime); // stay at the same position in the music, even if its tempo changed
  await holdRequested(engine, { reload: true }); // a song event reloads the song; what may play is the check's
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
  let loaded;
  try {
    await ensureEngine();
    loaded = await holdRequested(engine);
  } catch (err) {
    showError(err, "sound");
    return;
  }
  showError(null, "sound");
  const { sequencer } = engine;
  // A position picked before the song was loaded still counts.
  if ((first || loaded) && studio.playhead) sequencer.currentTime = toSeconds(studio.playhead);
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
