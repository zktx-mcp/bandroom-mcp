// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): a positive duration activates a glide.
// Its progress is measured from `voice.portamentoStartTime`, so a taken-over voice
// glides from the take-over. A voice whose owner (the origin of its note) is muted renders with gain 0 on its dry
// output and its effect sends alike (SpessaSynthProcessor.setMutedOrigins). A voice takes the channel tuning of the
// role its note was accepted in (rhythm or melodic), not the part's current role. A release starts at its own sample
// in the block (the envelopes from the level they have there, looping modes 2 and 3 there), not at the start of the
// first block at or after it; everything else runs as before, once per block.
// The pan index (getPanIndex), the send levels (computeSendLevels) and the mix into the dry output and the sends
// (mixVoiceSendBuffer) are functions that take no channel, so a sound of no channel, a saved vocal line, goes through the
// same ones as the voices (centered_sound.ts). They hold the upstream code of commit
// 961d979e9e70f8dbcaa538f746a1ee6481fa35dc unchanged but for that; what belongs to a voice or its channel stays in
// renderVoice: the pan's smoothing and override, the drum gains and the insertion effects that take the sends' place.
// When upgrading, compare upstream's renderVoice from "Pan" to the voice send buffers, mixVoiceSendBuffer, sendToMono
// and sendToStereo with these, and carry each change into them rather than into a second copy; then go through what
// centered_sound.ts lists.
import type { SpessaSynthProcessor } from "../../processor";
import { absCentsToHz, cbAttenuationToGain } from "../voice/unit_converter";
import type { Voice } from "../voice/voice";
import type { MIDIChannel } from "./midi_channel";
import { destinationCents } from "./note_on";
import { GeneratorTypes } from "../../../soundbank/basic_soundbank/generator_types";
import { MIDIControllers } from "../../../midi/enums";
import {
    MATRIX_CHANNEL_ROW,
    MATRIX_DESTINATION_COUNT
} from "./controller_matrix";
import { MatrixDestinations } from "./enums";
import { GS_SENDS_GAIN } from "../synth_constants";

const TWO_PI = Math.PI * 2;

const HALF_PI = Math.PI / 2;

/**
 * The maximum number of voice send buffers per channel.
 * Voices that don't fit are mixed directly in renderVoice() with the shared processor buffer.
 */
const MAX_VOICE_SEND_BUFFERS = 16;

const MIN_PAN = -500;
const MAX_PAN = 500;
const PAN_RESOLUTION = MAX_PAN - MIN_PAN;

// Initialize pan lookup tables
const panTableLeft = new Float32Array(PAN_RESOLUTION + 1);
const panTableRight = new Float32Array(PAN_RESOLUTION + 1);
for (let pan = MIN_PAN; pan <= MAX_PAN; pan++) {
    // Normalize to 0-1
    const realPan = (pan - MIN_PAN) / PAN_RESOLUTION;
    const tableIndex = pan - MIN_PAN;
    panTableLeft[tableIndex] = Math.cos(HALF_PI * realPan);
    panTableRight[tableIndex] = Math.sin(HALF_PI * realPan);
}

// The resonance gain reduction 10^(-q / 400) for every initialFilterQ (0 to 960 cB, always whole)
const resonanceGainTable = new Float32Array(961);
for (let q = 0; q <= 960; q++) resonanceGainTable[q] = Math.pow(10, -q / 400);

/**
 * Computes the LFO value for the given phase.
 * All waveforms are at zero and rising at the default start phase of 0.25.
 * @param phase the LFO phase, from 0 to 1.
 * @param waveform 0 for triangle, 1 for sawtooth, 2 for sine, 3 for square.
 * @returns the LFO value, from -1 to 1.
 */
function getLfoValue(phase: number, waveform: number) {
    if (waveform === 3) {
        // Square, high for the first half of the cycle from the default start
        return phase >= 0.25 && phase < 0.75 ? 1 : -1;
    }
    if (waveform === 2) {
        // Sine
        return Math.sin(TWO_PI * (phase - 0.25));
    }
    if (waveform === 1) {
        // Rising sawtooth
        const p = phase + 0.25;
        return 2 * (p >= 1 ? p - 1 : p) - 1;
    }
    // Triangle
    return 1 - 4 * Math.abs(phase - 0.5);
}

/**
 * Renders a voice into one of the channel's voice send buffers,
 * which are later mixed into the stereo output and the effect sends.
 * @param voice the voice to render
 * @param timeNow current time in seconds
 * @param sampleCount the number of samples to render (the buffers are 0-based, so no offset is needed)
 */
export function renderVoice(
    this: MIDIChannel,
    voice: Voice,
    timeNow: number,
    sampleCount: number
) {
    // Delayed voice start (SFe): nothing runs until the voice starts
    if (timeNow < voice.startTime) return;
    const core = this.synthCore;
    const sampleRate = core.sampleRate;
    // The release starts at its own sample: the one its decided time falls on, counted in whole samples of the
    // synthesizer's time, in this block (the block's first when it is due already). The blocks end where the calls and
    // the events end them, so a release started at a block's start would start, and leave the level the re-damper and
    // a later restart decide on, at a time that depends on them. Sample of the release in this block, or sampleCount
    // when it does not start in it
    let releaseAt = sampleCount;
    if (!voice.isInRelease) {
        const due =
            Math.round(voice.releaseStartTime * sampleRate) -
            Math.round(timeNow * sampleRate);
        if (due < sampleCount) {
            // Release the voice here
            releaseAt = Math.max(0, due);
            voice.isInRelease = true;
            voice.volEnv.startRelease(voice, releaseAt);
            voice.modEnv.startRelease(voice);
            voice.modEnv2.startRelease(voice);
        }
    }

    // Important sanity check, as we may disable the voice now
    // Testcase: mono mode with chords
    if (!voice.isActive) return;

    const modulated = voice.modulatedGenerators;

    // CALCULATION START
    // TUNING
    let cents = destinationCents.call(this, voice);
    if (voice.portamentoDuration > 0) {
        const elapsed = Math.min(
            (timeNow - voice.portamentoStartTime) / voice.portamentoDuration,
            1
        );
        cents -= (cents - voice.portamentoFromCents) * (1 - elapsed);
    }
    cents += voice.pitchOffset + modulated[GeneratorTypes.fineTune] +
        (voice.note?.rhythm ? this.rhythmTuning : this.melodicTuning);

    // Low pass excursion with LFO and mod envelope
    let lowpassExcursion = 0;
    let volumeExcursionCentibels = 0;
    let voiceGain = voice.gainModifier;
    // Linear tremolo terms (SFe and the GS matrix), clamped once below
    let tremolo = 0;

    // Gain (SFe), positive is louder
    const gainCb = modulated[GeneratorTypes.gain];
    if (gainCb !== 0) voiceGain *= cbAttenuationToGain(-gainCb);
    // The filter's gain reduction of half the resonance, from initialFilterQ only (0 to 960 cB).
    // FilterQOffset changes the Q but not the level (SFe 4.0, section 7.1.1)
    const qCb = modulated[GeneratorTypes.initialFilterQ];
    if (qCb !== 0) voiceGain *= resonanceGainTable[qCb];

    // Controller matrix (GS / XG)
    const matrix = this.matrix;
    const matrixActive = matrix.active;
    const isXGMatrix = matrix.system === "xg";
    const mOut = matrix.outputs;
    let mRow = MATRIX_CHANNEL_ROW;
    if (matrixActive) {
        if (
            matrix.perNoteRows ||
            (matrix.polyPressureActive &&
                this.polyPressures[voice.midiNote] > 0)
        )
            mRow = voice.midiNote * MATRIX_DESTINATION_COUNT;
        cents += mOut[mRow + MatrixDestinations.pitch];
        lowpassExcursion += mOut[mRow + MatrixDestinations.cutoff];
        const amp = mOut[mRow + MatrixDestinations.amplitude];
        if (amp !== 0) {
            if (isXGMatrix) {
                // XG works in decibels: -100 % is -96 dB, +100 % is +6 dB
                volumeExcursionCentibels -= amp < 0 ? amp * 960 : amp * 60;
            } else {
                // GS works on the amplitude: -100 % is silence, +100 % twice the level
                voiceGain *= Math.max(0, 1 + amp);
            }
        }
    }

    // Vibrato LFO (GS LFO1, XG LFO (the only one))
    // GS and XG run the oscillator from note on. The patch's delay and fade only hold back its own depths,
    // The controller (matrix) depths play at full strength from the start.
    const matrixVib = matrixActive && matrix.lfo1Active;
    const vibStarted = timeNow >= voice.vibLfoStartTime;
    if (vibStarted || matrixVib) {
        const vibPitchDepth = modulated[GeneratorTypes.vibLfoToPitch];
        const vibVolDepth = modulated[GeneratorTypes.vibLfoToVolume];
        const vibFilterDepth = modulated[GeneratorTypes.vibLfoToFilterFc];
        const vibAmplitudeDepth = modulated[GeneratorTypes.vibLfoToAmplitude];
        if (
            matrixVib ||
            vibPitchDepth !== 0 ||
            vibVolDepth !== 0 ||
            vibFilterDepth !== 0 ||
            vibAmplitudeDepth !== 0
        ) {
            let vibFreqHz = absCentsToHz(modulated[GeneratorTypes.freqVibLFO]);
            if (matrixActive)
                vibFreqHz += mOut[mRow + MatrixDestinations.lfo1Rate];
            // At or below 0 Hz the LFO stands still
            vibFreqHz = Math.max(0, vibFreqHz);
            const waveform = modulated[GeneratorTypes.vibLfoWaveform];
            let vibLfoValue;
            if (vibStarted) {
                vibLfoValue = getLfoValue(voice.vibLfoPhase, waveform);
                if (
                    (voice.vibLfoPhase +=
                        (vibFreqHz * sampleCount) / sampleRate) >= 1
                )
                    voice.vibLfoPhase -= 1;
            } else {
                // Still in the patch's delay: run back from the phase the patch's LFO starts at
                let phase =
                    voice.vibLfoPhase -
                    vibFreqHz * (voice.vibLfoStartTime - timeNow);
                phase -= Math.floor(phase);
                vibLfoValue = getLfoValue(phase, waveform);
            }
            if (matrixVib) {
                cents +=
                    vibLfoValue * mOut[mRow + MatrixDestinations.lfo1Pitch];
                lowpassExcursion +=
                    vibLfoValue * mOut[mRow + MatrixDestinations.lfo1Filter];
                const a = mOut[mRow + MatrixDestinations.lfo1Amplitude];
                // XG: a swing in decibels from the level down (100 % reaches -96 dB), GS: linear
                if (isXGMatrix)
                    volumeExcursionCentibels +=
                        (a * 960 * (1 - vibLfoValue)) / 2;
                else tremolo += vibLfoValue * a;
            }
            if (vibStarted) {
                // Fade in (SFe)
                if (voice.vibLfoFade > 0) {
                    const fade =
                        (timeNow - voice.vibLfoStartTime) / voice.vibLfoFade;
                    if (fade < 1) vibLfoValue *= fade;
                }
                cents += vibLfoValue * vibPitchDepth;
                // Low pass frequency
                lowpassExcursion += vibLfoValue * vibFilterDepth;
                // Vol env volume offset
                // Negate the lfo value because audigy starts with increase rather than decrease
                volumeExcursionCentibels += -vibLfoValue * vibVolDepth;
                // Amplitude depth (SFe)
                tremolo += vibLfoValue * (vibAmplitudeDepth / 1000);
            }
        }
    }

    // Mod LFO (GS LFO2), same as above
    const matrixMod = matrixActive && matrix.lfo2Active;
    const modStarted = timeNow >= voice.modLfoStartTime;
    if (modStarted || matrixMod) {
        const modPitchDepth = modulated[GeneratorTypes.modLfoToPitch];
        const modVolDepth = modulated[GeneratorTypes.modLfoToVolume];
        const modFilterDepth = modulated[GeneratorTypes.modLfoToFilterFc];
        const modAmplitudeDepth = modulated[GeneratorTypes.modLfoToAmplitude];
        // Don't compute mod lfo unless necessary
        if (
            matrixMod ||
            modPitchDepth !== 0 ||
            modFilterDepth !== 0 ||
            modVolDepth !== 0 ||
            modAmplitudeDepth !== 0
        ) {
            let modFreqHz = absCentsToHz(modulated[GeneratorTypes.freqModLFO]);
            if (matrixActive)
                modFreqHz += mOut[mRow + MatrixDestinations.lfo2Rate];
            modFreqHz = Math.max(0, modFreqHz);
            const waveform = modulated[GeneratorTypes.modLfoWaveform];
            let modLfoValue;
            if (modStarted) {
                modLfoValue = getLfoValue(voice.modLfoPhase, waveform);
                if (
                    (voice.modLfoPhase +=
                        (modFreqHz * sampleCount) / sampleRate) >= 1
                )
                    voice.modLfoPhase -= 1;
            } else {
                let phase =
                    voice.modLfoPhase -
                    modFreqHz * (voice.modLfoStartTime - timeNow);
                phase -= Math.floor(phase);
                modLfoValue = getLfoValue(phase, waveform);
            }
            if (matrixMod) {
                cents +=
                    modLfoValue * mOut[mRow + MatrixDestinations.lfo2Pitch];
                lowpassExcursion +=
                    modLfoValue * mOut[mRow + MatrixDestinations.lfo2Filter];
                tremolo +=
                    modLfoValue * mOut[mRow + MatrixDestinations.lfo2Amplitude];
            }
            if (modStarted) {
                // Fade in (SFe)
                if (voice.modLfoFade > 0) {
                    const fade =
                        (timeNow - voice.modLfoStartTime) / voice.modLfoFade;
                    if (fade < 1) modLfoValue *= fade;
                }
                cents += modLfoValue * modPitchDepth;
                // Low pass frequency
                lowpassExcursion += modLfoValue * modFilterDepth;
                // Vol env volume offset
                // Negate the lfo value because audigy starts with increase rather than decrease
                volumeExcursionCentibels += -modLfoValue * modVolDepth;
                // Amplitude depth (SFe)
                tremolo += modLfoValue * (modAmplitudeDepth / 1000);
            }
        }
    }

    // One clamp for all linear amplitude modulation
    if (tremolo !== 0) voiceGain *= Math.max(0, Math.min(2, 1 + tremolo));

    const { systemParameters } = core;

    // Channel vibrato (custom vibrato)
    // TODO: Replace this with proper GS vibrato someday
    if (
        systemParameters.customVibrato &&
        this._midiControllers[MIDIControllers.modulationWheel] === 0 &&
        this.customVibrato.depth > 0
    ) {
        // Inlined LFO from 4.2.0
        const vibStart = voice.startTime + this.customVibrato.delay;
        if (timeNow >= vibStart) {
            const elapsed = timeNow - vibStart;

            // 2pif t gives a full sine cycle at the specified frequency
            cents +=
                Math.sin(TWO_PI * this.customVibrato.rate * elapsed) *
                this.customVibrato.depth;
        }
    }

    // Mod env
    const modEnvPitchDepth = modulated[GeneratorTypes.modEnvToPitch];
    const modEnvFilterDepth = modulated[GeneratorTypes.modEnvToFilterFc];
    // Don't compute mod env unless necessary
    if (modEnvFilterDepth !== 0 || modEnvPitchDepth !== 0) {
        const modEnv = voice.modEnv.process(voice, timeNow);
        // Apply values
        lowpassExcursion += modEnv * modEnvFilterDepth;
        cents += modEnv * modEnvPitchDepth;
    }

    // Second mod env (SFe)
    const modEnv2PitchDepth = modulated[GeneratorTypes.modEnv2ToPitch];
    const modEnv2FilterDepth = modulated[GeneratorTypes.modEnv2ToFilterFc];
    if (modEnv2FilterDepth !== 0 || modEnv2PitchDepth !== 0) {
        const modEnv2 = voice.modEnv2.process(voice, timeNow);
        lowpassExcursion += modEnv2 * modEnv2FilterDepth;
        cents += modEnv2 * modEnv2PitchDepth;
    }

    // Finally, calculate the playback rate
    const centsTotal = cents + modulated[GeneratorTypes.coarseTune] * 100;
    // Even within the same cent a new pitch needs its own ratio, including the end of a glide.
    if (centsTotal !== voice.tuningCents) {
        voice.tuningCents = centsTotal;
        voice.tuningRatio = Math.pow(2, centsTotal / 1200);
    }

    // Gain target
    const gainTarget =
        cbAttenuationToGain(modulated[GeneratorTypes.initialAttenuation]) *
        cbAttenuationToGain(volumeExcursionCentibels);

    // Looping mode 2: start on release. process only volEnv
    if (voice.loopingMode === 2 && !voice.isInRelease) {
        voice.isActive = voice.volEnv.process(sampleCount, gainTarget);
        return;
    }

    // SYNTHESIS
    const buffer = core.voiceBuffer;
    // Wave table oscillator. Looping modes 2 (start on release) and 3 (leave the loop on release) change the sample
    // at the release's own sample: before it, 2 is silent and 3 still loops
    let from = 0;
    let soundedBefore = true;
    if (releaseAt < sampleCount && voice.loopingMode === 2) {
        buffer.fill(0, 0, releaseAt);
        from = releaseAt;
    } else if (releaseAt < sampleCount && voice.loopingMode === 3) {
        if (releaseAt > 0)
            soundedBefore = voice.wavetable.process(
                releaseAt,
                voice.tuningRatio,
                buffer
            );
        voice.wavetable.isLooping = false;
        from = releaseAt;
    }
    voice.isActive =
        voice.wavetable.process(
            sampleCount - from,
            voice.tuningRatio,
            from === 0 ? buffer : buffer.subarray(from)
        ) && soundedBefore;

    // Vol env (output gain calculation)
    // Get the previous value
    let gain = voice.volEnv.outputGain;
    // Compute the new value
    const envActive = voice.volEnv.process(sampleCount, gainTarget);
    if (voice.volEnv.startsAtPeak) {
        // No delay and no attack: start the first block at the peak instead of ramping up from silence
        gain = voice.volEnv.outputGain;
        voice.volEnv.startsAtPeak = false;
    }

    // Note, we do not use &&= as it short-circuits!
    // And we don't do = either as wavetable might've marked it as inactive (end of sample)
    voice.isActive = voice.isActive && envActive;

    // Pan
    let pan: number;
    if (voice.overridePan) {
        pan = voice.overridePan;
    } else {
        // Smooth out pan to prevent clicking
        voice.currentPan +=
            (modulated[GeneratorTypes.pan] - voice.currentPan) *
            core.panSmoothingFactor;
        pan = voice.currentPan;
    }

    // A muted owner silences the dry output and the sends, which are both mixed from this gain
    const owner = voice.note?.origin;
    const outputGain =
        owner !== undefined && core.mutedOrigins.has(owner)
            ? 0
            : this.currentGain * voiceGain;
    const panIndex = getPanIndex(pan + this.currentPan);

    /**
     * Do not send to effects if:
     * - Either effects are disabled (computeSendLevels)
     * - Or insertion is active on this channel (Insertion takes over the voice data)
     * - Or the channel is assigned to an XG insertion effect.
     * XG ignores per-drum sends when insertion is enabled, and only the post-insertion (global) audio is sent (so whole drum audio, even if send is 0 for a specific drum)
     */
    // Send levels, relative to the voice's output gain
    let reverbLevel = 0;
    let chorusLevel = 0;
    let variationLevel = 0;
    if (
        !(this._midiParameters.efxAssign && core.gsInsertionActive) &&
        !this.xgInsertionAssigned
    ) {
        const levels = computeSendLevels(
            core,
            modulated[GeneratorTypes.reverbEffectsSend] * voice.reverbGain,
            modulated[GeneratorTypes.chorusEffectsSend] * voice.chorusGain,
            modulated[GeneratorTypes.variationEffectsSend] * voice.variationGain
        );
        reverbLevel = levels.reverb;
        chorusLevel = levels.chorus;
        variationLevel = levels.variation;
    }

    /*
     * Voices sharing the pan and the send levels are summed into one mono buffer,
     * which is mixed into the channel output
     * and the effect sends once per block.
     * This way, each voice only performs a single mixing loop, which is faster.
     * Then output gain is applied together with the volume envelope.
     */

    // Find a free voice send buffer
    let voiceSendBuffer: VoiceSendBuffer | undefined = undefined;
    const sendBuffers = this.voiceSendBuffers;
    const count = this.voiceSendBufferCount;
    for (let i = 0; i < count; i++) {
        const sendBuffer = sendBuffers[i];
        if (
            sendBuffer.panIndex === panIndex &&
            sendBuffer.reverb === reverbLevel &&
            sendBuffer.chorus === chorusLevel &&
            sendBuffer.variation === variationLevel
        ) {
            // Found a match
            voiceSendBuffer = sendBuffer;
            break;
        }
    }
    if (!voiceSendBuffer) {
        if (count < sendBuffers.length) {
            // Use the free one
            voiceSendBuffer = sendBuffers[count];
            this.voiceSendBufferCount++;
        } else if (count < MAX_VOICE_SEND_BUFFERS) {
            // Create a new one
            voiceSendBuffer = new VoiceSendBuffer(this.synthCore.maxBufferSize);
            sendBuffers.push(voiceSendBuffer);
            this.voiceSendBufferCount++;
        } else {
            // Nothing found, use synth's temporary buffer
            voiceSendBuffer = this.synthCore.sharedVoiceSendBuffer;
        }
        voiceSendBuffer.panIndex = panIndex;
        voiceSendBuffer.reverb = reverbLevel;
        voiceSendBuffer.chorus = chorusLevel;
        voiceSendBuffer.variation = variationLevel;
    }

    const out = voiceSendBuffer.buffer;
    gain *= outputGain;
    // Calculate increase
    const gainInc = (voice.volEnv.outputGain * outputGain - gain) / sampleCount;

    // Voice filter and gain (inlined for performance, confirmed with Node.js)
    {
        const f = voice.filter;
        const initialFc = modulated[GeneratorTypes.initialFilterFc];

        if (f.initialized) {
            /* Note:
             * We only smooth out the initialFc part,
             * the modulation envelope and LFO excursions are not smoothed.
             */
            const step = f.smoothingStep;
            // Only the audible part of a change takes time. The rest of the sum is kept,
            // Since an envelope or an LFO can bring it back into range
            const low = 1500 - lowpassExcursion;
            const high =
                Math.min(13_500, modulated[GeneratorTypes.maxFilterFc]) -
                lowpassExcursion;
            const from = Math.max(low, Math.min(high, f.currentInitialFc));
            const to = Math.max(low, Math.min(high, initialFc));
            f.currentInitialFc =
                Math.abs(to - from) <= step
                    ? initialFc
                    : from + (to > from ? step : -step);
        } else {
            // Filter initialization, set the current fc to target
            f.initialized = true;
            f.currentInitialFc = initialFc;
        }

        // The final cutoff for this calculation
        let targetCutoff = f.currentInitialFc + lowpassExcursion;
        // Cutoff ceiling (SFe), 13500 means no ceiling
        const maxCutoff = modulated[GeneratorTypes.maxFilterFc];
        if (maxCutoff < 13_500 && targetCutoff > maxCutoff)
            targetCutoff = maxCutoff;
        // SF2 resonance plus the SFe offset, both already clamped to their own ranges
        const modulatedResonance =
            modulated[GeneratorTypes.initialFilterQ] +
            modulated[GeneratorTypes.filterQOffset];
        // SFe filter type, 0 is the SF2 lowpass
        const filterType = modulated[GeneratorTypes.filterType];
        /* Note:
         * the check for initialFC is because of the filter optimization
         * (if cents are the maximum then the filter is open)
         * filter cannot use this optimization if it's dynamic (see #53), and
         * the filter can only be dynamic if the initial filter is not open
         */
        // Only the lowpass is neutral when open, the other types must always run
        if (
            filterType === 0 &&
            f.currentInitialFc > 13_499 &&
            targetCutoff > 13_499 &&
            modulatedResonance === 0
        ) {
            // We allow above 13500 at this point in time
            // Filter is open, apply gain
            for (let i = 0; i < sampleCount; i++) {
                out[i] += buffer[i] * gain;
                gain += gainInc;
            }
            // Continue from the last sample, so the filter doesn't click when an LFO or an envelope closes it at once.
            // A difference between the two last samples would grow into a thump at a low cutoff, so both are the same
            if (sampleCount > 0)
                f.x1 = f.x2 = f.y1 = f.y2 = buffer[sampleCount - 1];
        } else {
            // Check if the frequency has changed. if so, calculate new coefficients
            if (
                Math.abs(f.lastTargetCutoff - targetCutoff) > 1 ||
                f.resonanceCb !== modulatedResonance ||
                f.type !== filterType
            ) {
                f.lastTargetCutoff = targetCutoff;
                f.resonanceCb = modulatedResonance;
                f.type = filterType;
                f.calculateCoefficients(targetCutoff);
            }

            /*
             * A cutoff that jumps in extreme ways can thump or get far too loud here.
             * We keep the last samples and not the states of a state variable filter,
             * because those burst when the resonance drops.
             */
            // Filter the input
            // Initial filtering code was ported from meltysynth created by sinshu.
            const { a0, a1, a2, a3, a4 } = f;
            let { x1, x2, y1, y2 } = f;
            /*
             * Two samples per iteration, the second one directly from y1:
             * f0 = p0 - a3 * y1, where p0 = a0 * in0 + a1 * x1 + a2 * x2 - a4 * y2
             * f1 = q1 - a3 * f0 - a4 * y1 = q1 - a3 * p0 + (a3 * a3 - a4) * y1
             */
            const b3 = a3 * a3 - a4;
            let i = 0;
            for (; i + 1 < sampleCount; i += 2) {
                const in0 = buffer[i];
                const in1 = buffer[i + 1];
                const p0 = a0 * in0 + a1 * x1 + a2 * x2 - a4 * y2;
                const q1 = a0 * in1 + a1 * in0 + a2 * x1;
                const f0 = p0 - a3 * y1;
                const f1 = q1 - a3 * p0 + b3 * y1;
                x2 = in0;
                x1 = in1;
                y2 = f0;
                y1 = f1;

                // Apply filter and THEN gain
                // Per SF2 spec apply order, also see
                // https://github.com/FluidSynth/fluidsynth/issues/1427
                out[i] += f0 * gain;
                gain += gainInc;
                out[i + 1] += f1 * gain;
                gain += gainInc;
            }
            // Odd sample count, process the last sample
            if (i < sampleCount) {
                const input = buffer[i];
                const filtered =
                    a0 * input + a1 * x1 + a2 * x2 - a4 * y2 - a3 * y1;
                x2 = x1;
                x1 = input;
                y2 = y1;
                y1 = filtered;
                out[i] += filtered * gain;
            }
            // The filter starts over before it reaches NaN, which would stay in the effects and break everything after it.
            // The limit is for the level after the gain, as loud samples and a high resonance can be far above 1 before it
            if (!(Math.abs(y1) * Math.max(gain, 1e-9) < 1000))
                x1 = x2 = y1 = y2 = 0;
            f.x1 = x1;
            f.x2 = x2;
            f.y1 = y1;
            f.y2 = y2;
        }
    }

    // No buffer available.
    if (voiceSendBuffer === core.sharedVoiceSendBuffer)
        mixVoiceSendBuffer(
            core,
            voiceSendBuffer,
            this.outputLeft,
            this.outputRight,
            0,
            sampleCount
        );
}

/**
 * The pan table index of a pan, limited to the table's ends and cut to a whole step.
 * @param pan The pan, -500 (left) to 500 (right).
 */
export function getPanIndex(pan: number) {
    return (Math.min(Math.max(-500, pan), 500) + 500) | 0;
}

/**
 * The send levels last computed, to avoid allocating on the audio thread.
 */
const SEND_LEVELS = { reverb: 0, chorus: 0, variation: 0 };

/**
 * Computes the effect send levels of a sound, relative to its gain, from its send generators and the synthesizer's
 * send gains. A sound that sends to the GS delay turns it on.
 * @param core The synthesizer whose effects take the sends.
 * @param reverbSend The reverb send, in 0.1% units.
 * @param chorusSend The chorus send, in 0.1% units.
 * @param variationSend The GS delay or XG variation send, in 0.1% units.
 * @returns The levels, valid until the next call: each send as a factor (1000 is 1) times the synthesizer's gain for it.
 * They have no upper limit: a gain above 1 can take them above 1.
 */
export function computeSendLevels(
    core: SpessaSynthProcessor,
    reverbSend: number,
    chorusSend: number,
    variationSend: number
): Readonly<typeof SEND_LEVELS> {
    const levels = SEND_LEVELS;
    levels.reverb = 0;
    levels.chorus = 0;
    levels.variation = 0;
    const { systemParameters } = core;
    if (!systemParameters.effectsEnabled) return levels;

    if (reverbSend > 0)
        levels.reverb = systemParameters.reverbGain * (reverbSend / 1000);
    if (chorusSend > 0)
        levels.chorus = systemParameters.chorusGain * (chorusSend / 1000);

    // XG variation send is system-only, in insertion mode the send does nothing.
    const isXG = core.midiParameters.system === "xg";
    if (variationSend > 0 && (!isXG || !core.xgVariationBlock.insertionMode)) {
        levels.variation =
            (variationSend / 1000) *
            (isXG
                ? systemParameters.xgVariationGain
                : systemParameters.gsDelayGain);
        // The GS delay runs from its first use until a reset.
        // A zone can send without CC 94 (variationEffectsSend), so the sound turns it on
        if (!isXG) core.gsDelayActive = true;
    }
    return levels;
}

/**
 * A mono sum of the voices of a channel that share the pan and the effect send levels.
 * This allows to group voices and have them mixed only once, where the group is then mixed with sends, which is faster.
 * A host holds one too, for the samples of a sound of no channel (mixCenteredSound).
 */
export class VoiceSendBuffer {
    /**
     * The summed voice audio, with the output gain applied.
     */
    public readonly buffer: Float64Array;
    /**
     * The pan table index.
     */
    public panIndex = 0;
    /**
     * The reverb send level, the synthesizer's gain for it included (computeSendLevels).
     */
    public reverb = 0;
    /**
     * The chorus send level, likewise.
     */
    public chorus = 0;
    /**
     * The GS delay or XG variation send level, likewise.
     */
    public variation = 0;

    public constructor(bufferSize: number) {
        this.buffer = new Float64Array(bufferSize);
    }
}

/**
 * Mixes a voice send buffer into a dry output and the effect sends, then clears it.
 * The dry output is a channel's for its voices, and the synthesizer's own for a sound of no channel (centered_sound.ts).
 * @param core The synthesizer whose effects take the sends.
 * @param buffer The voice send buffer to mix.
 * @param outputLeft The left dry output to add to.
 * @param outputRight The right dry output to add to.
 * @param startIndex The index in the dry output of the buffer's first sample.
 * @param sampleCount The number of samples to mix.
 */
export function mixVoiceSendBuffer(
    core: SpessaSynthProcessor,
    buffer: VoiceSendBuffer,
    outputLeft: Float32Array | Float64Array,
    outputRight: Float32Array | Float64Array,
    startIndex: number,
    sampleCount: number
) {
    const input = buffer.buffer;
    const panLeft = panTableLeft[buffer.panIndex];
    const panRight = panTableRight[buffer.panIndex];
    for (let i = 0; i < sampleCount; i++) {
        const s = input[i];
        outputLeft[startIndex + i] += panLeft * s;
        outputRight[startIndex + i] += panRight * s;
    }

    const { reverb, chorus, variation } = buffer;
    if (core.midiParameters.system === "xg") {
        // XG effects have stereo inputs
        if (reverb > 0)
            sendToStereo(
                input,
                core.xgReverbSendL,
                core.xgReverbSendR,
                reverb * panLeft,
                reverb * panRight,
                sampleCount
            );
        if (chorus > 0)
            sendToStereo(
                input,
                core.xgChorusSendL,
                core.xgChorusSendR,
                chorus * panLeft,
                chorus * panRight,
                sampleCount
            );
        if (variation > 0)
            sendToStereo(
                input,
                core.xgVariationSendL,
                core.xgVariationSendR,
                variation * panLeft,
                variation * panRight,
                sampleCount
            );
    } else {
        // GS effects are mono
        if (reverb > 0)
            sendToMono(
                input,
                core.gsReverbSend,
                reverb * GS_SENDS_GAIN,
                sampleCount
            );
        if (chorus > 0)
            sendToMono(
                input,
                core.gsChorusSend,
                chorus * GS_SENDS_GAIN,
                sampleCount
            );
        if (variation > 0)
            sendToMono(
                input,
                core.gsDelaySend,
                variation * GS_SENDS_GAIN,
                sampleCount
            );
    }
    input.fill(0, 0, sampleCount);
}

/**
 * Adds the voice audio to a mono effect send.
 * @param input The voice audio.
 * @param output The send to add to.
 * @param gain The send gain.
 * @param sampleCount The number of samples.
 */
function sendToMono(
    input: Float64Array,
    output: Float64Array,
    gain: number,
    sampleCount: number
) {
    for (let i = 0; i < sampleCount; i++) {
        output[i] += gain * input[i];
    }
}

/**
 * Adds the voice audio to a stereo effect send.
 * @param input The voice audio.
 * @param outputLeft The left send to add to.
 * @param outputRight The right send to add to.
 * @param gainLeft The left send gain.
 * @param gainRight The right send gain.
 * @param sampleCount The number of samples.
 */
function sendToStereo(
    input: Float64Array,
    outputLeft: Float64Array,
    outputRight: Float64Array,
    gainLeft: number,
    gainRight: number,
    sampleCount: number
) {
    for (let i = 0; i < sampleCount; i++) {
        const s = input[i];
        outputLeft[i] += s * gainLeft;
        outputRight[i] += s * gainRight;
    }
}
