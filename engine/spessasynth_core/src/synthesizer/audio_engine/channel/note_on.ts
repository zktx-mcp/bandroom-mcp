// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): an accepted Note-On becomes a note record
// (accepted_note.ts) before any voice starts, and sounds the part's current material: its preset, or the current
// mapping of a GS user drum set. The single-assign retrigger and the mono take-over act on notes. Portamento Control
// (CC 84) is used up by the next received Note-On and takes over the sounding voices of a held note of its key
// without a new attack, gliding from the commanded key (MIDI 1.0 4.2.1, pp. 16-17); with the Legato Footswitch
// (CC 68) on, a Note-On before the Note-Off of the sounding note takes it over the same way (MIDI 1.0, p. 12).
// One glide decision (attackGlide) serves the attack, the take-over and the mono recovery. It uses the pitches
// of the material that sounds them (soundingPitch), including MIDI Tuning Standard fractions. The integral keys
// (shiftedKey) select zones and their key-based parameters. SF2 exclusive classes are scoped to the preset of the
// zones and the drum assign group is decided apart (note_records.ts). The voice start is shared by the attack, the
// mono recovery and the cut, and reports the zones it realized. The drum setup and the key shift that apply when a
// note's voices start follow the role the note was accepted in (rhythm or melodic), not the part's role at that moment.
// A started voice names its note (Voice.note), the note keeps no voice references. The note on/off counters, the
// per-key pressed flags and the conditional CC 84 flag are removed.
import { portamentoTimeToSeconds } from "./portamento_time";
import { GENERATOR_OVERRIDE_NO_CHANGE_VALUE } from "../synth_constants";
import type { MIDIChannel } from "./midi_channel";
import type { SampleLoopingMode, Voice } from "../voice/voice";
import {
    GENERATORS_AMOUNT,
    GeneratorTypes
} from "../../../soundbank/basic_soundbank/generator_types";
import { MIDIControllers } from "../../../midi/enums";
import { ALTERNATING_OFF } from "../voice/wavetable_oscillator/wavetable_oscillator";
import { timecentsToSeconds } from "../voice/unit_converter";
import { SpessaLog } from "../../../utils/loggin";
import { randomGenerator } from "../../../utils/other";
import {
    type AcceptedNote,
    NO_GLIDE,
    type NoteGlide,
    type NoteIgnoreReason,
    presetIdentity,
    type RealizeOperation,
    type ZoneRecord,
    zonePreset
} from "./accepted_note";
import type { CachedVoice } from "../voice/voice_cache";
import type { SynthesizerPatch } from "../../types";
import {
    acceptNote,
    applyExclusiveClasses,
    cutKey,
    endKey,
    exclusiveScopeOf,
    legatoSource,
    soundingSource,
    transferNote
} from "./note_records";
import { soundMaterial } from "../user_drum_set";

const clamp = (num: number, min: number, max: number) =>
    Math.max(min, Math.min(max, num));

/**
 * The velocity after the velocity sense depth and offset of the part.
 * @param velocity The received velocity.
 */
export function senseVelocity(this: MIDIChannel, velocity: number) {
    return clamp(
        Math.floor(
            velocity * (this._midiParameters.velocitySenseDepth / 64) +
                (this._midiParameters.velocitySenseOffset - 64) * 2
        ),
        0,
        127
    );
}

/**
 * The pitch in semitones, including the full MIDI Tuning Standard fraction. At an onset the untuned key
 * follows the note's role. A running voice keeps its own key (including any fixed-key override) and reads
 * subsequent tuning changes for its material at the received key.
 */
export function soundingPitch(
    this: MIDIChannel,
    midiNote: number,
    preset: SynthesizerPatch,
    rhythm: boolean,
    untuned = midiNote + this.keyShiftOf(rhythm)
) {
    const tune = this.synthCore.tunings[preset.program * 128 + midiNote];
    return tune >= 0 ? tune : untuned;
}

/**
 * The integral key used for zones and key-indexed voice parameters.
 */
export function shiftedKey(
    this: MIDIChannel,
    midiNote: number,
    preset: SynthesizerPatch,
    rhythm: boolean
) {
    return Math.trunc(soundingPitch.call(this, midiNote, preset, rhythm));
}

/**
 * The key whose zones sound for a received key (shiftedKey).
 * @param midiNote The received key.
 * @param preset The material that sounds it.
 * @param rhythm If it is a rhythm note: a Note-On the part accepts now has the part's role, a note sounding again
 * has the role it was accepted in.
 * @returns The key, or -1 when it falls out of range.
 */
export function soundKey(
    this: MIDIChannel,
    midiNote: number,
    preset: SynthesizerPatch,
    rhythm: boolean
) {
    const key = shiftedKey.call(this, midiNote, preset, rhythm);
    return key > 127 || key < 0 ? -1 : key;
}

/**
 * The glide of a Note-On, and the last key for ordinary portamento.
 * The Portamento Control this Note-On received gives the key to glide from, even with portamento off (MIDI 1.0
 * 4.2.1, pp. 16-17). Otherwise portamento on (CC 65) glides from the last key. A drum part does not glide.
 * Origin and destination are where the keys sound with the material (soundingPitch): for a take-over the origin is the
 * commanded key there, not the pitch the taken-over voices had reached ("an immediate pitch jump to the key specified
 * by the portamento Control message, and then a glide").
 * @param midiNote The received key.
 * @param command The source key of the Portamento Control this Note-On received, -1 for none.
 * @param preset The material that sounds it.
 * @returns The glide, also for the zones with a fixed key.
 */
export function attackGlide(
    this: MIDIChannel,
    midiNote: number,
    command: number,
    preset: SynthesizerPatch
): NoteGlide {
    const last = this.lastPortamentoNote;
    // Always track the last note, even if portamento isn't applied.
    // See: https://github.com/spessasus/spessasynth_core/issues/77
    this.lastPortamentoNote = midiNote;
    // 14-bit MIDI CC -> 7-bit value
    const portamentoTime =
        this._midiControllers[MIDIControllers.portamentoTime] >> 7;
    let from = command;
    if (
        from < 0 &&
        this._midiControllers[MIDIControllers.portamentoOnOff] >= 8192
    )
        from = last;
    if (this._drumChannel || from < 0 || !portamentoTime) return NO_GLIDE;
    const origin = soundingPitch.call(this, from, preset, false);
    return {
        from: origin,
        octaveCents: octaveCents.call(this, Math.trunc(origin)),
        time: portamentoTime,
        fixedKeys: true
    };
}

// The octave repeats even below zero for shifted, transferred notes.
function octaveCents(this: MIDIChannel, key: number) {
    return this.octaveTuning[key - 12 * Math.floor(key / 12)];
}

// SF2 generator 56 scales integral key motion. MTS fractions retain full cents.
function layerCents(voice: Voice, pitch: number, octave: number) {
    const key = Math.trunc(pitch);
    return (key - voice.rootKey) * voice.modulatedGenerators[GeneratorTypes.scaleTuning]
        + (pitch - key) * 100 + octave;
}

/** The steady pitch of a layer, before offsets common to both glide endpoints. */
export function destinationCents(this: MIDIChannel, voice: Voice) {
    const note = voice.note;
    const pitch = note
        ? soundingPitch.call(this, voice.midiNote, note.soundPreset, note.rhythm, voice.targetKey)
        : voice.targetKey;
    return layerCents(voice, pitch, octaveCents.call(this, voice.targetKey));
}

/** Apply a captured command after the layer has its material and destination. */
export function activateGlide(
    this: MIDIChannel,
    voice: Voice,
    glide: NoteGlide,
    start: number,
    fixed: boolean,
    zones: ZoneRecord[]
) {
    voice.portamentoStartTime = start;
    let cents = 0;
    if (glide.time && (glide.fixedKeys || !fixed)) {
        voice.portamentoFromCents = layerCents(voice, glide.from, glide.octaveCents);
        cents = destinationCents.call(this, voice) - voice.portamentoFromCents;
    }
    const seconds = portamentoTimeToSeconds(glide.time, Math.abs(cents) / 100);
    voice.portamentoDuration = seconds;
    if (this.synthCore.onNoteTransition)
        zones.push({
            sample: voice.sampleName,
            targetKey: voice.targetKey,
            exclusiveClass: voice.exclusiveClass,
            glide: seconds > 0 ? { from: glide.from, cents, seconds } : null
        });
}

/**
 * Sends a "MIDI Note on" message and starts a note.
 * @param midiNote The MIDI note number (0-127).
 * @param velocity The velocity of the note (0-127). If less than 1, it will send a note off instead.
 */
export function noteOn(this: MIDIChannel, midiNote: number, velocity: number) {
    if (velocity < 1) {
        this.noteOff(midiNote);
        return;
    }

    const core = this.synthCore;
    // A Portamento Control acts on the next Note-On received on the matching channel and is reset after it
    // (MIDI 1.0 4.2.1, pp. 16-17). This is that Note-On, whether or not the part accepts it below.
    // A Note-On of velocity 0, a message that reaches no part and the mono recovery are not.
    // The register in the controller table keeps the data byte, the armed command is used up here
    const control = this.portamentoControl;
    this.portamentoControl = -1;

    const black = core.systemParameters.blackMIDIMode;
    const preset = this.preset;
    const material = preset ? soundMaterial(preset) : undefined;
    let ignored: NoteIgnoreReason | undefined;
    if (
        (black && core.voiceCount > 200 && velocity < 40) ||
        (black && velocity < 10)
    )
        ignored = "blackMIDI";
    else if (this._systemParameters.isMuted) ignored = "muted";
    else if (!material) ignored = "noPreset";
    else if (midiNote > 127 || midiNote < 0) ignored = "range";
    // Drum keys may not receive note on
    else if (this._drumChannel && !this.drumParams[midiNote].rxNoteOn)
        ignored = "rxNoteOn";
    // The key shift may push the note out of range
    let bankKey = -1;
    if (ignored === undefined && material) {
        bankKey = soundKey.call(this, midiNote, material, this._drumChannel);
        if (bankKey < 0) ignored = "keyShiftRange";
    }
    if (ignored !== undefined || !preset || !material) {
        const reason = ignored ?? "noPreset";
        // Not accepted: no note, so no later message can pair with it. A waiting command was used up all the same
        if (control >= 0)
            core.reportTransition(
                "portamentoConsumed",
                this.channel,
                undefined,
                midiNote,
                core.currentOrigin,
                {
                    from: control,
                    source: -1,
                    sourceOrigin: undefined,
                    drum: this._drumChannel,
                    ignored: reason
                }
            );
        core.reportTransition(
            "ignore",
            this.channel,
            undefined,
            midiNote,
            core.currentOrigin,
            { velocity, reason }
        );
        return;
    }

    // Apply Velocity Sense and clamp
    const realVelocity = senseVelocity.call(this, velocity);

    // From here on the Note-On is accepted: one note on this part
    const note = acceptNote.call(this, midiNote, velocity, preset, material);

    // Single assign: the earlier notes of this key end
    if (
        (this._systemParameters.monophonicRetrigger ??
            core.systemParameters.monophonicRetrigger) ||
        this._midiParameters.assignMode === 0
    )
        endKey.call(this, midiNote, "retrigger", note);

    // A take-over moves the voices of a sounding held note to this note without a new attack. A rhythm note takes
    // nothing over and does not glide, and a melodic note takes over only a melodic note (soundingNoteOf).
    // - A sounding source named by Portamento Control takes precedence.
    // - Otherwise the Legato Footswitch can continue the part's sounding note. The commanded key still
    //   sets the glide's origin even if no voice sounds that key (MIDI 1.0, Portamento Controller).
    let source: AcceptedNote | undefined;
    let cause: "portamentoControl" | "legato" = "portamentoControl";
    if (!note.rhythm) {
        if (control >= 0) source = soundingSource.call(this, control, note);
        if (
            !source &&
            this._midiControllers[MIDIControllers.legatoFootswitch] >= 8192
        ) {
            source = legatoSource.call(this, note);
            cause = "legato";
        }
    }
    if (control >= 0)
        core.reportTransition(
            "portamentoConsumed",
            this.channel,
            note,
            midiNote,
            note.origin,
            {
                from: control,
                source: source?.id ?? -1,
                sourceOrigin: source?.origin,
                drum: this._drumChannel,
                ignored: undefined
            }
        );
    // A take-over glides in the keys of the material it moves
    const glide = attackGlide.call(
        this,
        midiNote,
        control,
        source ? source.soundPreset : material
    );

    // The take-over moves the voices before the mono part silences the previous key
    if (source) transferNote.call(this, source, note, glide, cause);

    // Mono mode. A drum part ignores it, like on the Sound Canvas (SC-88Pro and SC-8850 manuals), and the take-over
    // cuts only melodic notes (cutKey)
    if (!this._midiParameters.polyMode && !note.rhythm) {
        // The note a legato Note-On took over is the part's sounding note also where no mono note named it yet
        // (legatoSource)
        const previous =
            this.monoNote ?? (cause === "legato" ? source : undefined);
        // The previous key stays held for the recovery, but it no longer sounds
        if (previous && previous.key !== midiNote)
            cutKey.call(this, previous.key, "monoTakeOver", note);
        this.monoNote = note;
        this.monoVelocity = velocity;
    }

    if (!source) {
        const voices = core.getVoicesForPreset(material, bankKey, realVelocity);
        // Apply exclusive class before adding the voices, so the voices of this note on do not end each other.
        // Mono mode chokes too, voices held by the pedal can survive a switch to mono
        applyExclusiveClasses.call(
            this,
            note,
            voices,
            exclusiveScopeOf(material, bankKey)
        );
        startVoices.call(this, note, voices, glide, "attack", bankKey);
    }

    core.callEvent("noteOn", {
        midiNote,
        channel: this.channel,
        velocity
    });
}

/**
 * Starts the voices that realize a note: its attack, mono recovery or its start again at the cut.
 * The note now sounds with voices of its own, started in this group, and records the glide they start with.
 * @param note The note.
 * @param voices The cached voices of its material, at the key and velocity they were selected with.
 * @param glide The glide (attackGlide, or the one decided with the sound the cut starts again).
 * @param operation The operation, for the record.
 * @param zoneKey The key the zones were selected with, for the record.
 * @param shift Semitones from the key the zones were selected with to where the note's key sounds with its material
 * (shiftedKey): not zero when the cut starts again the sound a note took over from another key. The zones with a fixed
 * key do not follow it, as in a take-over, and the envelopes keep the key the zones were selected with, as the
 * taken-over voices did.
 * @returns The number of started voices.
 */
export function startVoices(
    this: MIDIChannel,
    note: AcceptedNote,
    voices: CachedVoice[],
    glide: NoteGlide,
    operation: RealizeOperation,
    zoneKey: number,
    shift = 0
) {
    const core = this.synthCore;
    const midiNote = note.key;
    note.soundGroup = core.currentGroup;
    note.takeOver = undefined;
    note.glide = glide;

    // Gain
    let voiceGain = 1;

    // Overrides
    // Zero means disabled
    let panOverride = 0;
    let pitchOffset = 0;
    let reverbGain = 1;
    let chorusGain = 1;
    let variationGain = 1;
    if (this._midiParameters.randomPan) {
        // The range is -500 to 500
        panOverride = Math.round(randomGenerator() * 1000 - 500);
    }

    // Drum parameters: the part's drum setup of the key, for a rhythm note (its role at the acceptance, also when it
    // starts again after the part changed role)
    if (note.rhythm) {
        const p = this.drumParams[midiNote];
        const drumPan = p.pan - 64;
        // If pan is different from default then it's overridden
        if (drumPan !== 0) {
            if (drumPan === -64) {
                // Random pan
                panOverride = Math.round(randomGenerator() * 1000 - 500);
            } else {
                const channelPan =
                    (this._midiControllers[MIDIControllers.pan] >> 7) - 64;
                const targetPan = Math.max(
                    -63,
                    Math.min(drumPan + channelPan, 63)
                );
                // Ensure that override is applied, even for zero
                panOverride = (targetPan / 63) * 500 || 1;
            }
        }

        pitchOffset = p.pitchFine + p.pitchCoarse * 100;
        reverbGain = p.reverbSend / 127;
        chorusGain = p.chorusSend / 127;
        variationGain = p.variationSend / 127;
        core.gsDelayActive ||= variationGain > 0;
        voiceGain = Math.pow(p.level / 120, 2);
    }

    // Add voices
    let started = 0;
    const zones: ZoneRecord[] = [];
    for (const cached of voices) {
        // A sample that is played as silence starts no voice, its zone only ended its exclusive class
        const { sampleData } = cached;
        if (!sampleData) continue;
        started++;
        const voice = core.assignVoice();
        const now = core.currentTime;
        // The voice now names this note, and no other
        voice.setup(now, this.channel, midiNote, note);

        // Select the correct oscillator
        // Channel takes precedence
        voice.wavetable =
            voice.oscillators[
                this._systemParameters.interpolationType ??
                    core.systemParameters.interpolationType
            ];

        // Set cached data
        voice.targetKey = cached.targetKey;
        voice.velocity = cached.velocity;
        voice.generators.set(cached.generators);
        voice.exclusiveClass = cached.exclusiveClass;
        voice.exclusiveScope = note.exclusiveScope;
        voice.sampleName = cached.sample.name;
        voice.rootKey = cached.rootKey;
        voice.wavetable.sampleData = sampleData;
        voice.wavetable.playbackStep = cached.playbackStep;

        voice.modulators = cached.modulators;

        if (voice.modulators.length > voice.modulatorValues.length) {
            SpessaLog.warn(
                `${voice.modulators.length} modulators! Increasing modulatorValues table.`
            );
            voice.modulatorValues = new Float64Array(voice.modulators.length);
        }

        // Apply generator override
        if (this.generators.overridesEnabled) {
            const g = this.generators.overrides;
            for (let type = 0; type < GENERATORS_AMOUNT; type++) {
                const overrideValue = g[type];
                if (overrideValue === GENERATOR_OVERRIDE_NO_CHANGE_VALUE)
                    continue;
                voice.generators[type] = overrideValue;
            }
        }

        // Compute all modulators
        this.computeModulators(voice);
        // SampleModes is read once, here. Its modulators are ignored (SFe 4.0, section 7.1), the generator overrides apply
        voice.loopingMode = voice.modulatedGenerators[
            GeneratorTypes.sampleModes
        ] as SampleLoopingMode;
        const modulated = voice.modulatedGenerators;

        // Delayed voice start (SFe): everything below runs from the delayed start time
        // -32768 (the default) is zero time
        voice.startTime += timecentsToSeconds(
            modulated[GeneratorTypes.delayVoice]
        );
        const start = voice.startTime;

        // Initialize the volume envelope (non-realtime)
        voice.volEnv.init(voice);

        // Initialize the modulation envelopes (non-realtime)
        voice.modEnv.init(voice);
        voice.modEnv2.init(voice);

        voice.filter.init();

        // Calculate LFO start times
        voice.vibLfoStartTime =
            start + timecentsToSeconds(modulated[GeneratorTypes.delayVibLFO]);
        voice.modLfoStartTime =
            start + timecentsToSeconds(modulated[GeneratorTypes.delayModLFO]);
        // LFO fade in and start phase (SFe)
        // -32768 (the default) is zero time, so no fade
        voice.vibLfoFade = timecentsToSeconds(
            modulated[GeneratorTypes.fadeVibLFO]
        );
        voice.modLfoFade = timecentsToSeconds(
            modulated[GeneratorTypes.fadeModLFO]
        );
        voice.vibLfoPhase +=
            (modulated[GeneratorTypes.vibLfoStartPhase] % 360) / 360;
        if (voice.vibLfoPhase >= 1) voice.vibLfoPhase -= 1;
        voice.modLfoPhase +=
            (modulated[GeneratorTypes.modLfoStartPhase] % 360) / 360;
        if (voice.modLfoPhase >= 1) voice.modLfoPhase -= 1;

        // Modulate sample offsets (these are not real time).
        // The modulated values are truncated toward zero (SFe 4.0, section 7.1)
        const g = voice.modulatedGenerators;
        const cursorStartOffset =
            Math.trunc(g[GeneratorTypes.startAddrsOffset]) +
            Math.trunc(g[GeneratorTypes.startAddrsCoarseOffset]) * 32_768;
        // This will be negative
        const endOffset =
            Math.trunc(g[GeneratorTypes.endAddrOffset]) +
            Math.trunc(g[GeneratorTypes.endAddrsCoarseOffset]) * 32_768;
        const loopStartOffset =
            Math.trunc(g[GeneratorTypes.startloopAddrsOffset]) +
            Math.trunc(g[GeneratorTypes.startloopAddrsCoarseOffset]) * 32_768;
        const loopEndOffset =
            Math.trunc(g[GeneratorTypes.endloopAddrsOffset]) +
            Math.trunc(g[GeneratorTypes.endloopAddrsCoarseOffset]) * 32_768;

        // Clamp the sample offsets
        // End is exclusive, not inclusive.
        // Testcase: https://github.com/spessasus/spessasynth_core/issues/90
        const endExclusive = sampleData.length;
        voice.wavetable.cursor = clamp(cursorStartOffset, 0, endExclusive - 1);
        voice.wavetable.end = clamp(endExclusive + endOffset, 0, endExclusive);
        voice.wavetable.loopStart = clamp(
            cached.loopStart + loopStartOffset,
            0,
            endExclusive
        );
        voice.wavetable.loopEnd = clamp(
            cached.loopEnd + loopEndOffset,
            0,
            endExclusive
        );
        // Swap loops if needed
        if (voice.wavetable.loopEnd < voice.wavetable.loopStart) {
            const temp = voice.wavetable.loopStart;
            voice.wavetable.loopStart = voice.wavetable.loopEnd;
            voice.wavetable.loopEnd = temp;
        }
        if (
            voice.wavetable.loopEnd - voice.wavetable.loopStart < 1 && // Disable loop if enabled
            // Don't disable on release mode. Testcase:
            // https://github.com/spessasus/SpessaSynth/issues/174
            (voice.loopingMode === 1 ||
                voice.loopingMode === 3 ||
                voice.loopingMode === 4)
        ) {
            voice.loopingMode = 0;
        }
        voice.wavetable.loopLength =
            voice.wavetable.loopEnd - voice.wavetable.loopStart;
        voice.wavetable.turn = ALTERNATING_OFF;
        // An alternating loop plays as a forward loop through the turn and back, without repeating the turn points.
        // One point long, it is the same as a forward loop.
        if (voice.loopingMode === 4 && voice.wavetable.loopLength > 1) {
            voice.wavetable.turn = voice.wavetable.loopEnd - 1;
            voice.wavetable.loopLength = (voice.wavetable.loopLength - 1) * 2;
            voice.wavetable.loopEnd =
                voice.wavetable.loopStart + voice.wavetable.loopLength;
        }
        voice.wavetable.isLooping =
            voice.loopingMode === 1 ||
            voice.loopingMode === 3 ||
            voice.loopingMode === 4;
        voice.wavetable.hasLooped = false;

        // A zone with a fixed key does not follow the key
        const fixed = voice.generators[GeneratorTypes.keyNum] > -1;
        if (!fixed) voice.targetKey += shift;

        activateGlide.call(this, voice, glide, start, fixed, zones);

        // Apply special params
        voice.overridePan = panOverride;
        voice.gainModifier = voiceGain;
        voice.pitchOffset = pitchOffset;
        voice.reverbGain = reverbGain;
        voice.chorusGain = chorusGain;
        voice.variationGain = variationGain;

        // Set initial pan to avoid split second changing from middle to the correct value
        voice.currentPan = Math.max(
            -500,
            Math.min(
                500,
                panOverride || voice.modulatedGenerators[GeneratorTypes.pan]
            )
        ); //  -500 to 500
    }
    if (started) note.realizedZoneKey = zoneKey;
    this._voiceCount += started;
    if (core.onNoteTransition) {
        const material = note.soundPreset;
        const zone = zonePreset(material, zoneKey);
        core.reportTransition(
            "realize",
            this.channel,
            note,
            midiNote,
            note.origin,
            {
                operation,
                zoneKey,
                soundVelocity: note.soundVelocity,
                material: presetIdentity(material),
                preset: zone ? presetIdentity(zone.preset) : undefined,
                sourceKey: zone && zone.preset !== material ? zone.key : -1,
                shift,
                zones
            }
        );
    }
    return started;
}
