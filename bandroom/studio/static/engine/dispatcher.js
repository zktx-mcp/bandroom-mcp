// The one ordered dispatcher of a Bandroom schedule, shared by the live worklet and the Node reader.
//
// The schedule is the build's: every message of the .mid bytes in its one total order, each with its tick and its
// seconds from the song's time map. The cursor converts those seconds to the instance's own frames once, delivers
// each complete tick group at its frame and moves the engine between groups. The song ends with its last group: it ends
// when that group is delivered, at whatever frame. Where the song goes on past its last message (every track of the file
// ends before it), the last group is an empty one at the song's end (`end`).
// It parses no file, computes no tempo and keeps no clock: the frames it has serviced are its position.
// The cursor names no engine; `managedEngine` below is the only translation to one.
//
// Schedule: { channels?, messages: [{ tick, seconds, data, origin, offset?, binding }], beside?: [{ tick, seconds,
// before, origin, and channel, key, bend, or data, or channel, settings }], setups?: [{ origin, parts, before }],
// synthesizer?: { song, parts }, end?: { tick, seconds } }
// - channels: how many channels the engine has for it, 16 for each MIDI port the song sends to (16 when left out). Whoever
//   makes the instance gives it them (`setChannels` below). The cursor reads none.
// - messages: in the total order (tick; at one tick the conductor, then the file's track order; within a track the
//   order it sends them in, export/automation.py `song_events`). Ticks never decrease. The messages of one tick and what
//   goes beside them are one group; groups are numbered 0, 1, 2… in order.
// - offset: where the channels of the message's port start among the engine's (0 when left out): its channel, and the
//   parts its System Exclusive addresses, are counted from there. A `channel` of `beside` is counted over all of them.
// - beside: what the song asks of the engine at a place in the song and the file does not have, so the messages keep
//   the places they have in the file: each at its own tick and seconds, `before` the message of that index in the
//   total order (the messages' count: after the last), in the order they are given. With `bend`, the bend of a single
//   key, which no MIDI message carries: -8192 to 8191, 0 in the centre, over the channel's bend range. With `data`, a
//   message, as a message's, that makes a choice only this engine has. With `settings`, the engine's own settings that
//   change there, by name: a channel's, or the song's (`channel` null).
// - synthesizer: the engine's own settings as the song starts, which no message carries either: they hold from before
//   the first message until an item of `beside` changes them, and whoever makes the instance sets them on it
//   (`setSynthesizer` below). The cursor reads none.
// - end: where the song ends, its sections' end, never before the last message. Left out, the song ends with it.
// - data: the message as sent: status and data bytes of a channel message, F0 … F7 of a System Exclusive,
//   FF type bytes… of a meta event. A meta event stays in the schedule and is never delivered: a raw FF resets the
//   receiver.
// - origin: who sent it, as the schedule names it. binding: the bank of its use, on that use's CC0/CC32 and program
//   change. kit: on the program change of a use that plays a drum kit by its program alone, which no bank number of
//   GM2 or XG asks for (engine/__init__.py ``Performance.kit``).
// - lacking: on the bank select and program change of a use whose sound cannot be played (its soundfont is missing,
//   unreadable, another file now, or none was kept), the number of that use. The engine selects something else for them,
//   which no note of the song is to sound: `Lacking` below finds the notes that would.
// - setups: where each track's mix is held at the song's start: the track by its id, the engine's channels it sets up,
//   and `before` as above. The cursor reads none; the song processor does (worklet.js).
// - mix: a controller message whose value is its track's mix level there (engine/__init__.py ``holds_mix``); the
//   dispatcher delivers it as any other, and the song processor reads where the mix is held from it (worklet.js).
//
// Host (given to the cursor):
// - deliver(message, group, index): one message (never a meta event) with its group number and schedule index.
// - bendKey(bend), own(message, group) and set(change): one item of `beside`, at its place among the messages: a key
//   bend, a message only this engine takes, which has no schedule index, or a change of the engine's own settings.
//   Needed only for a schedule that has such items.
// - delivered(group, tick, frame): optional, once every message of the group and all beside them is delivered.
// - cut(onsetGroup): the cut at an audio start.
// Advance (given to service and prepare): advance(offset, frames) moves the engine `frames` forward, rendered from
// `offset` of the output of that call, or clock only.

const META = 0xff;

// The song processor's name: worklet.js registers its processor by it, and the page (engine.js, playback.js) and the
// server's common audio output (engine/audio.mjs, through worklet.js) find it by it. Declared here, the one module both
// the page and the worklet load with no operation of either's scope.
export const SONG_PROCESSOR_NAME = "bandroom-song";

export class ScheduleCursor {
    /**
     * @param schedule The schedule, see above.
     * @param sampleRate The instance's frames per second; frame = round(seconds × rate) from the schedule's origin.
     * @param host The host, see above.
     */
    constructor(schedule, sampleRate, host) {
        const { messages, beside = [], end } = schedule;
        this.messages = messages;
        this.beside = beside;
        this.sampleRate = sampleRate;
        this.host = host;
        // Each group's first message and first item beside them, tick and frame
        this.groupStart = [];
        this.groupBeside = [];
        this.groupTick = [];
        this.groupFrame = [];
        let tick = -Infinity;
        for (let i = 0, b = 0; i < messages.length || b < beside.length; ) {
            const aside =
                b < beside.length &&
                (i === messages.length || beside[b].before <= i);
            const next = aside ? beside[b] : messages[i];
            if (next.tick < tick)
                throw new Error(
                    `Schedule ${aside ? `item ${b} beside the messages` : `message ${i}`} is at tick ${next.tick}, after tick ${tick}`
                );
            if (next.tick !== tick) {
                tick = next.tick;
                this.groupStart.push(i);
                this.groupBeside.push(b);
                this.groupTick.push(tick);
                this.groupFrame.push(this.frameOf(next.seconds));
            }
            if (aside) b++;
            else i++;
        }
        if (end && end.tick > tick) {
            this.groupStart.push(messages.length);
            this.groupBeside.push(beside.length);
            this.groupTick.push(end.tick);
            this.groupFrame.push(this.frameOf(end.seconds));
        }
        this.groupStart.push(messages.length);
        this.groupBeside.push(beside.length);
        this.groupCount = this.groupTick.length;
        // The frames serviced since the schedule's origin
        this.frame = 0;
        // The next group to deliver
        this.next = 0;
        // The group the position is at: the last delivered, while nothing has moved past it. Undefined between groups.
        this.onset = undefined;
    }

    /** The song has ended: its last group is delivered. Nothing moves further. */
    get finished() {
        return this.next === this.groupCount;
    }

    /** The messages delivered: every one before this index in the schedule (the next group's first). */
    get delivered() {
        return this.groupStart[this.next];
    }

    /**
     * Takes the place another cursor has reached, for a schedule whose groups are the ones it moves through (another
     * schedule of the same song, with the same ticks at the same frames): its frames serviced, its next group and the
     * group its position is at. The instance plays on from there with this schedule's messages, with no cut.
     */
    continueFrom(other) {
        const same = other.groupCount === this.groupCount
            && other.groupTick.every((tick, g) => tick === this.groupTick[g] && other.groupFrame[g] === this.groupFrame[g]);
        if (!same) throw new Error("The schedule's groups are not the ones the song plays through");
        this.frame = other.frame;
        this.next = other.next;
        this.onset = other.onset;
    }

    /**
     * Where the instance is, as the cursor knows it: the frames serviced, the tick of the group the position is at
     * (null between groups, where the frame alone says where it is; a group's frame is its seconds rounded, so the
     * frame does not give the group's tick back), and whether the song has ended there, so nothing moves further.
     * The worklet answers with it (worklet.js `answer`).
     */
    get position() {
        return {
            frame: this.frame,
            tick: this.onset === undefined ? null : this.groupTick[this.onset],
            finished: this.finished
        };
    }

    /**
     * Ordinary play: moves up to `count` frames, splitting them exactly at each group's frame, and delivers every
     * group whose frame is reached, also at the end of the call, with no frame left to move included.
     * @returns The frames moved; fewer than `count` only once the song has ended.
     */
    service(count, advance) {
        let done = 0;
        for (;;) {
            while (
                this.next < this.groupCount &&
                this.groupFrame[this.next] <= this.frame
            )
                this.deliverGroup();
            if (this.finished || done >= count) return done;
            const stop = Math.min(
                this.groupFrame[this.next],
                this.frame + count - done
            );
            done += this.step(advance, done, stop);
        }
    }

    /**
     * Preparation of a fresh instance through a target, with the same loop and actual elapsed frames, at most
     * `budget` frames per call. Delivers every group up to and including the target's tick, and no cut.
     * A target at a group's tick ends at that group's frame, with that group as the onset.
     * A target between groups ends at round(target seconds × rate), and is no group's onset.
     * @param target { tick, seconds }: seconds from the same time map as the schedule.
     * @returns Whether the target is reached; call again with the next slice if not.
     */
    prepare(target, budget, advance) {
        const last = this.lastGroupAt(target.tick);
        const atGroup = last >= 0 && this.groupTick[last] === target.tick;
        const targetFrame = atGroup
            ? this.groupFrame[last]
            : Math.max(
                  this.frameOf(target.seconds),
                  last >= 0 ? this.groupFrame[last] : 0
              );
        let done = 0;
        for (;;) {
            while (
                this.next <= last &&
                this.groupFrame[this.next] <= this.frame
            )
                this.deliverGroup();
            if (this.frame >= targetFrame) break;
            if (done >= budget) return false;
            let stop = Math.min(targetFrame, this.frame + budget - done);
            if (this.next <= last)
                stop = Math.min(stop, this.groupFrame[this.next]);
            done += this.step(advance, done, stop);
        }
        if (!atGroup) this.onset = undefined;
        return true;
    }

    /**
     * The one cut at an audio start (play, resume, activation): the onsets of the group the position is at stay,
     * every other held note starts again. Between groups, every held note starts again.
     */
    activate() {
        this.host.cut(this.onset);
    }

    /**
     * The instance's frame for seconds on the schedule's time map: the one conversion of the song's time to frames,
     * for the schedule's groups and for any other time the instance is asked about (a preparation's target, the
     * bounds of the common audio output).
     */
    frameOf(seconds) {
        return Math.round(seconds * this.sampleRate);
    }

    /** @private The last group at or before a tick, -1 for none. */
    lastGroupAt(tick) {
        let lo = 0;
        let hi = this.groupCount;
        while (lo < hi) {
            const mid = (lo + hi) >> 1;
            if (this.groupTick[mid] <= tick) lo = mid + 1;
            else hi = mid;
        }
        return lo - 1;
    }

    /** @private */
    deliverGroup() {
        const group = this.next++;
        const end = this.groupStart[group + 1];
        let b = this.groupBeside[group];
        const last = this.groupBeside[group + 1];
        for (let i = this.groupStart[group]; i <= end; i++) {
            while (b < last && this.beside[b].before <= i) {
                const item = this.beside[b++];
                if (item.data) this.host.own(item, group);
                else if (item.settings) this.host.set(item);
                else this.host.bendKey(item);
            }
            if (i === end) break;
            const m = this.messages[i];
            // File packets keep their own times. Only a complete receiver message can be delivered.
            if (m.data[0] !== META && m.delivery !== null)
                this.host.deliver(m.delivery ? { ...m, data: m.delivery } : m, group, i);
        }
        this.onset = group;
        this.host.delivered?.(
            group,
            this.groupTick[group],
            this.groupFrame[group]
        );
    }

    /** @private */
    step(advance, offset, stop) {
        const frames = stop - this.frame;
        advance(offset, frames);
        this.frame = stop;
        this.onset = undefined;
        return frames;
    }
}

/**
 * The managed engine (the vendored spessasynth_core as Bandroom changed it, see ../vendor/README.md) as a cursor host,
 * with its two ways to move.
 * Messages go to the engine at once, at their port's channels, stamped with their group, origin and binding.
 * - render(left, right, offset, frames): renders one span, of at most the engine's block
 *   (synth.maxBufferSize; the engine refuses more), into the buffers. The engine adds to the buffers. Live play and the
 *   worklet's preparation move this way: actual elapsed samples.
 * - clock(frames): moves the engine's clock only, rendering nothing: the server's run, which reads no fact that
 *   depends on samples sounding.
 * The song processor splits what it moves into those spans (worklet.js `advance`), so a span ends at a full block, at a
 * group's frame, at an activation, at each render quantum played and at each preparation slice. The engine decides what a time decides at that time's own sample, whatever span holds it (a voice's release,
 * render_voice.ts), so where the spans end changes no such decision: a history played after an activation anywhere and
 * the same history prepared reach the same releases, levels and holds. What the engine samples once per span (the
 * filter's and the pan's smoothing steps, an LFO's value, a delayed voice start of SFe) stays once per span, as in the
 * vendor.
 * `interpolations`: as `setSynthesizer` takes it, for the settings that change in the song.
 */
export function managedEngine(synth, interpolations) {
    const deliver = (message, group) =>
        synth.processMessage(message.data, message.offset ?? 0, {
            time: synth.currentTime,
            origin: message.origin,
            binding: message.lacking === undefined ? message.binding : `${NO_BANK}${message.lacking}`,
            kit: message.kit,
            group
        });
    return {
        deliver,
        own: deliver,
        bendKey({ channel, key, bend }) {
            // the engine's wheel is 0 to 16383, 8192 in the centre
            synth.pitchWheel(channel, bend + 8192, key);
        },
        set({ channel, settings }) {
            setOwn(synth, channel, settings, interpolations);
        },
        cut(onsetGroup) {
            synth.cut(onsetGroup);
        },
        render(left, right, offset, frames) {
            synth.process(left, right, offset, frames);
        },
        clock(frames) {
            synth.currentTime += frames * synth.sampleTime;
        }
    };
}

/** Gives a new instance the channels a schedule needs, before it is given a bank or a message. */
export function setChannels(synth, { channels = 0 }) {
    while (synth.midiChannels.length < channels) synth.createMIDIChannel();
}

// How the binding of a use whose sound cannot be played starts, before the use's number. It names no bank, so the engine
// selects as it does without one, and keeps it with the part's bank number: each selection the part makes by that number,
// for a program change the song gives itself too, records it, until another bank select or a reset takes its place.
const NO_BANK = "no bank for use ";

/**
 * Finds the notes that would sound what the engine selected in place of a use whose sound cannot be played (a schedule's
 * `lacking`), from its own record of what it decides (its `onNoteTransition`): which parts hold such a selection, and each
 * note accepted there, whichever track it is of, one that takes over the sound of another or that a mono part sounds again
 * included. Whoever delivers the messages says which one is being delivered (`delivering`; undefined between deliveries)
 * and hands every record to `take`: a selection is of such a use when its own program change makes it, or when the bank
 * number it is made by is still that use's (`NO_BANK`). The server's run of the song reads `needs` when it is done, and
 * what is played is decided from that alone (engine/__init__.py ``Performance.withheld``).
 */
export class Lacking {
    delivering = undefined;
    parts = new Map(); // the use a part's selection is of, while that is a lacking one
    notes = new Map(); // of a note that has to do with one: the use it was accepted with and the one it sounds
    needs = new Map(); // "use/origin" -> [use, origin], each once

    /** Takes one record. */
    take(t) {
        if (t.kind === "select") {
            const { binding } = t.selection;
            const use = this.delivering?.lacking ?? (binding?.startsWith(NO_BANK) ? Number(binding.slice(NO_BANK.length)) : undefined);
            if (use === undefined) this.parts.delete(t.part);
            else this.parts.set(t.part, use);
        } else if (t.kind === "accept") {
            const use = this.parts.get(t.part);
            if (use !== undefined) this.notes.set(t.note, { accepted: use, sounding: use });
        } else if (t.kind === "transfer") {
            const sounding = this.notes.get(t.source)?.sounding;
            const accepted = this.notes.get(t.note)?.accepted;
            if (sounding !== undefined || accepted !== undefined) this.notes.set(t.note, { accepted, sounding });
        } else if (t.kind === "recover") {
            const note = this.notes.get(t.note);
            if (note) note.sounding = note.accepted;
        } else if (t.kind === "realize") this.needed(this.notes.get(t.note)?.sounding, t.origin);
        else if (t.kind === "ignore" && t.reason === "noPreset") this.needed(this.parts.get(t.part), t.origin);
    }

    /** @private */
    needed(use, origin) {
        if (use !== undefined && origin != null) this.needs.set(`${use}/${origin}`, [use, origin]);
    }
}

// The engine's own settings a song and its tracks may give (bandroom/export/synthesizer.py), by Bandroom's name for
// each, with the managed engine's name for it (its system parameters: a reset of the system leaves them as they are).
const PART_SETTINGS = {
    gain: "gain",
    pan: "pan",
    key_shift: "keyShift",
    fine_tuning: "fineTune",
    interpolation: "interpolationType",
    retrigger: "monophonicRetrigger"
};
const SONG_SETTINGS = {
    ...PART_SETTINGS,
    pitch_based_key_shift: "pitchBasedKeyShift",
    custom_vibrato: "customVibrato",
    effects: "effectsEnabled",
    reverb_gain: "reverbGain",
    chorus_gain: "chorusGain",
    delay_gain: "gsDelayGain",
    variation_gain: "xgVariationGain"
};
// The one way of reading samples between their points that the managed engine (its InterpolationTypes) names otherwise.
const NEAREST = { ours: "nearest", engines: "nearestNeighbor" };

/**
 * Sets a schedule's `synthesizer` settings on a new instance, before its first message. Names it does not know fail.
 * `interpolations` is the engine's own InterpolationTypes, from whoever made the instance: this module loads no engine.
 */
export function setSynthesizer(synth, settings, interpolations) {
    setOwn(synth, null, settings?.song, interpolations);
    for (const [channel, given] of Object.entries(settings?.parts ?? {}))
        setOwn(synth, channel, given, interpolations);
}

/** Sets settings of the song (`channel` null) or of a channel, now. A channel's null follows the song's setting. */
function setOwn(synth, channel, given, interpolations) {
    const [target, names] = channel === null ? [synth, SONG_SETTINGS] : [synth.midiChannels[channel], PART_SETTINGS];
    for (const [name, value] of Object.entries(given ?? {})) {
        const known = names[name];
        const as = name === "interpolation" && value !== null ? interpolations[value === NEAREST.ours ? NEAREST.engines : value] : value;
        if (!known || as === undefined)
            throw new Error(`The synthesizer has no setting ${name}: ${value}`);
        target.setSystemParameter(known, as);
    }
}

/**
 * The same settings as the instance holds them, by the same names: { song, parts: [settings, …] }. A part's setting the
 * song's holds for it is null.
 */
export function heldSynthesizer(synth, interpolations) {
    const named = (value) => {
        const engines = Object.keys(interpolations).find((type) => interpolations[type] === value);
        return engines === NEAREST.engines ? NEAREST.ours : engines;
    };
    const read = (holder, names) =>
        Object.fromEntries(
            Object.entries(names).map(([name, known]) => {
                const value = holder.systemParameters[known];
                return [name, name === "interpolation" && value !== null ? named(value) : value];
            })
        );
    return { song: read(synth, SONG_SETTINGS), parts: synth.midiChannels.map((c) => read(c, PART_SETTINGS)) };
}
