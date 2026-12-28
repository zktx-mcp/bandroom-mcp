// Modified by Bandroom from spessasynth_lib 4.4.13 (Apache-2.0, ../vendor/spessasynth_lib/LICENSE): the code above the
// heading "the song" is Bandroom's change of the library's src/worklet_processor.ts and
// src/synthesizer/worklet/worklet_synthesizer_core.ts (as its processor's source map gives them), written as plain
// JavaScript, with what they use from its other source files. The rest of this file is Bandroom's.
//
// The studio's audio worklet, over the vendored engine files, so the sound comes from the same spessasynth_core file the
// server's engine run loads, not from a copy bundled into a processor. engine.js loads it (a worklet takes no import map,
// so the loader points these import names at the files the page's import map names).
// It registers two processors:
// - the song processor (below): the song as the studio performs it, on instances of the engine of its own, driven by
//   the one dispatcher (dispatcher.js) the server's engine run uses too;
// - the worklet side of the library: the synthesizer the sound picker's preview plays on, and the library's offline path.
import { BasicMIDI, BasicSoundBank, DefaultGSChorus, DefaultXGChorus, DefaultXGVariation, GS_SENDS_GAIN, InterpolationTypes, SF2_PAN_AMOUNT, SF2_SEND_AMOUNT, SPESSA_BUFSIZE, SoundBankLoader, SpessaLog, SpessaSynthCoreUtils, SpessaSynthProcessor } from "spessasynth_core";
import { BasicSynthesizerCore, DEFAULT_SEQUENCER_OPTIONS } from "spessasynth_lib";
import { SONG_PROCESSOR_NAME, ScheduleCursor, managedEngine, setSynthesizer } from "./dispatcher.js";

// src/utils/other.ts
const ConsoleColors = SpessaSynthCoreUtils.ConsoleColors;
// src/utils/fill_with_defaults.ts
const fillWithDefaults = (obj, defObj) => ({ ...defObj, ...obj });
// src/synthesizer/basic/synth_config.ts
const VISUAL_CHANNEL_OUTPUTS_START = 2;
// src/synthesizer/worklet/worklet_processor_name.ts
const WORKLET_PROCESSOR_NAME = "spessasynth-worklet-processor";

class WorkletSynthesizerCore extends BasicSynthesizerCore {
    port;
    channelOutputs = null; // the channels' outputs among those process() is handed, made once

    constructor(synthCoreConfig, port) {
        super(synthCoreConfig, (data, transfer) => {
            port.postMessage(data, transfer);
        });
        this.port = port;
        void this.synthesizer.ready.then(() => {
            this.port.onmessage = (e) => this.handleMessage(e.data);
            this.postReady("sf3Decoder", null);
        });
    }

    process(_inputs, outputs) {
        if (this.destroyed) {
            return false;
        }
        this.startBlock();
        const channelOutputs = (this.channelOutputs ??= new Array(outputs.length - VISUAL_CHANNEL_OUTPUTS_START));
        for (let i = 0; i < channelOutputs.length; i++)
            channelOutputs[i] = outputs[i + VISUAL_CHANNEL_OUTPUTS_START];
        this.synthesizer.process(outputs[0][0], outputs[0][1], undefined, undefined, this.channelOutputs);
        this.reverbCapture?.moveCapturedData(outputs[1][0], outputs[1][1], 0, outputs[1][0].length);
        this.finishBlock();
        return true;
    }

    handleMessage(m) {
        if (m.type === "startOfflineRender") {
            this.startOfflineRender(m.data);
            return;
        }
        super.handleMessage(m);
    }

    startOfflineRender(config) {
        if (this.sequencers.length === 0) this.createNewSequencer();
        const sq = this.sequencers[0];
        for (const [i, b] of config.soundBankList.entries()) {
            try {
                this.synthesizer.soundBankManager.addSoundBank(
                    SoundBankLoader.fromArrayBuffer(b.soundBankBuffer),
                    `bank-${i}`,
                    b.bankOffset
                );
            } catch (error) {
                this.post({ type: "soundBankError", data: error, currentTime: this.synthesizer.currentTime });
            }
        }
        if (config.snapshot !== undefined) {
            this.synthesizer.applySnapshot(config.snapshot);
        }
        SpessaLog.info("%cStarting to render the audio data!", ConsoleColors.info);
        sq.loopCount = config.loopCount;
        this.synthesizer.setSystemParameter("autoAllocateVoices", true);
        this.synthesizer.setSystemParameter("eventsEnabled", true);
        const seqOptions = fillWithDefaults(config.sequencerOptions, DEFAULT_SEQUENCER_OPTIONS);
        sq.skipToFirstNoteOn = seqOptions.skipToFirstNoteOn;
        sq.playbackRate = seqOptions.initialPlaybackRate;
        try {
            sq.loadNewSongList([BasicMIDI.copyFrom(config.midiSequence)]);
            sq.play();
        } catch (error) {
            this.handleSequencerError(0, error, false);
        }
        this.postReady("startOfflineRender", null);
    }
}

class WorkletSynthesizerProcessor extends AudioWorkletProcessor {
    core;

    constructor(options) {
        super();
        this.core = new WorkletSynthesizerCore(
            { ...options.processorOptions, sampleRate, initialTime: currentTime },
            this.port
        );
    }

    process(inputs, outputs) {
        return this.core.process(inputs, outputs);
    }
}

registerProcessor(WORKLET_PROCESSOR_NAME, WorkletSynthesizerProcessor);
SpessaLog.info("%cProcessor successfully registered!", ConsoleColors.recognized);

// --- the song ---------------------------------------------------------------------------------------------------------
// The song processor plays one performance (the server's: its schedule and its banks) on an instance of the engine of
// its own. It owns what it holds: the banks it has parsed and the schedule it was given. The page (playback.js) sends
// requests, each with its generation, and this answers each with it:
// - prepare {generation, performance, banks: [{id, role, sha256}], vocals: [{id, sha256, track, seconds, rate,
//   samples, mix: {volume, pan, reverb, chorus, delay}}], target: {tick, seconds}}: the instance playing stops being
//   serviced at once (its voices end with no output; it stays, parked, until another instance takes its place), and
//   from then on its position is no longer the transport's. When this holds the performance's schedule, every bank it
//   names and the samples of every sung line it names (each by its content, the SHA-256 the song names; the id only
//   says which line of the request it is), a fresh instance with those banks at their own ids and roles and those lines
//   is prepared through the target; otherwise "need" {generation, banks: [id], schedule: whether it is needed, vocals:
//   [id]} says what it lacks (one id for each content it does not hold), and the page answers with
//   supply {generation, add: {id: bytes}, schedule?, vocals?: {id: Float32Array}}, the schedule as the dispatcher takes
//   it (its messages, what goes beside them and the synthesizer settings: dispatcher.js), whose settings a fresh
//   instance is given before its first message. The sung lines are the ones the request names and no other: an instance
//   plays the lines it was prepared with, mixed into its own frames and sent to its engine's effects (`SungLines`), or
//   the ones it adopted since (adopt below). A preparation moves the fresh instance with the same dispatcher and actual
//   elapsed samples, its sung lines with it, so its effects hold what was sung before the target, rendered into buffers
//   no one hears, in slices of PREPARE_FRAMES; once it reaches the target the instance takes the place of the one there
//   was, and plays from there with the one cut at an audio start ("playing"). A bank's content (its SHA-256) is
//   parsed once and shared by every instance here, each holding it under its own id (path and content); content no
//   instance here and no waiting request names is let go once a request is taken, fails or is followed by another, and
//   once an instance takes its place. An instance let go releases its banks without destroying them.
// - pause {generation}: a preparation not yet done is let go, and the instance stops being serviced; its voices end
//   with no output, and what it decided stays. "paused" with its position when its position is the transport's (it was
//   playing, paused or ended, and no preparation has parked it since); otherwise "paused" with none: the page keeps
//   the position it asked for, and nothing waits there.
// - resume {generation}: the paused instance plays on from its position, with the one cut at an audio start.
// - mute {origins}: the tracks switched off, by id: an instrument track's voices sound with no output, and a vocal
//   track's sung line (its `track`) is neither mixed nor sent to the effects, on every instance, from the next render
//   quantum. What the effects already hold of either sounds on.
// - mix {tracks: {origin: {controller: level}}, vocals: {track: {level's name: level}}}: the mix the person is moving, heard
//   at once on the instance that plays or waits, until the next mix message; one with nothing in it ends it, and the
//   page sends none but that while an instance is prepared (mix.js), so an instance takes its place with none. Each level
//   replaces its track's mix level where the song holds it: on the part where the engine's last decision for that
//   controller is the track's marked message for it, or, for a level the track sends none of (a send never set), where
//   nothing has decided that controller since the engine's start or a reset of the system before the track's setup on
//   its channel (``levelOf``); and in each marked message delivered while it lasts. A level the engine decided otherwise
//   (a curve, a reset of the system, a part's own setting, its random pan included) stays as decided. The page names a track's levels only for a
//   song that sends no system exclusive given as bytes (playback.js ``mixesLive``), and a level is set as a
//   controller change the engine receives and applies itself (``reconcile``).
//   A sung line's levels replace its own (``SungLines.setMix``). Each level it no longer names goes back to what the
//   song holds there. Not answered.
// - adopt {generation, from, performance, vocals, add?: {sha256: Float32Array}, schedule?}: what the instance that plays
//   or waits (whose performance is `from`, with no preparation under way) plays on with, from where it is: other sung
//   lines, with the samples of each content this does not hold, their gains from their mix; and, for another
//   performance, its schedule, which differs from the one it has only in the mix (playback.js ``mixOnly``, asked only
//   where ``mixesLive``): every mix level it holds there is set as it holds it (``ScheduleCursor.continueFrom``).
//   Without one its engine is left as it is. "playing" or "paused", as it was, with the new performance.
// Answers: {type, generation, performance?, frame?, tick?, finished?, error?}: "need" as above, "position" with each
// render quantum played, "ended" once the song's last group is delivered (the instance stops), "failed" with what
// failed. A request older than the newest one taken changes nothing and is not answered; so is a supply for any other
// request than the one that needs it. A request that fails, or is followed by another before its instance takes its
// place, changes nothing but the banks parsed for it. A position is the cursor's (ScheduleCursor.position): the
// instance's own frame, counted from the song's start; the tick of the group it is at, null between groups; and
// whether its song has ended, so it cannot play on. The performance is the one that instance plays.
// The name the processor is registered by (dispatcher.js declares it), given on to engine/audio.mjs.
export { SONG_PROCESSOR_NAME };
// The frames a preparation renders per render quantum: a bound on the work done in one quantum, chosen and not
// measured; how long a preparation takes is measured on actual use. Where a slice ends decides nothing the engine
// decides at a time (managedEngine in dispatcher.js).
const PREPARE_FRAMES = 2048;

const songBanks = new Map(); // a bank's content (its SHA-256) -> the bank as parsed, shared by every instance here
// A sung line's samples, by their content (the SHA-256 the song names for them, which the page checked them against),
// shared like the banks: a line's id is its work's alone, so another project's line 1 is never taken for this one's.
const songVocals = new Map();
// The buffers a preparation renders into: what it renders is not heard, and they are cleared before each slice.
let scratch = [new Float32Array(0), new Float32Array(0)];
const scratchOf = (frames) => (scratch[0].length >= frames ? scratch : (scratch = [new Float32Array(frames), new Float32Array(frames)]));

/**
 * What a sung line is mixed by, from its track's mix levels (0-127 each, bandroom/core/lyrics.py VOCAL_MIX), as the
 * default modulators of an SF2 bank without its own move a centered voice (Core's SF2_PAN_AMOUNT and SF2_SEND_AMOUNT),
 * whatever bank the song plays:
 * - `gain`: (volume / 127) squared, so 0 is silence and 127 full;
 * - `pan`: an equal-power one, 64 centered (each side cos 45°), its amount in the 0.1 % unit of the pan generator, which
 *   ends at 500 on each side (SoundFont 2.04, section 8.1.3): 32 and below is left, 96 and above right;
 * - `sends`, of the line at that gain: the reverb's and the chorus's, their amount in the 0.1 % unit of the send
 *   generators at 127; the delay's, all of it at 127, as Core's default for CC 94.
 */
function sungLevels({ volume, pan, reverb, chorus, delay }) {
    const x = ((pan < 64 ? (pan - 64) / 64 : (pan - 64) / 63) * SF2_PAN_AMOUNT) / 500;
    const angle = ((Math.max(-1, Math.min(1, x)) + 1) * Math.PI) / 4;
    const send = SF2_SEND_AMOUNT / 1000;
    return {
        gain: (volume / 127) ** 2,
        pan: [Math.cos(angle), Math.sin(angle)],
        sends: { reverb: (reverb / 127) * send, chorus: (chorus / 127) * send, delay: delay / 127 },
    };
}

/** The sung lines a request names, as an instance plays them, each with its samples held here by their content. */
const sungLines = (vocals) => vocals.map((v) => {
    const data = songVocals.get(v.sha256);
    if (!data) throw new Error(`The song processor holds no sung line ${v.id}`);
    return { track: v.track, seconds: v.seconds, rate: v.rate, data, mix: v.mix, levels: sungLevels(v.mix) };
});

/** Holds a sung line's samples, by the content its request names, once they are as many as it says. */
function holdSamples(named, samples) {
    if (!(samples instanceof Float32Array) || samples.length !== named.samples)
        throw new Error(`The sung line ${named.id} has ${samples?.length} samples, not ${named.samples}`);
    songVocals.set(named.sha256, samples);
}

/**
 * Where a schedule holds its tracks' mix levels: the messages the build marks `mix`, by channel and controller
 * (channel × 128 + controller), in order, each with its index, origin and value and its place (`places`: how many
 * unmarked messages come before it); and each origin's setup on each channel (`setups`): its first message there,
 * marked or not, with its index and place (the build lays a track's mix at the song's start, after the track's own
 * setup there). Two schedules of one song that differ only in their marked messages (a mix change) give every unmarked
 * message the same place, so a place is one point of the song in both. A message never delivered (a track whose sound
 * cannot be played) holds nothing. A channel here is the part that receives it, and a controller of a part is decided
 * only by the channel messages and resets an instance follows (``hostOf``): the page previews and adopts a mix only
 * for a song that sends no system exclusive given as bytes, whose effect on the parts only the engine decides
 * (playback.js ``mixesLive``).
 */
function mixPlaces(messages) {
    const places = new Int32Array(messages.length);
    const marks = new Map();
    const setups = new Map();
    let count = 0;
    messages.forEach((m, index) => {
        places[index] = count;
        const place = count;
        if (!m.mix) count++;
        if (m.lacking || m.data[0] < 0x80 || m.data[0] >= 0xf0) return;
        const channel = m.data[0] & 0x0f;
        if (!setups.has(m.origin)) setups.set(m.origin, new Map());
        if (!setups.get(m.origin).has(channel)) setups.get(m.origin).set(channel, { index, place });
        if (!m.mix) return;
        const key = channel * 128 + m.data[1];
        if (!marks.has(key)) marks.set(key, []);
        marks.get(key).push({ index, origin: m.origin, value: m.data[2], place });
    });
    return { places, marks, setups };
}

/**
 * The sung lines an instance plays, moved with its engine one span at a time (at most the engine's block): `read`
 * reads each line's samples of the span once, at its gain, and from those the engine's effects take what is sent to
 * them as it renders the span (``songSynthesizer``) and `mixInto` adds the line itself after. Shared by the page and the
 * common audio output (engine/audio.mjs), which run this processor.
 */
class SungLines {
    // What the span takes of the lines that play in it, the first `count` of these: { wave: the line's samples there at
    // its gain, track, levels, first, last }. They are used again span after span and outlast a line played no longer,
    // so they name nothing of its own samples: those are held by `lines` alone.
    sounding = [];
    count = 0;

    constructor(lines) {
        this.lines = lines;
    }

    /** Each line's levels: its track's mix, with the levels `previewed` gives its track (by id) in their place. */
    setMix(previewed) {
        for (const line of this.lines) line.levels = sungLevels({ ...line.mix, ...previewed.get(line.track) });
    }

    /**
     * Reads the `frames` frames from the instance's frame `from` (counted from the song's start). Each line starts at
     * the instance's frame for its seconds (the cursor's one conversion, `frameOf`) and is read at its own rate, each
     * output frame at the source position its frame gives (linear between two samples), only while that position is
     * inside the line. A muted line (`muted`: the ids of the tracks switched off, its vocal track's among them) is not
     * read, so it gives neither sound nor sends.
     */
    read(muted, cursor, from, frames) {
        this.count = 0;
        for (const line of this.lines) {
            if (muted.has(line.track)) continue;
            const { data, track, levels } = line;
            const start = cursor.frameOf(line.seconds);
            const step = line.rate / sampleRate;
            const first = Math.max(from, start);
            const last = Math.min(from + frames, start + Math.ceil(data.length / step));
            if (first >= last) continue;
            const { wave } = (this.sounding[this.count] ??= { wave: new Float64Array(SPESSA_BUFSIZE) });
            for (let frame = first; frame < last; frame++) {
                const at = (frame - start) * step;
                const i = Math.floor(at);
                const a = data[i] ?? 0;
                wave[frame - from] = (a + ((data[i + 1] ?? 0) - a) * (at - i)) * levels.gain;
            }
            Object.assign(this.sounding[this.count++], { track, levels, first: first - from, last: last - from });
        }
    }

    /**
     * Adds the lines read to the outputs, the span's first frame at `offset`.
     * `heard` ({since, until, tracks: Set}, or null): the vocal tracks whose line adds something other than zero to a
     * frame from `since` to before `until` are put in `tracks` (the frames the common audio output keeps); `from` is
     * the span's first frame. What the effects sound of a line is not its own: they sound everything sent to them as one.
     */
    mixInto(left, right, offset, from, heard) {
        for (let n = 0; n < this.count; n++) {
            const { wave, track, levels, first, last } = this.sounding[n];
            const [panLeft, panRight] = levels.pan;
            for (let i = first; i < last; i++) {
                const l = wave[i] * panLeft;
                const r = wave[i] * panRight;
                left[offset + i] += l;
                right[offset + i] += r;
                if (heard && (l !== 0 || r !== 0) && from + i >= heard.since && from + i < heard.until) heard.tracks.add(track);
            }
        }
    }

    /** Adds the lines read, at their send (`send`) and `gain`, to an effect's mono input. Whether any line sends there. */
    sendMono(send, gain, input) {
        let sent = false;
        for (let n = 0; n < this.count; n++) {
            const { wave, levels, first, last } = this.sounding[n];
            const level = levels.sends[send];
            if (level === 0) continue;
            sent = true;
            for (let i = first; i < last; i++) input[i] += wave[i] * level * gain;
        }
        return sent;
    }

    /** The same into an effect's stereo input, each line where its pan puts it. */
    sendStereo(send, gain, inputLeft, inputRight) {
        for (let n = 0; n < this.count; n++) {
            const { wave, levels, first, last } = this.sounding[n];
            const level = levels.sends[send];
            if (level === 0) continue;
            const [panLeft, panRight] = levels.pan;
            for (let i = first; i < last; i++) {
                const x = wave[i] * level * gain;
                inputLeft[i] += x * panLeft;
                inputRight[i] += x * panRight;
            }
        }
    }
}

/** An effect block of the engine's whose `process` first runs `add` with the arguments the engine gives it. */
function fedBy(block, add) {
    const process = block.process;
    block.process = (...given) => {
        add(...given);
        process.apply(block, given);
    };
    return block;
}

/**
 * A fresh engine whose song effects take the sends of `sung` (``SungLines``) with its parts' own. The engine takes
 * effect blocks given to it (its SynthProcessorOptions), so it is given its own default ones, each fed by the lines
 * first: it alone decides which of them run, in what order, with which settings, and what a reset of the system clears.
 * - GS (and GM): the chorus runs first of the three and is handed the reverb's and the delay's inputs, so it feeds all
 *   three. Mono, before the pan, times the gain the engine gives its parts' GS sends (GS_SENDS_GAIN).
 * - XG: the chorus, which is handed the reverb's inputs, feeds those two; the Variation feeds itself, and the engine
 *   runs it as a song effect only while it is connected as one. Stereo, after the pan.
 * Each send is also times the song's own gain for it (synthesizer settings reverb_gain, chorus_gain, delay_gain,
 * variation_gain), as a part's is.
 * The engine runs its GS delay only once something sends to it, and then until a reset; a line that does switches it on
 * as a voice of the engine does.
 */
function songSynthesizer(sung) {
    const synth = new SpessaSynthProcessor(sampleRate, {
        maxBufferSize: SPESSA_BUFSIZE,
        gsChorusProcessor: fedBy(new DefaultGSChorus(sampleRate, SPESSA_BUFSIZE), (chorus, _left, _right, reverb, delay) => {
            const { chorusGain, reverbGain, gsDelayGain } = synth.systemParameters;
            sung.sendMono("chorus", chorusGain * GS_SENDS_GAIN, chorus);
            sung.sendMono("reverb", reverbGain * GS_SENDS_GAIN, reverb);
            if (sung.sendMono("delay", gsDelayGain * GS_SENDS_GAIN, delay)) synth.gsDelayActive = true;
        }),
        xgChorusBlock: fedBy(new DefaultXGChorus(sampleRate, SPESSA_BUFSIZE), (chorusLeft, chorusRight, _left, _right, reverbLeft, reverbRight) => {
            const { chorusGain, reverbGain } = synth.systemParameters;
            sung.sendStereo("chorus", chorusGain, chorusLeft, chorusRight);
            sung.sendStereo("reverb", reverbGain, reverbLeft, reverbRight);
        }),
        xgVariationBlock: fedBy(new DefaultXGVariation(sampleRate, SPESSA_BUFSIZE), (left, right) => {
            sung.sendStereo("delay", synth.systemParameters.xgVariationGain, left, right);
        }),
    });
    return synth;
}

/**
 * What an instance's engine has decided of each part's controllers itself, apart from the mix levels the schedule
 * marks: by part × 128 + controller, the place (``mixPlaces``) of the message it was last decided at (`decidedAt`;
 * -1 before any message) and the value it left (`decidedLevel`: the engine's own starting value before any). Every
 * controller of every part is decided at once at `place`, at the values the engine holds now: its start, or a reset of
 * the system (`resetAt`, the place of the last of these), which a later message's own decision follows at a later place.
 */
function decideAll(instance, place) {
    const { synth, parts, decidedAt, decidedLevel } = instance;
    instance.resetAt = place;
    for (let part = 0; part < parts; part++) {
        const controllers = synth.midiChannels[part].midiControllers;
        for (let controller = 0; controller < 128; controller++) {
            decidedAt[part * 128 + controller] = place;
            decidedLevel[part * 128 + controller] = controllers[controller] >> 7;
        }
    }
}

/**
 * The parts' controllers (part × 128 + controller) a mix previews on an instance, with their origin, added to `into`:
 * each previewed level of a track on every channel the track sends on (its setups, ``mixPlaces``).
 */
function previewedOn(instance, mix, into = new Map()) {
    for (const [origin, levels] of mix.tracks)
        for (const part of instance.schedule.places.setups.get(origin)?.keys() ?? [])
            for (const controller of levels.keys()) into.set(part * 128 + controller, origin);
    return into;
}

const PAN = 10; // the pan controller (CC10)

/** Whether `key` (part × 128 + controller) is the pan of a part that places each note at random, by the song's word. */
const atRandom = (instance, key) => (key & 127) === PAN && instance.synth.midiChannels[key >> 7]?.midiParameters.randomPan === true;

class SongProcessor extends AudioWorkletProcessor {
    generation = 0; // the newest request taken
    // { performance, messages, beside, synthesizer, places }: the schedule given last, with where it holds the mix (``mixPlaces``)
    schedule = null;
    pending = null; // { generation, performance, banks, target }: a preparation waiting for what this lacks
    // the candidate that took its place, then { playing, current }: current while its position is the transport's,
    // until a preparation parks it
    live = null;
    // { generation, performance, banks, vocals, sung, synth, engine, schedule, cursor, target, parts, decidedAt,
    // decidedLevel, resetAt } (``decideAll``)
    candidate = null;
    muted = [];
    mutedTracks = new Set(); // the same ids, as the sung lines are looked up in (``SungLines.read``)
    // the mix previewed (``take`` "mix"): each instrument track's levels by origin, then controller; each vocal track's
    // by its id
    mix = { tracks: new Map(), vocals: new Map() };
    heard = null; // set by the common audio output's host only: what its mix records (``SungLines.mixInto``)

    constructor() {
        super();
        // the decoder for compressed (.sf3) samples first, as the library's own processor does
        void BasicSoundBank.ready.then(() => {
            this.port.onmessage = (e) => this.take(e.data);
        });
    }

    take(m) {
        if (m.type === "mute") {
            this.muted = m.origins;
            this.mutedTracks = new Set(m.origins);
            for (const instance of [this.live, this.candidate]) instance?.synth.setMutedOrigins(m.origins);
            return;
        }
        if (m.type === "mix") {
            const before = this.mix;
            this.mix = {
                tracks: new Map(Object.entries(m.tracks ?? {}).map(([origin, levels]) =>
                    [Number(origin), new Map(Object.entries(levels).map(([controller, level]) => [Number(controller), level]))])),
                vocals: new Map(Object.entries(m.vocals ?? {}).map(([track, levels]) => [Number(track), levels])),
            };
            // what it names now, and what it named before and no longer does
            if (this.live) this.reconcile(this.live, previewedOn(this.live, this.mix, previewedOn(this.live, before)));
            return;
        }
        if (m.generation < this.generation) return;
        if (m.type === "supply" && (m.generation !== this.generation || this.pending?.generation !== m.generation)) return;
        this.generation = m.generation;
        try {
            if (m.type === "prepare") this.prepare(m);
            else if (m.type === "supply") this.supply(m);
            else if (m.type === "pause") this.pause(m.generation);
            else if (m.type === "resume") this.resume(m.generation);
            else if (m.type === "adopt") this.adopt(m);
        } catch (error) {
            this.fail(m.generation, error);
        }
        this.keepHeld();
    }

    prepare(m) {
        this.letGo("candidate");
        this.pending = null;
        if (this.live) {
            // silent at once; it stays until another instance takes its place, and its position is not the transport's
            this.live.playing = false;
            this.live.current = false;
        }
        const vocals = m.vocals ?? [];
        const request = { generation: m.generation, performance: m.performance, banks: m.banks, vocals, target: m.target };
        const lacking = new Map(); // each content this does not hold, by the first id that names it
        for (const { id, sha256 } of m.banks) if (!songBanks.has(sha256) && !lacking.has(sha256)) lacking.set(sha256, id);
        const lackingSung = new Map(); // each content this does not hold, by the first line that names it
        for (const { id, sha256 } of vocals) if (!songVocals.has(sha256) && !lackingSung.has(sha256)) lackingSung.set(sha256, String(id));
        const lackingVocals = [...lackingSung.values()];
        const schedule = this.schedule?.performance !== m.performance;
        if (lacking.size || schedule || lackingVocals.length) {
            this.pending = request;
            this.port.postMessage({ type: "need", generation: m.generation, banks: [...lacking.values()], schedule, vocals: lackingVocals });
        } else this.build(request);
    }

    supply(m) {
        const request = this.pending;
        this.pending = null;
        // what is parsed for the request goes with it if it fails here (``keepHeld``)
        for (const [id, bytes] of Object.entries(m.add)) {
            const named = request.banks.find((b) => b.id === id);
            if (!named) throw new Error(`The preparation names no bank ${id}`);
            songBanks.set(named.sha256, SoundBankLoader.fromArrayBuffer(bytes));
        }
        for (const [id, samples] of Object.entries(m.vocals ?? {})) {
            const named = request.vocals.find((v) => String(v.id) === id);
            if (!named) throw new Error(`The preparation names no sung line ${id}`);
            holdSamples(named, samples);
        }
        if (m.schedule) this.schedule = { performance: request.performance, ...m.schedule, places: mixPlaces(m.schedule.messages) };
        this.build(request);
    }

    /** A fresh instance of a request's performance, to be prepared through its target. */
    build(request) {
        if (this.schedule?.performance !== request.performance) throw new Error(`The song processor holds no schedule of ${request.performance}`);
        const sung = new SungLines(sungLines(request.vocals));
        const synth = songSynthesizer(sung);
        try {
            for (const { id, role, sha256 } of request.banks) {
                const bank = songBanks.get(sha256);
                if (!bank) throw new Error(`The song processor holds no bank ${id}`);
                synth.soundBankManager.addSoundBank(bank, id, 0, true, role);
            }
            setSynthesizer(synth, this.schedule.synthesizer, InterpolationTypes);
            synth.setMutedOrigins(this.muted);
            const parts = synth.midiChannels.length;
            const candidate = { ...request, sung, synth, engine: managedEngine(synth, InterpolationTypes), schedule: this.schedule, parts,
                                decidedAt: new Int32Array(parts * 128), decidedLevel: new Uint8Array(parts * 128) };
            decideAll(candidate, -1); // what the engine starts with, before any message
            candidate.cursor = new ScheduleCursor(this.schedule, sampleRate, this.hostOf(candidate));
            this.candidate = candidate;
        } catch (error) {
            synth.destroy();
            throw error;
        }
    }

    /**
     * The cursor's host for an instance: its engine, each marked message delivered with the level the mix previewed
     * gives its track's controller, if any, and what the engine decides of the parts' controllers while a message is
     * delivered kept on the instance (``decideAll``): a controller's change, unless the message is a mix level itself,
     * and a reset of the system, which decides every controller of every part at the values it leaves.
     */
    hostOf(instance) {
        const { synth, engine } = instance;
        let delivering = -1; // the schedule index of the message being delivered; -1 between deliveries
        let reset = false;
        synth.onEventCall = ({ type, data }) => {
            if (delivering < 0) return; // none of the schedule's: a level set here (``reconcile``)
            if (type === "reset") reset = true;
            else if (type === "controllerChange" && !instance.schedule.messages[delivering].mix && data.channel < instance.parts) {
                const key = data.channel * 128 + data.controller;
                instance.decidedAt[key] = instance.schedule.places.places[delivering];
                instance.decidedLevel[key] = data.value;
            }
        };
        return {
            deliver: (m, group, index) => {
                const level = m.mix ? this.mix.tracks.get(m.origin)?.get(m.data[1]) : undefined;
                delivering = index;
                try {
                    engine.deliver(level === undefined ? m : { ...m, data: [m.data[0], m.data[1], level] }, group);
                } finally {
                    delivering = -1;
                }
                if (reset) {
                    reset = false;
                    decideAll(instance, instance.schedule.places.places[index]);
                }
            },
            bendKey: (bend) => engine.bendKey(bend),
            own: (m, group) => engine.own(m, group),
            set: (change) => engine.set(change),
            cut: (onset) => engine.cut(onset),
        };
    }

    /**
     * The level an instance's engine holds for a part's controller (part × 128 + controller) where it is now, as the
     * song holds it, and the level the mix previewed gives `origin`'s controller, if any, where that is `origin`'s mix
     * level. Each from the controller's own evidence:
     * - the last marked message delivered for it, when that came after the engine's own last decision of it, holds its
     *   track's mix level; else that decision's value is held (a curve's, a part's own setting, a reset's);
     * - with none delivered, the controller holds `origin`'s mix level only as a level the track sends none of (a send
     *   never set): the engine holds it as it started or as a reset of the system left it (`resetAt`), with no message
     *   deciding it since, and that start or reset came before the track's setup on the part (``mixPlaces``), which is
     *   delivered: the build lays every level the track sends after it, whichever of them a curve holds instead. A value
     *   a message decided it at holds as decided.
     * While the part places its notes at random, the pan holds the song's level under that, and no preview of it.
     */
    levelOf(instance, origin, key) {
        const { marks, setups } = instance.schedule.places;
        const delivered = instance.cursor.delivered;
        const at = instance.decidedAt[key];
        const previewed = atRandom(instance, key) ? undefined : this.mix.tracks.get(origin)?.get(key & 127);
        const held = marks.get(key) ?? [];
        let last = null;
        for (let i = held.length - 1; i >= 0 && !last; i--) if (held[i].index < delivered) last = held[i];
        if (last) {
            if (last.place <= at) return instance.decidedLevel[key];
            return previewed !== undefined && last.origin === origin ? previewed : last.value;
        }
        const setup = setups.get(origin)?.get(key >> 7);
        const unset = at === instance.resetAt && setup !== undefined && setup.index < delivered && setup.place > at;
        return previewed !== undefined && unset ? previewed : instance.decidedLevel[key];
    }

    /**
     * Sets each of `targets` (part × 128 + controller → origin) on an instance's engine to its level now (``levelOf``)
     * where the engine holds another, as a controller change on the part's channel, which the engine receives and
     * applies as it does a message of the song (its parts that receive the channel, and the effects a controller moves),
     * and each sung line's gains to its mix, as previewed or its own. A pan change ends a part's random pan in the
     * engine; the song did not end it, so it goes on.
     */
    reconcile(instance, targets) {
        for (const [key, origin] of targets) {
            const part = instance.synth.midiChannels[key >> 7];
            const level = this.levelOf(instance, origin, key);
            if (!part || part.midiControllers[key & 127] >> 7 === level) continue;
            const random = atRandom(instance, key);
            instance.synth.controllerChange(key >> 7, key & 127, level);
            if (random) part.setMIDIParameter("randomPan", true);
        }
        instance.sung.setMix(this.mix.vocals);
    }

    /**
     * Other sung lines, and another schedule when one is given, which differs from the live instance's only in the mix,
     * played on by the same instance from where it is; every level either schedule marks is set to what the new one holds
     * there, so a level no longer sent (a send no longer set) goes back to what the engine decided itself.
     */
    adopt(m) {
        const live = this.live;
        if (!live?.current || live.performance !== m.from || this.candidate || this.pending)
            throw new Error(`The song processor plays no ${m.from} to play ${m.performance} on`);
        for (const [sha256, samples] of Object.entries(m.add ?? {})) holdSamples(m.vocals.find((v) => v.sha256 === sha256), samples);
        const lines = sungLines(m.vocals);
        const targets = new Map();
        if (m.schedule) {
            const schedule = { performance: m.performance, ...m.schedule, places: mixPlaces(m.schedule.messages) };
            const cursor = new ScheduleCursor(schedule, sampleRate, live.cursor.host);
            cursor.continueFrom(live.cursor);
            for (const { marks } of [live.schedule.places, schedule.places]) for (const [key, [mark]] of marks) targets.set(key, mark.origin);
            Object.assign(live, { schedule, cursor });
            this.schedule = schedule;
        }
        Object.assign(live, { generation: m.generation, performance: m.performance, vocals: m.vocals });
        live.sung.lines = lines;
        this.reconcile(live, previewedOn(live, this.mix, targets));
        this.answer(live.playing ? "playing" : "paused", live);
    }

    pause(generation) {
        this.letGo("candidate");
        this.pending = null;
        const live = this.live;
        if (live) live.playing = false;
        if (!live?.current) {
            // nothing it decided is where the transport is: no position
            this.port.postMessage({ type: "paused", generation });
            return;
        }
        live.generation = generation;
        this.answer("paused", live);
    }

    resume(generation) {
        const live = this.live;
        if (!live?.current || live.cursor.finished) {
            this.fail(generation, new Error("The song processor holds no paused song to play on"));
            return;
        }
        live.generation = generation;
        this.start(live);
    }

    start(live) {
        live.cursor.activate();
        live.playing = true;
        this.answer("playing", live);
    }

    /**
     * Moves an instance `frames` from the frame its cursor is at, written from `offset` of the outputs, in spans of at
     * most the engine's block: this alone splits them, so its engine and its sung lines take the same span
     * (``managedEngine`` `render`). A preparation and play move it alike, so its effects hold what was sung before
     * wherever it starts to be heard.
     */
    advance({ synth, engine, cursor, sung }, left, right, offset, frames) {
        for (let done = 0; done < frames; ) {
            const span = Math.min(synth.maxBufferSize, frames - done);
            const from = cursor.frame + done; // the cursor counts these frames once they are done
            sung.read(this.mutedTracks, cursor, from, span);
            engine.render(left, right, offset + done, span);
            sung.mixInto(left, right, offset + done, from, this.heard);
            done += span;
        }
    }

    /** One slice of the preparation: true once its instance has taken the place of the one there was. */
    prepareSlice(candidate) {
        const budget = PREPARE_FRAMES;
        const [left, right] = scratchOf(budget);
        left.fill(0, 0, budget);
        right.fill(0, 0, budget);
        if (!candidate.cursor.prepare(candidate.target, budget, (offset, frames) => this.advance(candidate, left, right, offset, frames)))
            return false;
        this.candidate = null;
        this.letGo("live");
        // the same instance, which its host (``hostOf``) keeps watching; no mix is previewed while one is prepared (the
        // page ends it before it asks for the preparation, and moves none until the instance plays: mix.js)
        this.live = Object.assign(candidate, { playing: false, current: true });
        this.start(this.live);
        return true;
    }

    process(_inputs, outputs) {
        const [left, right] = outputs[0];
        const candidate = this.candidate;
        if (candidate) {
            try {
                if (this.prepareSlice(candidate)) this.keepHeld();
            } catch (error) {
                this.fail(candidate.generation, error);
                this.keepHeld();
            }
        }
        const live = this.live;
        if (live?.playing) {
            try {
                live.cursor.service(left.length, (offset, frames) => this.advance(live, left, right, offset, frames));
                if (live.cursor.finished) {
                    live.playing = false;
                    this.answer("ended", live);
                } else this.answer("position", live);
            } catch (error) {
                this.letGo("live");
                this.fail(live.generation, error);
                this.keepHeld();
            }
        }
        return true;
    }

    /** Lets an instance go: it stops at once and releases its banks. */
    letGo(which) {
        this[which]?.synth.destroy();
        this[which] = null;
    }

    /**
     * Lets go of each parsed content no instance here and no request waiting for what this lacks names: what was parsed
     * for a request that failed or was followed by another goes with it, unless another holder names it too.
     */
    keepHeld() {
        const held = new Set();
        const sung = new Set();
        for (const holder of [this.live, this.candidate, this.pending]) {
            for (const { sha256 } of holder?.banks ?? []) held.add(sha256);
            for (const { sha256 } of holder?.vocals ?? []) sung.add(sha256);
        }
        for (const content of [...songBanks.keys()]) if (!held.has(content)) songBanks.delete(content);
        for (const id of [...songVocals.keys()]) if (!sung.has(id)) songVocals.delete(id);
    }

    /** A request that failed: what it was preparing is let go, and what there was before it stays. */
    fail(generation, error) {
        this.letGo("candidate");
        this.pending = null;
        this.port.postMessage({ type: "failed", generation, error: { code: "ENGINE_FAILED", message: `The studio's synthesizer failed: ${error?.message ?? error}` } });
    }

    /** An answer about an instance: its generation and performance, and where it is (ScheduleCursor.position). */
    answer(type, live) {
        const { frame, tick, finished } = live.cursor.position;
        this.port.postMessage({ type, generation: live.generation, performance: live.performance, frame, tick, finished });
    }
}

registerProcessor(SONG_PROCESSOR_NAME, SongProcessor);
