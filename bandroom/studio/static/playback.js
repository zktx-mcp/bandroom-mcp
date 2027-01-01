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
// - A seek while playing prepares a fresh instance through the new position and plays on from there; while stopped, or
//   when the song may not start there (below: what plays stops), it only moves the playhead.
// - A new performance (a change to the song or to a soundfont it uses; a tag or a memo leaves it as it is) while
//   playing takes the position the old one reached, through the old time map, within the new song, and plays on from
//   there.
// - When the studio has no performance to play (song.playback.unavailable), nothing plays and the reason is shown.
// - Another project served stops everything of the one before, and nothing of it starts again (the "project" event).
// - The sung lines are part of what a request asks to play: the render each vocal track switched on in the song shown
//   keeps (song.vocals ``current``, whole, by the id the work keeps it under, with the track's mix; whatever changed
//   since it was rendered), and no other (``sungOf``), every sample of them given to the processor before that instance
//   plays (``supply``). The render of a track switched off is no part of it, whether or not it can be read, and a new one
//   changes nothing that plays. The song starts (Play, a resume, a seek while playing, a new performance or other sung
//   lines while playing) only if every vocal track switched on has a render: decided before anything is sent to the
//   processor for it and before the playhead moves for it, and again with every song read while an instance is prepared
//   (``admitted``). Otherwise nothing starts, what played or was being prepared stops, and the person chooses first
//   (singing.js ``studio.beforePlay``).
//   Another set of lines is another request, as another performance is: playing, it prepares a fresh instance where the
//   song is; paused, Play does not resume the instance prepared with the lines before. But the instance playing or
//   waiting takes on what needs no preparation where it is (``adopt``), whoever changed it: other sung lines whose
//   samples it holds or the page has read already (a vocal track switched off, or on, or its mix: vocals.js
//   reads every render the song keeps, for its waveform), and an instrument track's mix (``mixOnly``: its levels where
//   the song lays them, a send set or no longer set), unless the song sends system exclusive given as bytes
//   (``studio.mixesLive``; then that is another preparation). The mix the person is moving is heard at once
//   (``studio.previewMix``) until it ends, a track's level only while its mix can be set so; it is not moved while an
//   instance is prepared (mix.js ``begin``). An instrument track switched off or on is silenced or heard on every
//   instance (``tellMutes``). No track is switched while an instance is prepared, nor a vocal track on while the song
//   plays and its render is not read (app.js ``muteWhy``); while the song shown cannot say what is switched off, Play
//   waits. Another sound for a track is not applied while the song is asked to play (sounds.js).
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
// - request: the playback data for an outstanding preparation or adoption, until activation, cancellation or failure.
// - wanted: the performance asked to play, from the moment it is asked: what a new read of the song is compared with.
// - active: the performance of the instance the processor last said plays or waits; null for none. activePlayback:
//   its playback data, which a new read is compared with to be adopted (``mixOnly``).
// - pausedAt: the unfinished cursor's acknowledged pause tick, before any clamp to the song on screen.
// - sung: the sung lines of the outstanding request ({lines, key}, and for a preparation the project they are read of);
//   wantedSung and activeSung: the key of the lines asked to play, and of the lines of the instance that plays or waits,
//   as wanted and active are of the performance.
const transport = { generation: 0, playing: false, state: "idle", request: null, wanted: null, active: null, activePlayback: null, pausedAt: null, sung: null, wantedSung: null, activeSung: null };

// The sung lines of the song shown, as a request names them to the processor, and their key: the render each vocal track
// switched on keeps, whole, with its vocal track's id (what a mute and a mix preview name it by).
const sungOf = (song) => {
  const lines = (song.vocals ?? []).filter((v) => v.current && !studio.muted.has(v.id)).map(({ id: track, current, mix }) => ({
    id: current.id, track, seconds: current.seconds, rate: current.rate, samples: current.samples,
    sha256: current.sha256, mix,
  }));
  return { lines, key: JSON.stringify(lines) };
};
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// The time maps of the performances the processor can still give a position for (the active one and the one the
// newest preparation asks for), which its frames are read through.
const songs = new Map();

// Only the performances the processor can still answer for keep their time map.
function keepSongs() {
  for (const id of [...songs.keys()]) if (id !== transport.active && id !== transport.request?.performance) songs.delete(id);
}

// No instance can answer for the visible position. Release the request, including its schedule and time map.
function idle() {
  Object.assign(transport, { playing: false, state: "idle", active: null, activePlayback: null, pausedAt: null, request: null, sung: null, activeSung: null });
  keepSongs();
}

function status(text, progress = "") {
  $("sound").textContent = text;
  $("sound").dataset.progress = progress;
}

// Why Play cannot start the song shown now, or null when it can: the song shown cannot be worked on (app.js
// ``studio.readiness``: none read, another project served and its song not read, or no status checked of the server
// the soundfonts are read from), it has no track of either kind (``studio.lanes``), or what is switched off in it is not
// known (a muted track would otherwise be heard). The one rule for the button and for Play by button or key (``toggle``).
const notPlayable = () =>
  studio.readiness()
  ?? (!studio.lanes().length ? "The song has no tracks to play."
    : !studio.mutesKnown ? "What is switched off cannot be read now, so the song is not played. The studio reads it again on its next check."
    : null);

// The Play/Stop button: Stop while the song is asked to play (it stops whatever the song has); otherwise Play, shown
// off with why while the song shown cannot be played. Drawn with the transport (``shown``), with each song read, when
// the readiness changes, and at the start.
function setButton(playing) {
  $("play").textContent = playing ? "■ Stop" : "▶ Play";
  offer($("play"), playing ? null : notPlayable());
}

// What the transport does, for the controls that wait for it (app.js mutes, sounds.js Use): "preparing" while an
// instance is prepared to play, "playing" while the song is otherwise asked to play, or null.
studio.playState = () => (transport.state === "preparing" ? "preparing" : transport.playing ? "playing" : null);

const preparing = () => status("Preparing playback…", "Prep…");

// The transport as the page shows it: the button, the sound line and the playhead; told (a "transport" event) to the
// controls that wait for it.
function shown() {
  setButton(transport.playing);
  if (transport.state === "preparing") preparing();
  else if (transport.state !== "idle") status(studio.song.playback.banks?.[0]?.name ?? "");
  redrawPlayhead({ follow: transport.playing });
  if (transport.playing && !frame) frame = requestAnimationFrame(follow);
  document.dispatchEvent(new CustomEvent("transport"));
}

function follow() {
  redrawPlayhead({ follow: transport.playing });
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
function heard({ type, generation, performance, frame: at, tick, finished, banks, schedule, vocals, error }) {
  if (generation !== transport.generation) return; // another request followed: this answer changes nothing
  if (type === "failed") return failed(error);
  if (type === "need") return supply(generation, banks, schedule, vocals ?? []);
  // a pause the page asked for with a failure shown; a paused instance's answer to its adoption is taken
  if (type === "paused" && transport.state !== "pausing" && !transport.request) return;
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
  // a preparation that took its place, or an adoption, brings its playback and lines; a resumed or paused instance keeps
  // the ones it has
  const activeSung = transport.request ? transport.sung?.key ?? null : transport.activeSung;
  const activePlayback = transport.request ?? transport.activePlayback;
  Object.assign(transport, { active: performance, activePlayback, pausedAt: type === "paused" && !finished ? position : null, request: null, sung: null, activeSung });
  if (type === "playing") showError(null, "sound");
  keepSongs();
  transport.state = { playing: "playing", paused: "paused", ended: "ended" }[type];
  if (type === "ended") transport.playing = false;
  shown();
}

// --- requests -----------------------------------------------------------------------------------------------------------

// Prepare a fresh instance of the performance the studio asks for (song.playback) through a tick, and play from there,
// once the song shown may start (``admitted``). What plays now goes silent at once. The processor says what it lacks
// for it (``supply``).
function prepareAt(tick) {
  const generation = ++transport.generation;
  const playback = studio.song.playback;
  const sung = sungOf(studio.song);
  Object.assign(transport, { playing: true, state: "preparing", wanted: playback.performance ?? null, wantedSung: sung.key });
  studio.playhead = tick;
  shown();
  Object.assign(transport, { request: playback, sung: { ...sung, project: studio.song.project } });
  songs.set(playback.performance, { timeMap: studio.song.time_map });
  keepSongs();
  const banks = playback.banks.map(({ id, role, sha256, bank_offset }) => ({ id, role, sha256, bank_offset }));
  const vocals = sung.lines; // each with the content (sha256) the processor holds its samples by
  engine.node.port.postMessage({ type: "prepare", generation, performance: playback.performance, banks, vocals, target: { tick, seconds: secondsIn(studio.song.time_map, tick) } });
}

// What the processor lacks for the newest preparation: the banks it names, read and each checked against the content
// the performance names, the performance's schedule, and the samples of the sung lines it names (vocals.js, each
// checked against the SHA-256 its line names). A bank or line that cannot be read, or whose content is no longer the
// one named, ends the request in the processor too. The samples are copied to the processor, not handed over: the
// page keeps them for the waveform and the next request.
async function supply(generation, ids, schedule, vocalIds) {
  const playback = transport.request;
  const sung = transport.sung;
  const add = {};
  const vocals = {};
  try {
    for (const id of ids) {
      const bank = playback.banks.find((b) => b.id === id);
      const bytes = await bankBytes(bank, (name, share) => {
        const percent = `${Math.round(share * 100)}%`;
        if (generation === transport.generation) status(`Loading ${name} · ${percent}`, percent);
      });
      if (generation !== transport.generation) return; // another request followed: this one changes nothing more
      if (bytes === null)
        return refused(generation, { code: "SOUNDFONT_CHANGED", message: `Soundfont ${bank.soundfont} changed since the studio read the song`, hint: "The studio reads the song again on its next check." });
      add[id] = bytes;
    }
    for (const id of vocalIds) {
      status("Loading sung lines…", "Voice");
      vocals[id] = await studio.vocalSamples(sung.project, sung.lines.find((v) => String(v.id) === id));
      if (generation !== transport.generation) return;
    }
  } catch (err) {
    if (generation === transport.generation) refused(generation, err);
    return;
  }
  preparing(); // the last download finished, but the processor has not started playing yet
  engine.node.port.postMessage({ type: "supply", generation, add, vocals, ...(schedule ? { schedule: playback.schedule } : {}) }, Object.values(add));
}

// Whether a read of the song (its playback) changes only the mix of the performance an instance holds: the same banks,
// the same channels and synthesizer settings (given to an instance only as it is made), and the same messages but the
// ones the build marks as mix levels (``mix``: their values, and a send set or no longer set), at the same groups, with
// the same items beside them and the same setups of the tracks at the same places among the unmarked messages, and the
// same end, which can be past every message.
function mixOnly(held, playback) {
  if (!held?.schedule || !playback.schedule) return false;
  const banks = (p) => p.banks.map(({ id, role, sha256, bank_offset }) => ({ id, role, sha256, bank_offset }));
  const unmarked = ({ schedule: { messages } }) => messages.filter((m) => !m.mix);
  const groups = ({ schedule: { messages } }) => [...new Set(messages.map((m) => m.tick))];
  const placed = ({ schedule: { messages } }, items) => {
    let place = 0; // the unmarked messages before the message of index `at`
    let at = 0;
    return items.map(({ before, ...item }) => {
      for (; at < before; at++) if (!messages[at].mix) place++;
      return { ...item, place };
    });
  };
  return same(banks(held), banks(playback)) && ["channels", "synthesizer", "end"].every((name) => same(held.schedule[name], playback.schedule[name]))
    && same(groups(held), groups(playback)) && same(unmarked(held), unmarked(playback))
    && ["beside", "setups"].every((name) => same(placed(held, held.schedule[name]), placed(playback, playback.schedule[name])));
}

// Whether a track's mix can be set on the instance that plays or waits where it is, in the song shown: the song sends
// no system exclusive message given as its bytes (song.exclusive_data). Then each part receives the channel of its own
// number, the part the processor sets a track's level on, and only channel messages and resets decide a part's
// controllers, which the processor follows (worklet.js ``mixPlaces``, ``levelOf``). Otherwise what those bytes did to
// the parts, at the moment the synthesizer took them, is the synthesizer's alone: a track's level is heard only once
// it is saved, from a fresh preparation where the song is (``adoptable``), and the levels moved are not previewed
// (``studio.previewMix``); a sung line's are, as they reach no part.
studio.mixesLive = () => studio.song != null && !studio.song.exclusive_data;

// The contents of these sung lines that the instance that plays or waits does not hold.
function lacking(lines) {
  const held = new Set(JSON.parse(transport.activeSung).map(({ sha256 }) => sha256));
  return lines.map(({ sha256 }) => sha256).filter((sha256) => !held.has(sha256));
}

// Whether the instance that plays, or waits paused before the song's end, with no request outstanding, takes on the song
// shown where it is (``adopt``): it plays that performance, or one that differs only in its mix (``mixOnly``) where a
// track's mix can be set where it is (``studio.mixesLive``); and the samples of every sung line it lacks are read. Sung
// lines need no preparation: they are mixed into the instance's frames, and sent to its effects, by their time from
// there on, whatever the engine holds; what its effects already sound of the lines before goes on.
const adoptable = () =>
  !transport.request && (transport.state === "playing" || (transport.state === "paused" && transport.pausedAt !== null))
  && (transport.active === studio.song.playback.performance || (studio.mixesLive() && mixOnly(transport.activePlayback, studio.song.playback)))
  && lacking(sungOf(studio.song).lines).every(studio.vocalRead);

// The instance that plays or waits takes on the song shown where it is: it plays on or waits with that song's sung
// lines, and with every level as a new schedule holds it there, and answers as it plays or waits. The samples it lacks
// are copied here and handed over, so the audio thread, which may be playing, copies none.
function adopt() {
  const generation = ++transport.generation;
  const playback = studio.song.playback;
  const { performance, schedule } = playback;
  const sung = sungOf(studio.song);
  const add = Object.fromEntries(lacking(sung.lines).map((sha256) => [sha256, studio.vocalRead(sha256).slice()]));
  const changed = performance === transport.active ? {} : { schedule };
  Object.assign(transport, { wanted: performance, wantedSung: sung.key, request: playback, sung });
  songs.set(performance, { timeMap: studio.song.time_map });
  engine.node.port.postMessage({ type: "adopt", generation, from: transport.active, performance, vocals: sung.lines, add, ...changed },
                               Object.values(add).map(({ buffer }) => buffer));
}

// The mix the person is moving (mix.js), heard at once on the instance that plays or waits (none moves while one is
// prepared, and one moving ends before a preparation is asked for: mix.js ``begin`` and its "transport" listener): {tracks: {instrument track id: {controller: level}}, vocals: {vocal track id: {level's name: level}}}, each time every level it
// moves. Each level replaces its track's mix level where the song holds it (worklet.js ``levelOf``); what it no
// longer names goes back to what the song holds there. Ended (``studio.endMix``) once the person lets go, after the
// write and its read, so the saved song (``adopt``), or the song as it is when nothing was saved, takes over. A track's
// levels are previewed only where its mix can be set where the song is (``studio.mixesLive``).
studio.previewMix = ({ tracks = {}, vocals = {} }) =>
  engine?.node.port.postMessage({ type: "mix", tracks: studio.mixesLive() ? tracks : {}, vocals });
studio.endMix = () => studio.previewMix({});

function play() {
  if (!admitted()) return; // nothing is sent, and the playhead stays where it is (at the song's end too)
  studio.followOnPlay();
  const at = studio.playhead ?? 0;
  // A later change can bring back the same performance after a shorter song moved the playhead; the instance waiting
  // plays on only with the sung lines of the song shown.
  if (transport.state === "paused" && transport.pausedAt === at && transport.active === studio.song.playback.performance
      && transport.activeSung === sungOf(studio.song).key) {
    const generation = ++transport.generation;
    Object.assign(transport, { playing: true, state: "preparing", wanted: transport.active, wantedSung: transport.activeSung });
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

// Play is of the song shown while it can be played (``notPlayable``, which the button shows): while another project's
// song is being read, or the server's status cannot be checked, nothing starts. A Play waiting for sound to start does nothing
// once another project is served (app.js ``studio.projectsServed``), also when sound failed to start (the next Play tries again and says so).
async function toggle() {
  if (transport.playing) return pause(); // what plays or is being prepared stops, whatever the song has now
  if (notPlayable()) return; // Space: the button says why
  const asked = studio.projectsServed();
  try {
    await ensureEngine();
  } catch (err) {
    if (asked === studio.projectsServed()) showError(err, "sound");
    return;
  }
  if (asked !== studio.projectsServed() || notPlayable()) return; // as it is now, not as when Play was pressed
  play();
}

// The one rule for starting the song shown, whoever asks (Play, a resume, a seek while playing, a new performance or
// other sung lines while playing), and again with every song read while an instance is prepared to play: decided
// before anything is sent to the processor for it and before the playhead moves for it. It starts only when the
// studio has a performance to play (otherwise the request is refused and the reason shown) and every vocal track
// switched on has a render: otherwise the person chooses first, to switch those tracks off or render them, and
// Play is asked again as the song is then (singing.js ``studio.beforePlay``; closing the choice plays nothing). What
// plays or is being prepared stops, as Stop stops it. While the song plays, every song read the studio has no performance
// to play for is refused here too, under the performance that plays as well (a track whose soundfont is missing, switched
// on); the renders are not asked about again for a read that needs no new preparation.
function admitted() {
  const { unavailable } = studio.song.playback;
  if (unavailable) {
    // The song can change while this failure is still visible. Name the revision that refused playback.
    refused(++transport.generation, { ...unavailable, message: `Playback failed for revision ${studio.song.revision}. ${unavailable.message}` });
    return false;
  }
  if (!studio.beforePlay(toggle)) return true;
  if (transport.playing) pause();
  return false;
}

studio.onSeek = (tick) => {
  if (engine && transport.playing && admitted()) return prepareAt(tick);
  // stopped (or stopped now, as the song may not start there): the playhead moves, and Play prepares from there; an
  // answer to an earlier request no longer moves it
  ++transport.generation;
  idle();
  studio.playhead = tick;
  redrawPlayhead();
};

// app.js reads the first song before this module runs (or fails to: Play then waits off, ``notPlayable``); later songs
// arrive as events, with the playhead already held
// within the new song (app.js ``load``): where the old one reached; its mutes are taken before (``adoptMutes``). A song
// the studio has no performance to play for is refused first (``admitted``), and nothing of it is taken on. Otherwise, while
// the song is asked to play, only another performance or other sung lines than the ones asked for are a request: the
// same ones (a tag, a memo, a render of a track switched off, or a change written back before the one it replaced
// was ready) change nothing here, but a preparation under way goes on only as the song is now (``admitted``). What needs
// no preparation is taken on by the instance that plays or waits (``adoptable``), playing or paused; sung lines alone (a
// vocal track switched off or on, or deleted) start nothing, so what plays goes on whatever Play would ask first. While
// a read cannot say what is switched off, nothing plays on, starts or is taken on.
document.addEventListener("song", () => {
  if (engine && !studio.mutesKnown) {
    if (transport.playing) pause();
  } else if (engine) {
    const { performance = null, unavailable } = studio.song.playback;
    const other = performance !== transport.wanted || sungOf(studio.song).key !== transport.wantedSung;
    if (unavailable) {
      if (transport.playing) admitted(); // refused, whatever else the song changes; a paused instance takes on nothing of it
    } else if (other && adoptable()) {
      if (!transport.playing || performance === transport.active || admitted()) adopt();
    } else if (transport.playing && (other || transport.state === "preparing")) {
      if (admitted() && other) prepareAt(studio.playhead ?? 0);
    }
    tellMutes(); // after what becomes of what plays: a track this song no longer has is never heard on the way
  }
  setButton(transport.playing); // whether this song can be played: its tracks, and whether its mutes are known
});
document.addEventListener("readiness", () => setButton(transport.playing));

// Another project is served (app.js serving, from a status check or a song read, which tells this before its "song"
// event): a performance, track id or revision of the one before can be the same in it, so nothing of the one before
// plays on or carries over. The processor stops what it plays or prepares; every answer, bank read and position for an
// earlier request is let go (a new generation); nothing waits at the playhead; and a Play waiting for sound to start
// does nothing (``toggle``).
document.addEventListener("project", () => {
  const generation = ++transport.generation;
  studio.endMix(); // nothing the person moved on the one before stays heard
  engine?.node.port.postMessage({ type: "pause", generation });
  idle();
  showError(null, "sound"); // a failure said of the one before (its revision, its soundfont) is not this one's
  status("");
  shown();
});

// What is switched off, by track id: the voices of the muted instrument tracks' notes sound with no output, whatever
// part plays them, and the muted vocal tracks' lines are not mixed. The processor applies it to every instance it holds
// and makes, from its next render quantum. It is told once sound starts, and with each song read after what that song
// makes of what plays ("song" above): what plays is of the song before until then, and when a track switched on cannot be
// played (its sound's soundfont is missing, unreadable or another file), it has stopped, as Play would have refused it.
function tellMutes() {
  if (studio.mutesKnown) engine.node.port.postMessage({ type: "mute", origins: [...studio.muted] });
}

// app.js calls this at every change of what is switched off (``adoptMutes``). When a read cannot say it, or a write may
// have changed it since it was read (app.js ``readAfterWrite``), what plays or is being prepared stops, as Stop does, and
// nothing is told of the mutes (no selection is taken for all on): Play waits for a read that says it (``notPlayable``),
// and its button says so whether or not anything was playing.
studio.onMute = () => {
  if (!studio.mutesKnown && transport.playing) pause();
  setButton(transport.playing);
};

studio.togglePlay = toggle;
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
    tellMutes();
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
