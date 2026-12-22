// Playback: the song as the studio performs it (song.playback: the schedule of the standard MIDI file's messages and
// the banks it is played with, decided by the server from the same read as the picture), played by the studio's song
// processor (engine/worklet.js) through the one dispatcher the server's engine run uses too (engine/dispatcher.js).
// The page keeps no clock of its own: where the song is comes from the position the processor gives for its instance
// (the tick of the group it is at, or between groups its frame read through the time map of the performance it
// plays), held within the song shown. Before Play, the server's read is all that is shown.
//
// Each request (Play, Pause, a seek, a new performance) is a generation: the processor and this page act only on the
// newest one, so a request another one has followed changes nothing, whether it succeeds or fails. What the processor
// holds (banks, schedule) is its own: it says what a preparation lacks, and the page reads and sends just that. What
// plays is what the processor says plays: a performance is the one playing only once the processor answers that its
// instance plays.
// - Play resumes a paused song of the same performance where it is, when the processor said it can play on;
//   otherwise (another performance, a song that has ended or was moved while stopped, nothing prepared yet) a fresh
//   instance is prepared through the playhead and plays from there. Play at the song's end starts at its beginning.
// - Pause stops the song where it is; what the synthesizer decided stays for Play. Stopped while a fresh instance is
//   prepared, before it plays, the playhead stays where that preparation was asked for, and nothing waits there.
// - Stop works whatever the song has; Play needs a track.
// - A seek while playing prepares a fresh instance through the new position and plays on from there; while stopped it
//   only moves the playhead.
// - A new performance (a change to the song or to a soundfont it uses; a tag or a memo leaves it as it is) while
//   playing takes the position the old one reached, through the old time map, within the new song, and plays on from
//   there.
// - When the studio has no performance to play (song.playback.unavailable), nothing plays and the reason is shown.
// - Another project served stops everything of the one before, and nothing of it starts again (the "project" event).
//
// The sound picker's preview plays on another synthesizer (spessasynth_lib's), which holds the previewed soundfont
// alone, as it is, and plays nothing else.

import { MIDIControllers } from "spessasynth_core";
import { WorkletSynthesizer } from "spessasynth_lib";
import { bankBytes, inSong, offer, redrawPlayhead, secondsIn, showError, studio, tickIn } from "./app.js";
import { SONG_PROCESSOR, workletModule } from "./engine/engine.js";

const $ = (id) => document.getElementById(id);

// { ctx, node: the song processor's, preview: the preview's synthesizer }, once sound has started
let engine = null;
let starting = null;
let frame = null; // the animation frame that redraws the playhead while the song plays

// The transport: the newest request, and what the processor last said of it.
// - generation: the newest request's.
// - playing: whether it asks for the song to play.
// - state: "idle" (nothing waits at the playhead), "preparing" (an instance is being prepared, or asked to play on),
//   "playing", "pausing" (asked to stop), "paused" (an instance waits at the playhead) or "ended".
// - request: the playback data for an outstanding preparation, until activation, cancellation or failure.
// - wanted: the performance asked to play, from the moment it is asked: what a new read of the song is compared with.
// - active: the performance of the instance the processor last said plays or waits; null for none.
// - pausedAt: the unfinished cursor's acknowledged pause tick, before any clamp to the song on screen.
const transport = { generation: 0, playing: false, state: "idle", request: null, wanted: null, active: null, pausedAt: null };
// The time maps of the performances the processor can still give a position for (the active one and the one the
// newest preparation asks for), which its frames are read through.
const songs = new Map();

// Only the performances the processor can still answer for keep their time map.
function keepSongs() {
  for (const id of [...songs.keys()]) if (id !== transport.active && id !== transport.request?.performance) songs.delete(id);
}

// No instance can answer for the visible position. Release the request, including its schedule and time map.
function idle() {
  Object.assign(transport, { playing: false, state: "idle", active: null, pausedAt: null, request: null });
  keepSongs();
}

function status(text) {
  $("sound").textContent = text;
}

// Why Play cannot start the song shown now, or null when it can: the song shown cannot be worked on (app.js
// ``studio.readiness``: none read, another project served and its song not read, or the server not answering, which
// the soundfonts are read from), or it has no track. The one rule for the button and for Play by button or key
// (``toggle``).
const notPlayable = () => studio.readiness() ?? (studio.song.tracks.length ? null : "The song has no tracks to play.");

// The Play/Stop button: Stop while the song is asked to play (it stops whatever the song has); otherwise Play, shown
// off with why while the song shown cannot be played. Drawn with the transport (``shown``), with each song read, when
// the readiness changes, and at the start.
function setButton(playing) {
  $("play").textContent = playing ? "■ Stop" : "▶ Play";
  offer($("play"), playing ? null : notPlayable());
}

// The transport as the page shows it: the button, the sound line and the playhead.
function shown() {
  setButton(transport.playing);
  if (transport.state === "preparing") status("preparing…");
  else if (transport.state !== "idle") status(studio.song.playback.banks?.[0]?.name ?? "");
  redrawPlayhead({ follow: transport.playing });
  if (transport.playing && !frame) frame = requestAnimationFrame(follow);
}

function follow() {
  redrawPlayhead({ follow: true });
  frame = transport.playing ? requestAnimationFrame(follow) : null;
}

// A failure of the newest request: shown, and nothing is presented as playing.
function failed(error) {
  idle();
  showError(error, "sound");
  status("no sound");
  shown();
}

// The newest request cannot go on: the processor lets go of what it prepares or waits for, and the failure is shown.
// (Its answer to that pause finds no pause asked for, and changes nothing.)
function refused(generation, error) {
  engine.node.port.postMessage({ type: "pause", generation });
  failed(error);
}

// What the song processor says of a request. Only an answer to the newest request is taken; it names the performance
// of the instance it is about, and where that instance is.
function heard({ type, generation, performance, frame: at, tick, finished, banks, schedule, error }) {
  if (generation !== transport.generation) return; // another request followed: this answer changes nothing
  if (type === "failed") return failed(error);
  if (type === "need") return supply(generation, banks, schedule);
  if (type === "paused" && transport.state !== "pausing") return; // a pause the page asked for with a failure shown
  if (performance === undefined) {
    // stopped before a fresh instance played: the playhead stays where it was asked to be, and nothing waits there
    idle();
    return shown();
  }
  // A pause and a reload can arrive in either order. The cursor's position belongs to its performance.
  // Only its display is bounded by the current song.
  const position = tick ?? tickIn(songs.get(performance).timeMap, at / engine.ctx.sampleRate);
  studio.playhead = inSong(position);
  if (type === "position") return; // drawn with the next animation frame
  Object.assign(transport, { active: performance, pausedAt: type === "paused" && !finished ? position : null, request: null });
  if (type === "playing") showError(null, "sound");
  keepSongs();
  transport.state = { playing: "playing", paused: "paused", ended: "ended" }[type];
  if (type === "ended") transport.playing = false;
  shown();
}

// --- requests -----------------------------------------------------------------------------------------------------------

// Prepare a fresh instance of the performance the studio asks for (song.playback) through a tick, and play from there.
// What plays now goes silent at once. The processor says what it lacks for it (``supply``).
function prepareAt(tick) {
  const generation = ++transport.generation;
  const playback = studio.song.playback;
  Object.assign(transport, { playing: true, state: "preparing", wanted: playback.performance ?? null });
  studio.playhead = tick;
  shown();
  if (playback.unavailable) {
    // The song can change while this failure is still visible. Name the revision that refused playback.
    const error = playback.unavailable;
    return refused(generation, { ...error, message: `Playback failed for revision ${studio.song.revision}. ${error.message}` });
  }
  transport.request = playback;
  songs.set(playback.performance, { timeMap: studio.song.time_map });
  keepSongs();
  const banks = playback.banks.map(({ id, role, sha256 }) => ({ id, role, sha256 }));
  engine.node.port.postMessage({ type: "prepare", generation, performance: playback.performance, banks, target: { tick, seconds: secondsIn(studio.song.time_map, tick) } });
}

// What the processor lacks for the newest preparation: the banks it names, read and each checked against the content
// the performance names, and the performance's schedule. A bank that cannot be read, or whose content is no longer
// the one named, ends the request in the processor too.
async function supply(generation, ids, schedule) {
  const playback = transport.request;
  const add = {};
  try {
    for (const id of ids) {
      const bank = playback.banks.find((b) => b.id === id);
      const bytes = await bankBytes(bank, (name, share) => generation === transport.generation && status(`loading ${name} ${Math.round(share * 100)}%`));
      if (generation !== transport.generation) return; // another request followed: this one changes nothing more
      if (bytes === null)
        return refused(generation, { code: "SOUNDFONT_CHANGED", message: `Soundfont ${bank.soundfont} changed since the studio read the song`, hint: "The studio reads the song again on its next check." });
      add[id] = bytes;
    }
  } catch (err) {
    if (generation === transport.generation) refused(generation, err);
    return;
  }
  engine.node.port.postMessage({ type: "supply", generation, add, ...(schedule ? { schedule: playback.schedule } : {}) }, Object.values(add));
}

function play() {
  const at = studio.playhead ?? 0;
  // Undo can restore the same performance after a shorter song moved the playhead.
  if (transport.state === "paused" && transport.pausedAt === at && transport.active === studio.song.playback.performance) {
    const generation = ++transport.generation;
    Object.assign(transport, { playing: true, state: "preparing", wanted: transport.active });
    engine.node.port.postMessage({ type: "resume", generation });
    shown();
  } else prepareAt(at >= studio.song.total_ticks ? 0 : at);
}

function pause() {
  const generation = ++transport.generation;
  Object.assign(transport, { playing: false, state: "pausing" });
  engine.node.port.postMessage({ type: "pause", generation });
  shown();
}

// While something else is heard alone (``studio.holdPlay``), nothing starts the song: no Play, by button or key, and no
// Play that was waiting for sound to start when the hold began.
let held = false;

// Play is of the song shown while it can be played (``notPlayable``, which the button shows): while another project's
// song is being read, or the server does not answer, nothing starts. A Play waiting for sound to start does nothing
// once another project is served (app.js ``studio.projectsServed``), also when sound failed to start (the next Play tries again and says so).
async function toggle() {
  if (held) return;
  if (transport.playing) return pause(); // what plays or is being prepared stops, whatever the song has now
  if (notPlayable()) return; // Space: the button says why
  const asked = studio.projectsServed();
  try {
    await ensureEngine();
  } catch (err) {
    if (asked === studio.projectsServed()) showError(err, "sound");
    return;
  }
  if (held || asked !== studio.projectsServed()) return;
  play();
}

studio.onSeek = (tick) => {
  if (engine && transport.playing) return prepareAt(tick);
  // stopped: the playhead moves, and Play prepares from there; an answer to an earlier request no longer moves it
  ++transport.generation;
  idle();
  studio.playhead = tick;
  redrawPlayhead();
};

// app.js reads the first song before this module runs (or fails to: Play then waits off, ``notPlayable``); later songs
// arrive as events, with the playhead already held
// within the new song (app.js ``load``): where the old one reached. While the song is asked to play, only another
// performance than the one asked for is a request: the same one (a tag, a memo, or a change undone before the one it
// undid was ready) changes nothing here.
document.addEventListener("song", () => {
  if (engine && transport.playing && (studio.song.playback.performance ?? null) !== transport.wanted) prepareAt(studio.playhead ?? 0);
  setButton(transport.playing); // whether this song can be played: its tracks
});
document.addEventListener("readiness", () => setButton(transport.playing));

// Another project is served (app.js serving, from a status check or a song read, which tells this before its "song"
// event): a performance, track id or revision of the one before can be the same in it, so nothing of the one before
// plays on or carries over. The processor stops what it plays or prepares; every answer, bank read and position for an
// earlier request is let go (a new generation); nothing waits at the playhead; and a Play waiting for sound to start
// does nothing (``toggle``).
document.addEventListener("project", () => {
  const generation = ++transport.generation;
  engine?.node.port.postMessage({ type: "pause", generation });
  idle();
  showError(null, "sound"); // a failure said of the one before (its revision, its soundfont) is not this one's
  status("");
  shown();
});

// Track on/off for listening: the voices of the muted tracks' notes sound with no output, whatever part plays them.
// app.js calls this at every change of the set (``setMuted``), and the processor applies it to every instance it
// holds and makes.
studio.onMute = () => engine?.node.port.postMessage({ type: "mute", origins: [...studio.muted] });

studio.togglePlay = toggle;
// Something else is heard alone (the common audio outputs, listening.js): holding stops the song where it is, a
// preparation not yet playing included, and nothing starts it until the hold ends (``toggle``).
studio.holdPlay = (on) => {
  held = on;
  if (held && transport.playing) pause();
};
$("play").addEventListener("click", toggle);
setButton(transport.playing); // after the first status check and song read, or with why they did not give a song

// --- the engine -------------------------------------------------------------------------------------------------------

async function start() {
  const ctx = new AudioContext();
  try {
    await ctx.audioWorklet.addModule(await workletModule());
    const node = new AudioWorkletNode(ctx, SONG_PROCESSOR, { numberOfInputs: 0, outputChannelCount: [2] });
    node.connect(ctx.destination);
    const preview = new WorkletSynthesizer(ctx);
    await preview.isReady;
    preview.connect(ctx.destination);
    engine = { ctx, node, preview, changing: Promise.resolve() };
    node.port.onmessage = (e) => heard(e.data);
    node.onprocessorerror = () => {
      // the processor stopped: nothing plays on it any more, and the next Play starts sound again
      if (engine?.ctx !== ctx) return;
      engine = null;
      ctx.close();
      failed({ code: "ENGINE_FAILED", message: "The studio's synthesizer stopped" });
    };
    studio.onMute();
  } catch (err) {
    ctx.close();
    throw err;
  }
}

// Start sound if it is not running yet (it needs a click or key press first).
async function ensureEngine() {
  if (!engine) {
    starting ??= start().finally(() => { starting = null; });
    await starting;
  }
  const current = engine;
  await current.ctx.resume();
  if (current !== engine) throw new Error("The sound engine stopped.");
  return current;
}

// --- the preview ------------------------------------------------------------------------------------------------------
// Bank operations on one preview synth are serialized. Aborting a pick prevents
// every later action of that pick, including delayed strikes and status changes.
const PREVIEW_CHANNEL = 0;
// The sound is sent by the numbers the server gives for it (``patch``: program, bank MSB and bank LSB, as the file
// sends them) and as a drum kit or not.
studio.previewSound = async ({ source, patch, drums }, signal, progress) => {
  const current = await ensureEngine();
  const synth = current.preview;
  const live = () => !signal.aborted && engine === current;
  if (!live()) return;
  const manager = synth.soundBankManager;
  const change = async () => {
    if (!live()) return;
    if (!manager.priorityOrder.includes(source.id)) {
      const bytes = await bankBytes(source, (name, share) => live() && progress(`Loading ${name} ${Math.round(share * 100)}%`), signal);
      if (!live()) return;
      if (bytes === null) throw new Error(`${source.soundfont} changed after listing. Reopen the picker for its current sounds.`);
      await manager.addSoundBank(bytes, source.id);
    }
    for (const id of manager.priorityOrder) {
      if (!live()) return;
      if (id !== source.id) await manager.deleteSoundBank(id);
    }
  };
  const ready = current.changing.then(change);
  current.changing = ready.catch(() => {});
  await ready;
  if (!live()) return;
  const channel = PREVIEW_CHANNEL;
  synth.midiChannels[channel].setDrums(!!drums);
  synth.controllerChange(channel, MIDIControllers.bankSelect, patch.bank);
  synth.controllerChange(channel, MIDIControllers.bankSelectLSB, patch.bank_lsb);
  synth.programChange(channel, patch.program);
  const notes = drums ? [36, 42, 38, 42] : [60, 64, 67];
  const timers = notes.map((note, i) =>
    setTimeout(() => { if (live()) synth.noteOn(channel, note, 100); }, drums ? i * 180 : 0));
  timers.push(setTimeout(() => {
    if (live()) notes.forEach((note) => synth.noteOff(channel, note));
  }, drums ? 900 : 1100));
  signal.addEventListener("abort", () => {
    timers.forEach(clearTimeout);
    if (engine === current) synth.stopAll(true);
  }, { once: true });
};
