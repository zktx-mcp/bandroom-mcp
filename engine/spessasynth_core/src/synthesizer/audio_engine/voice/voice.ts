/**
 * Voice.ts
 * purpose: prepares Voices from sample and generator data
 */
// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): a voice realizes one accepted note (`note`, the
// only voice-to-note link), the damper flag `isHeld` is removed because holds are decided on the note, a glide is
// active for a positive duration and keeps its own start time (`portamentoStartTime`), an exclusive class is
// scoped to the preset of its zone (`exclusiveScope`), and a released voice can be caught again (`catchRelease`).
// Every decision that releases the voice goes through `releaseVoice`: the release starts at the earliest time decided
// for it, at that time's own sample, and once it runs only a cut falling faster than the envelope's running release
// changes it.
import { VoiceFilter } from "./voice_filter";
import type { AcceptedNote } from "../channel/accepted_note";
import type { SynthesizerPatch } from "../../types";
import { VolumeEnvelope } from "./volume_envelope";
import {
    MOD_ENV_2_GENERATORS,
    MOD_ENV_GENERATORS,
    ModulationEnvelope
} from "./modulation_envelope";
import {
    GENERATORS_AMOUNT,
    GeneratorTypes
} from "../../../soundbank/basic_soundbank/generator_types";
import { MIN_EXCLUSIVE_LENGTH, MIN_NOTE_LENGTH } from "../synth_constants";
import type { WavetableOscillator } from "./wavetable_oscillator/wavetable_oscillator";
import { LinearOscillator } from "./wavetable_oscillator/linear";
import { NearestOscillator } from "./wavetable_oscillator/nearest";
import { HermiteOscillator } from "./wavetable_oscillator/hermite";
import { SincOscillator } from "./wavetable_oscillator/sinc";
import { type InterpolationType } from "../../enums";
import { DEFAULT_GLOBAL_SYSTEM_PARAMETERS } from "../parameters/system";
import type { VoiceModulator } from "./voice_modulator";

const EXCLUSIVE_CUTOFF_TIME = -2320;
/**
 * The release time of a kill or a mute, in timecents: very short (the volume envelope clamps it to its shortest).
 */
const KILL_CUTOFF_TIME = -12_000;

/**
 * Looping mode of the sample.
 * 0 - no loop.
 * 1 - loop.
 * 2 - UNOFFICIAL: polyphone 2.4 added start on release.
 * 3 - loop then play when released.
 * 4 - SFe: alternating loop, forward and back.

 */
export type SampleLoopingMode = 0 | 1 | 2 | 3 | 4;

/**
 * Voice represents a single instance of the
 * SoundFont2 synthesis model.
 * That is:
 * A wavetable oscillator (sample)
 * A volume envelope (volEnv)
 * A modulation envelope (modEnv)
 * Generators (generators and modulatedGenerators)
 * Modulators (modulators)
 * And MIDI params such as channel, MIDI note, velocity
 */
export class Voice {
    /**
     * All oscillators currently available to the voice.
     */
    public readonly oscillators: Record<
        InterpolationType,
        WavetableOscillator
    > = [
        new LinearOscillator(),
        new NearestOscillator(),
        new HermiteOscillator(),
        new SincOscillator(false),
        new SincOscillator(true)
    ];

    /**
     * The oscillator currently used by this voice.
     */
    public wavetable: WavetableOscillator =
        this.oscillators[DEFAULT_GLOBAL_SYSTEM_PARAMETERS.interpolationType];

    /**
     * Lowpass filter applied to the voice.
     */
    public readonly filter: VoiceFilter;

    /**
     * The unmodulated (copied to) generators of the voice.
     */
    public readonly generators = new Int16Array(GENERATORS_AMOUNT);

    /**
     * The generators in real-time, affected by modulators.
     * This is used during rendering.
     */
    public readonly modulatedGenerators = new Int16Array(GENERATORS_AMOUNT);

    /**
     * The voice's modulators.
     */
    public modulators = new Array<VoiceModulator>();

    /**
     * The current values for the respective modulators.
     * If there are more modulators, the array must be resized.
     */
    public modulatorValues = new Float64Array(64);

    /**
     * Modulation envelope.
     */
    public readonly modEnv = new ModulationEnvelope(MOD_ENV_GENERATORS);

    /**
     * The second modulation envelope (SFe).
     */
    public readonly modEnv2 = new ModulationEnvelope(MOD_ENV_2_GENERATORS);

    /**
     * Volume envelope.
     */
    public readonly volEnv;

    /**
     * Priority of the voice. Used for stealing.
     */
    public priority = 0;

    /**
     * If the voice is currently active.
     * If not, it can be used.
     */
    public isActive = false;

    /**
     * Indicates if the voice is in the release phase.
     */
    public isInRelease = false;

    /**
     * The accepted note this voice realizes. Holds, releases and transfers are decided on the note.
     * This is the only link between a voice and a note: setup sets it, a Portamento Control take-over moves it,
     * and the note keeps no reference to its voices. An active voice naming a note realizes that note.
     */
    public note: AcceptedNote | undefined = undefined;

    /**
     * MIDI channel number of the voice.
     */
    public channel = 0;

    /**
     * Grouping voices for specific Note On messages.
     * Used for overlapping Note Ons.
     */
    public noteID = 0;

    /**
     * MIDI note number of the voice.
     * Direct number from the Note On message and is
     * used for Note Off and external parameters:
     * MTS and Per note Pitch Wheel.
     */
    public midiNote = 0;

    /**
     * Target key of the voice.
     * This is the effective MIDI note number,
     * used to calculate scale tuning and envelope times,
     * and can be overridden by generators.
     * It is also used for the octave tuning and as the portamento target.
     */
    public targetKey = 0;

    /**
     * MIDI Velocity of the voice.
     * This can be overridden by generators and is the effective velocity.
     * MIDI Note On velocity is only used for zone filtering.
     */
    public velocity = 0;

    /**
     * The root key of the voice.
     */
    public rootKey = 0;

    /**
     * Linear gain of the voice.
     */
    public gainModifier = 1;

    /**
     * Looping mode of the sample:
     * 0 - no loop
     * 1 - loop
     * 2 - UNOFFICIAL: polyphone 2.4 added start on release
     * 3 - loop then play when released
     */
    public loopingMode: SampleLoopingMode = 0;

    /**
     * Start time of the voice, absolute.
     */
    public startTime = 0;

    /**
     * Start time of the release phase, absolute.
     */
    public releaseStartTime = Infinity;

    /**
     * Current tuning in cents.
     */
    public tuningCents = 0;

    /**
     * Current calculated tuning. (as in ratio)
     */
    public tuningRatio = 1;

    /**
     * From -500 to 500. Used for smoothing.
     */
    public currentPan = 0;

    /** The layer's pitch at the commanded origin, relative to its root. */
    public portamentoFromCents = 0;

    /**
     * Duration of the linear glide, in seconds.
     */
    public portamentoDuration = 0;

    /**
     * When the glide starts, absolute. A voice taken over by Portamento Control glides from the take-over.
     */
    public portamentoStartTime = 0;

    /**
     * From -500 to 500, where zero means disabled (use the channel pan). Used for random pan.
     */
    public overridePan = 0;

    /**
     * In cents.
     */
    public pitchOffset = 0;

    /**
     * Reverb gain of the voice, used for drum parts, otherwise 1.
     */
    public reverbGain = 1;

    /**
     * Chorus gain of the voice, used for drum parts, otherwise 1.
     */
    public chorusGain = 1;

    /**
     * Delay/variation gain of the voice, used for drum parts, otherwise 1.
     */
    public variationGain = 1;

    /**
     * SF2 exclusive class number for hi-hats etc.
     */
    public exclusiveClass = 0;

    /**
     * The preset whose zone the voice plays, which scopes its exclusive class.
     */
    public exclusiveScope: SynthesizerPatch | undefined = undefined;

    /**
     * The name of the sample of the zone the voice plays, for the records.
     */
    public sampleName = "";

    /**
     * In timecents, where zero means disabled (use the modulatedGenerators table).
     * Used for exclusive notes and killing notes.
     */
    public overrideReleaseVolEnv = 0;

    // Vibrato LFO data
    public vibLfoPhase = 0;
    public vibLfoStartTime = 0;
    // Fade in time in seconds, 0 means no fade
    public vibLfoFade = 0;
    // Mod LFO data
    public modLfoPhase = 0;
    public modLfoStartTime = 0;
    public modLfoFade = 0;

    public constructor(sampleRate: number, bufferSize: number) {
        this.volEnv = new VolumeEnvelope(sampleRate, bufferSize);
        this.filter = new VoiceFilter(sampleRate);
    }

    /**
     * The release time in timecents the volume envelope takes when its release starts (VolumeEnvelope.startRelease):
     * the cut decided for the voice, or the voice's own (its release generator at that moment).
     */
    public get releaseTimecents() {
        return (
            this.overrideReleaseVolEnv ||
            this.modulatedGenerators[GeneratorTypes.releaseVolEnv]
        );
    }

    /**
     * Releases the voice as exclusiveClass, with a nearly instant release time (releaseVoice).
     * @param currentTime the current time in seconds.
     * @param minExclusiveLength minimum note length in seconds.
     */
    public exclusiveRelease(
        currentTime: number,
        minExclusiveLength = MIN_EXCLUSIVE_LENGTH
    ) {
        this.releaseVoice(currentTime, minExclusiveLength, EXCLUSIVE_CUTOFF_TIME);
    }

    /**
     * Stops the voice nearly instantly, a kill or a mute (releaseVoice).
     * @param currentTime the current time in seconds.
     * @param minNoteLength minimum note length in seconds.
     */
    public killRelease(currentTime: number, minNoteLength = MIN_NOTE_LENGTH) {
        this.releaseVoice(currentTime, minNoteLength, KILL_CUTOFF_TIME);
    }

    /**
     * Releases the voice. The release phase starts at the release time's own sample, in the render whose block holds
     * it (renderVoice), whatever the block's ends; the time is pushed back if the note would be shorter than the
     * minimum length.
     *
     * Every decision that releases the voice comes here (a key, a pedal, a stop, a kill, an exclusive class or group
     * of a later attack, a mute), in the order it is received:
     * - The release starts at the earliest time decided for it. The minimum length bounds when a decision may start a
     *   release, so a later decision never postpones one already decided.
     * - A cut (a kill, a mute, an exclusive class or group) gives its release time, and of several cuts the shortest
     *   holds (overrideReleaseVolEnv). The envelope takes it when the release starts. A voice cut is not caught again
     *   by the re-damper (catchRelease).
     * - Once the release runs, the envelope's own running release decides: a cut that falls faster than it
     *   (VolumeEnvelope.fallsFaster) continues the release from its current level now, any other leaves it as it runs.
     *   The release generator as it is now (a controller since the release began) does not take part. The start of
     *   the release and the modulation envelopes stay as they began.
     * Only the re-damper takes a release back, and a voice set up for a new note starts with none (setup).
     * @param currentTime the current time in seconds.
     * @param minNoteLength minimum note length in seconds.
     * @param releaseTime the release time in timecents of a cut, 0 for the voice's own.
     */
    public releaseVoice(
        currentTime: number,
        minNoteLength = MIN_NOTE_LENGTH,
        releaseTime = 0
    ) {
        if (releaseTime !== 0) {
            const decided = this.overrideReleaseVolEnv;
            this.overrideReleaseVolEnv =
                decided === 0 ? releaseTime : Math.min(decided, releaseTime);
        }
        if (this.isInRelease) {
            if (releaseTime !== 0 && this.volEnv.fallsFaster(releaseTime))
                this.volEnv.startRelease(this);
            return;
        }
        const start = Math.max(currentTime, this.startTime + minNoteLength);
        if (start < this.releaseStartTime) this.releaseStartTime = start;
    }

    /**
     * Catches a released voice again (the re-damper, GM2 3.3.7): when its level is above the sustain level of its
     * volume envelope, the envelopes return to their decay or sustain from where they are and the release is
     * cancelled. A voice ended by a kill or an exclusive class is not caught.
     * @param currentTime the current time in seconds.
     * @returns If the voice was caught.
     */
    public catchRelease(currentTime: number) {
        if (
            this.overrideReleaseVolEnv !== 0 ||
            !Number.isFinite(this.releaseStartTime)
        )
            return false;
        if (!this.volEnv.catchRelease()) return false;
        if (this.isInRelease) {
            // The modulation envelopes read the release start of the voice, so they go back before it is cleared
            this.modEnv.catchRelease(this, currentTime);
            this.modEnv2.catchRelease(this, currentTime);
            // Looping mode 3 stops looping on release
            if (this.loopingMode === 3) this.wavetable.isLooping = true;
        }
        this.isInRelease = false;
        this.releaseStartTime = Infinity;
        return true;
    }

    public setup(
        currentTime: number,
        channel: number,
        midiNote: number,
        note: AcceptedNote
    ) {
        // Remember to add new values here!!!
        // Clear state
        this.isActive = true;
        this.isInRelease = false;
        this.note = note;
        this.releaseStartTime = Infinity;
        this.overrideReleaseVolEnv = 0;
        this.portamentoDuration = 0;
        this.portamentoFromCents = 0;
        this.exclusiveScope = undefined;
        // A reused voice starts with a matching pitch and ratio.
        this.tuningCents = 0;
        this.tuningRatio = 1;
        // Important, these start at 1/4 way there!
        this.vibLfoPhase = 0.25;
        this.modLfoPhase = 0.25;

        // Set parameters
        this.startTime = currentTime;
        this.channel = channel;
        this.midiNote = midiNote;
        this.noteID = note.id;
        // The delayed start (SFe) is added by the caller, which moves the glide start with it
        this.portamentoStartTime = currentTime;
    }
}
