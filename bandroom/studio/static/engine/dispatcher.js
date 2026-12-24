// The one ordered dispatcher of a Bandroom schedule, shared by the live worklet and the Node reader.
//
// The schedule is the build's: every message of the .mid bytes in its one total order, each with its tick and its
// seconds from the song's time map. The cursor converts those seconds to the instance's own frames once, delivers
// each complete tick group at its frame and moves the engine between groups. The song ends with its last group, where
// every track's End of Track is (layout.end): it ends when that group is delivered, at whatever frame.
// It parses no file, computes no tempo and keeps no clock: the frames it has serviced are its position.
// The cursor names no engine; `managedEngine` below is the only translation to one.
//
// Schedule: { messages: [{ tick, seconds, data, origin, binding }] }
// - messages: in the total order (tick; at one tick the conductor, then the file's track order; within a track
//   event_order). Ticks never decrease. The messages of one tick are one group; groups are numbered 0, 1, 2… in order.
// - data: the message as sent: status and data bytes of a channel message, F0 … F7 of a System Exclusive,
//   FF type bytes… of a meta event. A meta event stays in the schedule and is never delivered: a raw FF resets the
//   receiver.
// - origin: who sent it, as the schedule names it. binding: the bank of its use, on that use's CC0/CC32.
// - lacking: a channel message of a track whose sound cannot be played (its soundfont is missing, unreadable, another
//   file now, or none was kept): it stays in the schedule and is never delivered, so nothing is synthesized in its place.
// - mix: a controller message whose value is its track's mix level there (engine/__init__.py ``holds_mix``); the
//   dispatcher delivers it as any other, and the song processor reads where the mix is held from it (worklet.js).
//
// Host (given to the cursor):
// - deliver(message, group, index): one message (never a meta event, never a lacking one) with its group number and
//   schedule index.
// - delivered(group, tick, frame): optional, once every message of the group is delivered.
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
        const { messages } = schedule;
        this.messages = messages;
        this.sampleRate = sampleRate;
        this.host = host;
        // Each group's first message, tick and frame
        this.groupStart = [];
        this.groupTick = [];
        this.groupFrame = [];
        let tick = -Infinity;
        for (let i = 0; i < messages.length; i++) {
            const m = messages[i];
            if (m.tick === tick) continue;
            if (m.tick < tick)
                throw new Error(
                    `Schedule message ${i} is at tick ${m.tick}, after tick ${tick}`
                );
            tick = m.tick;
            this.groupStart.push(i);
            this.groupTick.push(tick);
            this.groupFrame.push(this.frameOf(m.seconds));
        }
        this.groupStart.push(messages.length);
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
        for (
            let i = this.groupStart[group];
            i < this.groupStart[group + 1];
            i++
        ) {
            const m = this.messages[i];
            if (m.data[0] !== META && !m.lacking) this.host.deliver(m, group, i);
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
 * Messages go to the first 16 parts at once, stamped with their group, origin and binding.
 * - render(left, right, offset, frames, channelOutputs): renders into the buffers. The engine adds to the buffers.
 *   Live play and the worklet's preparation move this way: actual elapsed samples.
 * - clock(frames): moves the engine's clock only, rendering nothing: the server's run, which reads no fact that
 *   depends on samples sounding.
 * A render moves the engine in spans of at most its block size (synth.maxBufferSize) from the call's start, so a span
 * ends where a call ends: at a group's frame, at an activation, at each render quantum played and at each preparation
 * slice. The engine decides what a time decides at that time's own sample, whatever span holds it (a voice's release,
 * render_voice.ts), so where the spans end changes no such decision: a history played after an activation anywhere and
 * the same history prepared reach the same releases, levels and holds. What the engine samples once per span (the
 * filter's and the pan's smoothing steps, an LFO's value, a delayed voice start of SFe) stays once per span, as in the
 * vendor.
 */
export function managedEngine(synth) {
    const block = synth.maxBufferSize;
    return {
        deliver(message, group) {
            synth.processMessage(message.data, 0, {
                time: synth.currentTime,
                origin: message.origin,
                binding: message.binding,
                group
            });
        },
        cut(onsetGroup) {
            synth.cut(onsetGroup);
        },
        render(left, right, offset, frames, channelOutputs) {
            for (let done = 0; done < frames; ) {
                const span = Math.min(block, frames - done);
                synth.process(left, right, offset + done, span, channelOutputs);
                done += span;
            }
        },
        clock(frames) {
            synth.currentTime += frames * synth.sampleTime;
        }
    };
}
