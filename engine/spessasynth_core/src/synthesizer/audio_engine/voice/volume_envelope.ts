// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): a released envelope above its sustain level can
// return to its decay or sustain from where it is (catchRelease, the re-damper of GM2 3.3.7). The release time is the
// one the voice decided (Voice.releaseTimecents), and the envelope keeps the release it runs, so a later decision is
// compared with that release (fallsFaster), not with the release generator as it is now. The release starts at its own
// sample inside the block about to be processed (startRelease's offset), from the level the envelope has there, and
// the stage at a time is decided by one rule for the release and the blocks (stageAt), so neither the level a release
// leaves nor anything decided on it later depends on where the blocks end.
import {
    CENTIBEL_LOOKUP_TABLE,
    MIN_CENTIBELS,
    rawTimecentsToSeconds,
    timecentsToSeconds
} from "./unit_converter";
import type { Voice } from "./voice";
import { GeneratorTypes } from "../../../soundbank/basic_soundbank/generator_types";

/**
 * Volume_envelope.ts
 * purpose: applies a volume envelope for a given voice
 *
 * For performance reasons, cbAttenuationToGain is inlined here.
 */

// The engine's silence level (96 dB), the FluidSynth convention.
// The SF2 spec times decay and release against 100 dB.
const CB_SILENCE = 960;
const PERCEIVED_CB_SILENCE = 900;

/**
 * VOL ENV STATES:
 * 0 - delay
 * 1 - attack
 * 2 - hold/peak
 * 3 - decay
 * 4 - decay 2 (SFe, runs between decay and sustain)
 * 5 - sustain
 * release indicates by isInRelease property
 */
type VolumeEnvelopeState = 0 | 1 | 2 | 3 | 4 | 5;

export class VolumeEnvelope {
    /**
     * The target gain for the current rendering block.
     */
    public outputGain = 0;
    /**
     * If the delay and attack round to zero samples, so the first block starts at the peak instead of fading in.
     */
    public startsAtPeak = false;
    /**
     * The current attenuation of the envelope in cB.
     */
    public attenuationCb: number = CB_SILENCE;
    /**
     * The current stage of the volume envelope.
     */
    public state: VolumeEnvelopeState = 0;
    /**
     * The sample rate in Hz.
     */
    private readonly sampleRate: number;

    /**
     * The sample count between updates of the volume envelope.
     * Since the volume envelope calculation runs once per rendering quantum,
     * this is effectively the buffer size.
     */
    private readonly updateInterval: number;
    /**
     * The envelope's current time in samples.
     */
    private sampleTime = 0;
    /**
     * The cB attenuation of the envelope when it entered the release stage.
     */
    private releaseStartCb: number = CB_SILENCE;
    /**
     * The time in samples when the release stage started, relative to the start of the envelope.
     */
    private releaseStartTimeSamples = 0;
    /**
     * The attack duration in samples.
     */
    private attackDuration = 0;
    /**
     * The decay duration in samples.
     */
    private decayDuration = 0;
    /**
     * The release duration in samples.
     */
    private releaseDuration = 0;
    /**
     * The release time in samples of the running release over the full range, from its start to silence: its rate.
     */
    private releaseRampSamples = 0;
    /**
     * The voice's sustain amount in cB.
     */
    private sustainCb = 0;
    /**
     * The second decay duration in samples.
     */
    private decay2Duration = 0;
    /**
     * The level the second decay ends on in cB. Equal to sustainCb without a second decay.
     */
    private sustain2Cb = 0;
    /**
     * The time in samples to the end of delay stage, relative to the start of the envelope.
     */
    private delayEnd = 0;
    /**
     * The time in samples to the end of attack stage, relative to the start of the envelope.
     */
    private attackEnd = 0;
    /**
     * The time in samples to the end of hold stage, relative to the start of the envelope.
     */
    private holdEnd = 0;
    /**
     * The time in samples to the end of decay stage, relative to the start of the envelope.
     */
    private decayEnd = 0;
    /**
     * The time in samples to the end of the second decay stage, relative to the start of the envelope.
     */
    private decay2End = 0;

    /**
     * If the volume envelope has ever entered the release phase.
     * @private
     */
    private enteredRelease = false;

    /**
     * If sustain stage is silent,
     * then we can turn off the voice when it is silent.
     * We can't do that with modulated as it can silence the volume and then raise it again, and the voice must keep playing.
     */
    private canEndOnSilentSustain = false;

    /**
     * @param sampleRate Hz
     * @param bufferSize samples
     */
    public constructor(sampleRate: number, bufferSize: number) {
        this.sampleRate = sampleRate;
        this.updateInterval = bufferSize;
    }

    /**
     * Starts the release phase in the envelope.
     * @param voice the voice this envelope belongs to.
     * @param offset where the release starts in the block about to be processed, in samples from its start: the
     * release's own sample (renderVoice). 0 for a release that starts again at an event (Voice.releaseVoice), which
     * is always at a block's start.
     */
    public startRelease(voice: Voice, offset = 0) {
        // The release starts at its own sample
        this.releaseStartTimeSamples = this.sampleTime + offset;

        // The release this envelope runs from now on, kept until it starts again
        this.releaseRampSamples = this.releaseSamples(voice.releaseTimecents);
        this.releaseDuration = this.releaseRampSamples;

        if (this.enteredRelease) {
            // The envelope is already in release, but we request an update
            // This can happen with exclusiveClass for example
            // Don't compute the releaseStartCb as it's tracked in attenuationCb (at an event, the level now)
            this.releaseStartCb = this.attenuationCb;
        } else {
            // The envelope now enters the release phase from the level it has at the release's sample, in the stage
            // it is in there (stageAt, as the blocks decide it)
            // Compute that gain level in decibel attenuation

            // The decay keeps the duration it started with, so the level here is the one that was playing
            const sustainCb = Math.max(0, Math.min(CB_SILENCE, this.sustainCb));

            switch (this.stageAt(this.releaseStartTimeSamples)) {
                case 0: {
                    // Delay phase: no sound is produced
                    this.releaseStartCb = CB_SILENCE;
                    break;
                }

                case 1: {
                    // Attack phase: get linear gain of the attack phase when release started
                    // And turn it into db as we're ramping the db up linearly
                    // (to make volume go down exponentially)
                    // Attack is linear (in gain) so we need to do get db from that
                    const elapsed =
                        1 -
                        (this.attackEnd - this.releaseStartTimeSamples) /
                            this.attackDuration;
                    // Calculate the gain that the attack would have, so
                    // Turn that into cB
                    this.releaseStartCb = 200 * Math.log10(elapsed) * -1;
                    break;
                }

                case 2: {
                    this.releaseStartCb = 0;
                    break;
                }

                case 3: {
                    this.releaseStartCb =
                        (1 -
                            (this.decayEnd - this.releaseStartTimeSamples) /
                                this.decayDuration) *
                        sustainCb;
                    break;
                }

                case 4: {
                    this.releaseStartCb =
                        (1 -
                            (this.decay2End - this.releaseStartTimeSamples) /
                                this.decay2Duration) *
                            (this.sustain2Cb - sustainCb) +
                        sustainCb;
                    break;
                }

                case 5: {
                    this.releaseStartCb = this.sustain2Cb;
                    break;
                }
            }
            this.releaseStartCb = Math.max(
                0,
                Math.min(this.releaseStartCb, CB_SILENCE)
            );
            this.attenuationCb = this.releaseStartCb;
        }
        this.enteredRelease = true;

        // Release: sf spec page 35: the time is for change from attenuation to -100dB.
        // We use CB_SILENCE (96 dB) as the full range instead.
        // Calculate the real time
        // (changing from release start to silence instead of from peak to silence)
        const releaseFraction = (CB_SILENCE - this.releaseStartCb) / CB_SILENCE;
        this.releaseDuration *= releaseFraction;
        // Voice may be off instantly
        // Testcase: mono mode
        if (this.releaseStartCb >= PERCEIVED_CB_SILENCE) {
            voice.isActive = false;
        }
    }

    /**
     * If a release with the given time, started now from the current level, falls faster than the release this
     * envelope runs. The running release is the one captured when it last started (startRelease), whatever the
     * release generator became since; both are taken within the envelope's bounds (releaseSamples).
     * There is none to compare before the release begins.
     * @param timecents the release time in timecents.
     */
    public fallsFaster(timecents: number) {
        return (
            this.enteredRelease &&
            this.releaseSamples(timecents) < this.releaseRampSamples
        );
    }

    /**
     * The damper caught the release (GM2 3.3.7, recommended practice): if the level is greater than the sustain level,
     * the envelope switches back to the decay (or the second decay) from the level where it is, and holds the sustain
     * after it. Otherwise nothing changes.
     * A release that was requested but has not begun leaves the envelope where it is.
     * @returns If the envelope was caught.
     */
    public catchRelease() {
        // The level of the last processed block
        const level = this.attenuationCb;
        if (level >= this.sustain2Cb) return false;
        if (!this.enteredRelease) return true;
        this.enteredRelease = false;
        const now = this.sampleTime;
        this.delayEnd = Math.min(this.delayEnd, now);
        this.attackEnd = Math.min(this.attackEnd, now);
        this.holdEnd = Math.min(this.holdEnd, now);
        if (level < this.sustainCb) {
            // On the first decay, which ramps linearly from 0 to sustainCb
            this.decayEnd = now + this.decayDuration * (1 - level / this.sustainCb);
            this.decay2End = this.decayEnd + this.decay2Duration;
            this.state = 3;
        } else {
            // On the second decay, which ramps linearly from sustainCb to sustain2Cb
            this.decayEnd = Math.min(this.decayEnd, now);
            this.decay2End =
                now +
                this.decay2Duration *
                    (1 -
                        (level - this.sustainCb) /
                            (this.sustain2Cb - this.sustainCb));
            this.state = 4;
        }
        return true;
    }

    /**
     * Initialize the volume envelope
     * @param voice The voice this envelope belongs to
     */
    public init(voice: Voice) {
        this.enteredRelease = false;
        this.state = 0;
        this.sampleTime = 0;
        this.outputGain = 0;
        /* Voices are recycled, so the envelope has to start from its initial
         * values rather than from wherever the previous note left it.
         */
        this.attenuationCb = CB_SILENCE;
        this.releaseStartCb = CB_SILENCE;
        this.releaseStartTimeSamples = 0;
        this.releaseDuration = 0;
        this.releaseRampSamples = 0;
        // Calculate absolute times (they can change so we have to recalculate every time
        this.sustainCb = Math.min(
            CB_SILENCE,
            voice.modulatedGenerators[GeneratorTypes.sustainVolEnv]
        );
        this.sustain2Cb = Math.max(
            0,
            Math.min(
                CB_SILENCE,
                this.sustainCb +
                    voice.modulatedGenerators[GeneratorTypes.sustain2VolEnv]
            )
        );
        this.canEndOnSilentSustain = this.sustain2Cb >= PERCEIVED_CB_SILENCE;

        // Calculate durations
        this.attackDuration = this.timecentsToSamples(
            voice.modulatedGenerators[GeneratorTypes.attackVolEnv]
        );

        // Decay: sf spec page 35: the time is for change from attenuation to -100dB.
        // We use CB_SILENCE (96 dB) as the full range instead.
        // Calculate the real time
        // (changing from attenuation to sustain instead of to silence)
        const keyNumAddition =
            (60 - voice.targetKey) *
            voice.modulatedGenerators[GeneratorTypes.keyNumToVolEnvDecay];
        const fraction = this.sustainCb / CB_SILENCE;
        this.decayDuration =
            this.rawTimecentsToSamples(
                voice.modulatedGenerators[GeneratorTypes.decayVolEnv] +
                    keyNumAddition
            ) * fraction;

        // Calculate absolute end times for the values
        this.delayEnd = this.timecentsToSamples(
            voice.modulatedGenerators[GeneratorTypes.delayVolEnv]
        );
        this.attackEnd = this.attackDuration + this.delayEnd;
        // Only an instant time (-32768) for both gets here, anything above plays as -12000 at least (1 ms)
        this.startsAtPeak = this.attackEnd === 0;

        // Make sure to take keyNumToVolEnvHold into account!
        const holdExcursion =
            (60 - voice.targetKey) *
            voice.modulatedGenerators[GeneratorTypes.keyNumToVolEnvHold];
        // -32768 is no hold, the key excursion included.
        // Otherwise, the hold is clamped at -12000 before the excursion
        const hold = voice.modulatedGenerators[GeneratorTypes.holdVolEnv];
        this.holdEnd =
            (hold <= -32_768
                ? 0
                : this.rawTimecentsToSamples(
                      Math.max(-12_000, hold) + holdExcursion
                  )) + this.attackEnd;

        this.decayEnd = this.decayDuration + this.holdEnd;

        // Decay 2 uses the same rate convention (scaled against CB_SILENCE) and key scaling as decay
        this.decay2Duration =
            this.rawTimecentsToSamples(
                voice.modulatedGenerators[GeneratorTypes.decay2VolEnv] +
                    keyNumAddition
            ) *
            (Math.abs(this.sustain2Cb - this.sustainCb) / CB_SILENCE);
        this.decay2End = this.decay2Duration + this.decayEnd;

        // If the voice has no attack or delay time, set current db to peak
        if (this.attackEnd <= this.updateInterval) {
            // This.attenuationCb = this.attenuationTarget;
            this.state = 2;
        }
    }

    /**
     * Calculates the gain value for the last sample in the block and writes it to `outputGain`.
     * Essentially we use approach of 96 dB (CB_SILENCE) is silence, 0dB is peak.
     * @param sampleCount the amount of samples in the block to advance the envelope by.
     * @param gainTarget the gain to apply.
     * @returns if the voice is still active (false once the envelope has finished).
     */
    public process(sampleCount: number, gainTarget: number): boolean {
        const {
            releaseStartTimeSamples,
            releaseStartCb,
            releaseDuration,
            attackEnd,
            attackDuration,
            decayEnd,
            decayDuration,
            sustainCb,
            decay2End,
            decay2Duration,
            sustain2Cb
        } = this;
        // Advance time by the entire block to calculate the last sample's gain
        const sampleTime = (this.sampleTime += sampleCount);

        if (this.enteredRelease) {
            // How much time has passed since release was started?
            const elapsedRelease = sampleTime - releaseStartTimeSamples;
            const cbDifference = CB_SILENCE - releaseStartCb;

            // Linearly ramp down decibels
            this.attenuationCb =
                (elapsedRelease / releaseDuration) * cbDifference +
                releaseStartCb;
            this.outputGain =
                CENTIBEL_LOOKUP_TABLE[
                    (this.attenuationCb - MIN_CENTIBELS) | 0
                ] * gainTarget;
            return this.attenuationCb < PERCEIVED_CB_SILENCE;
        }
        // The stage at the block's last sample, by the same rule as the release's (stageAt)
        switch ((this.state = this.stageAt(sampleTime))) {
            case 0: {
                // Delay phase: no sound is produced
                this.attenuationCb = CB_SILENCE;
                this.outputGain = 0;
                return true;
            }
            case 1: {
                // Attack phase: ramp from 0 to attenuation
                // Set current attenuation to peak as its invalid during this phase
                this.attenuationCb = 0;
                // Special case: linear gain ramp instead of linear db ramp
                const linearGain =
                    1 - (attackEnd - sampleTime) / attackDuration;
                this.outputGain = linearGain * gainTarget;
                return true;
            }
            case 2: {
                // Hold/peak phase: stay at max volume
                // Peak, no attenuation
                this.attenuationCb = 0;
                this.outputGain = gainTarget;
                return true;
            }
            case 3: {
                // Decay phase: linear centibel ramp down to sustain
                this.attenuationCb =
                    (1 - (decayEnd - sampleTime) / decayDuration) * sustainCb;
                this.outputGain =
                    gainTarget *
                    CENTIBEL_LOOKUP_TABLE[
                        (this.attenuationCb - MIN_CENTIBELS) | 0
                    ];
                return true;
            }
            case 4: {
                // Decay 2 phase: linear centibel ramp from sustain to sustain 2
                this.attenuationCb =
                    (1 - (decay2End - sampleTime) / decay2Duration) *
                        (sustain2Cb - sustainCb) +
                    sustainCb;
                this.outputGain =
                    gainTarget *
                    CENTIBEL_LOOKUP_TABLE[
                        (this.attenuationCb - MIN_CENTIBELS) | 0
                    ];
                return true;
            }
            case 5: {
                // Sustain phase: stay at sustain
                if (
                    this.canEndOnSilentSustain &&
                    sustain2Cb >= PERCEIVED_CB_SILENCE
                ) {
                    // Make sure to fill with silence
                    // https://github.com/spessasus/spessasynth_core/issues/57
                    this.attenuationCb = CB_SILENCE;
                    this.outputGain = 0;
                    return false;
                }

                this.attenuationCb = sustain2Cb;
                this.outputGain =
                    gainTarget *
                    CENTIBEL_LOOKUP_TABLE[(sustain2Cb - MIN_CENTIBELS) | 0];
                return true;
            }
        }
    }

    /**
     * The stage the envelope is in at a time in samples from its start, before any release: from the stage it last
     * reached, each stage lasts until its end. The one rule for a block's last sample (process) and for a release's
     * own sample (startRelease).
     * @param time the time in samples, at or after the last processed block's end.
     */
    private stageAt(time: number): VolumeEnvelopeState {
        switch (this.state) {
            case 0:
                if (time < this.delayEnd) return 0;
            // Fallthrough
            case 1:
                if (time < this.attackEnd) return 1;
            // Fallthrough
            case 2:
                if (time < this.holdEnd) return 2;
            // Fallthrough
            case 3:
                if (time < this.decayEnd) return 3;
            // Fallthrough
            case 4:
                if (time < this.decay2End) return 4;
            // Fallthrough
            default:
                return 5;
        }
    }

    private timecentsToSamples(tc: number) {
        return Math.floor(timecentsToSeconds(tc) * this.sampleRate);
    }

    /**
     * A release time in samples over the full range, within the envelope's bounds.
     * @param timecents the release time in timecents.
     */
    private releaseSamples(timecents: number) {
        // Min is set to -7200 to prevent clicks
        return this.rawTimecentsToSamples(Math.max(-7200, timecents));
    }

    // No clamp
    private rawTimecentsToSamples(tc: number) {
        return Math.max(
            0,
            Math.floor(rawTimecentsToSeconds(tc) * this.sampleRate)
        );
    }
}
