// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): a commit makes a new immutable mapping
// (UserDrumMapping) instead of copying into one shared array. The notes sound with the mapping current at their
// attack, which resolves each key once, at its first use, and keeps that resolution: a held key keeps its source
// preset and source key after a later commit or a change of the preset list.
import { type MIDIPatch } from "../../soundbank/basic_soundbank/midi_patch";
import type { VoiceParameters } from "../../soundbank/types";
import type { SynthesizerPatch } from "../types";
import { GeneratorTypes } from "../../soundbank/basic_soundbank/generator_types";
import { DrumParameterUtils } from "../../midi/drum_parameters";
import type { UserDrumSetParameter } from "../../midi/types";
import type { PresetSelection } from "./sound_bank_manager";

const FALLBACK_PATCH: MIDIPatch = {
    bankMSB: 0,
    bankLSB: 0,
    isGMGSDrum: true,
    program: 0
};

/**
 * Resolves a key's map and program to a preset, as a request without an LSB binding.
 */
type UserDrumResolver = (patch: MIDIPatch) => PresetSelection;

/**
 * What a key of a GS user drum set sounds: a preset of a sound bank, at a key of that preset.
 *
 * @group Synthesizer.Sound Bank Integration
 */
export interface UserDrumKeySource {
    /**
     * The selection that found the source preset: the key's map and program, or the fallback kit.
     */
    readonly selection: PresetSelection;
    /**
     * The source preset.
     */
    readonly preset: SynthesizerPatch;
    /**
     * The key of the source preset the key sounds.
     */
    readonly key: number;
}

/**
 * One committed state of a GS user drum set. It never changes: a commit makes a new one.
 * It is the material of the notes that start on the set while it is current, see {@link UserDrumSet.mapping}.
 */
export class UserDrumMapping implements SynthesizerPatch {
    // MIDIPatchFull fields, the set's
    public readonly program: number;
    public readonly bankMSB = 0;
    public readonly bankLSB = 0;
    public readonly isGMGSDrum = true;
    public readonly name: string;
    public readonly isDrum = true;

    /**
     * The key parameters committed, index is the MIDI key.
     */
    public readonly keyParams: readonly Readonly<UserDrumSetParameter>[];

    /**
     * The key resolutions made so far, null for a key with no source.
     */
    private readonly sources = new Array<UserDrumKeySource | null | undefined>(
        128
    );

    private readonly resolvePatch: UserDrumResolver;

    /**
     * @param set The set it is a state of.
     * @param keyParams The key parameters, copied.
     * @param resolvePatch Resolves the keys.
     */
    public constructor(
        set: UserDrumSet,
        keyParams: readonly Readonly<UserDrumSetParameter>[],
        resolvePatch: UserDrumResolver
    ) {
        this.program = set.program;
        this.name = set.name;
        this.keyParams = keyParams.map((p) => Object.freeze({ ...p }));
        this.resolvePatch = resolvePatch;
    }

    /**
     * The source of a key, resolved at its first use and kept: the preset that the key's map and program select as
     * a request without an LSB binding, else the fallback kit, and the source key.
     * @param midiNote The MIDI key.
     * @returns The source, undefined when no sound bank has drums (or only the user drum sets are present).
     */
    public sourceOf(midiNote: number): UserDrumKeySource | undefined {
        let source = this.sources[midiNote];
        if (source === undefined) {
            source = this.resolve(midiNote);
            this.sources[midiNote] = source;
        }
        return source ?? undefined;
    }

    /**
     * Returns the voice synthesis data for this mapping.
     * @param midiNote the MIDI note number.
     * @param velocity the MIDI velocity.
     * @returns the returned sound data.
     */
    public getVoiceParameters(
        midiNote: number,
        velocity: number
    ): VoiceParameters[] {
        const source = this.sourceOf(midiNote);
        if (!source) return [];
        const params = source.preset.getVoiceParameters(source.key, velocity);

        // Ensure that the key sounds as intended, similarly to 'PGAL' DLS chunk alias
        for (const p of params) {
            if (p.generators[GeneratorTypes.keyNum] < 0)
                p.generators[GeneratorTypes.keyNum] = source.key;
        }
        return params;
    }

    private resolve(midiNote: number): UserDrumKeySource | null {
        const binding = this.keyParams[midiNote];
        let selection = this.resolvePatch({
            bankLSB: binding.sourceDrumSet,
            bankMSB: 0,
            program: binding.program,
            isGMGSDrum: true
        });
        // Protect from binding to self as well
        if (!selection.preset || selection.preset instanceof UserDrumSet) {
            selection = this.resolvePatch(FALLBACK_PATCH);
            if (!selection.preset || selection.preset instanceof UserDrumSet) {
                // No drums at all (only user drum sets are present)
                return null;
            }
        }
        return {
            selection,
            preset: selection.preset,
            key: binding.sourceNoteNumber
        };
    }
}

/**
 * The material a note on a part with the given preset sounds with: the preset itself,
 * or for a GS user drum set its current mapping.
 * @param preset The part's preset.
 */
export function soundMaterial(preset: SynthesizerPatch): SynthesizerPatch {
    return preset instanceof UserDrumSet ? preset.mapping : preset;
}

/**
 * A GS User drum set that allows mapping each MIDI key to a different preset and key.
 * This is used for the virtual GS user drum preset.
 * Each of the 128 MIDI keys can be independently bound to any `MIDIPatch`
 * and a specific key within that patch.
 */
export class UserDrumSet implements SynthesizerPatch {
    // MIDIPatchFull fields
    public program;
    public readonly bankMSB = 0;
    public readonly bankLSB = 0;
    public readonly isGMGSDrum = true;
    public readonly name;
    public isDrum = true;

    /**
     * The key parameters for this drum set.
     * Index is the MIDI key, value are the parameters for this key.
     */
    public readonly keyParams: UserDrumSetParameter[] = [];

    /**
     * Callback that resolves a `MIDIPatch` to a preset selection.
     * Provided by the `SoundBankManager`.
     */
    private readonly resolvePatch: UserDrumResolver;

    private _mapping: UserDrumMapping;

    /**
     * Creates a new custom drum set.
     * @param program the MIDI program number for this drum set.
     * @param name the display name of this drum set.
     * @param resolvePatch a callback that selects a preset for a `MIDIPatch` as a request without an LSB binding.
     *   Used to look up the actual preset when a key is first played.
     */
    public constructor(
        program: number,
        name: string,
        resolvePatch: UserDrumResolver
    ) {
        this.program = program;
        this.name = name;
        this.resolvePatch = resolvePatch;

        for (let i = 0; i < 128; i++) {
            this.keyParams.push({
                ...DrumParameterUtils.DEFAULT_USER_DATA[i]
            });
        }
        // Correct init
        this.reset();
        this._mapping = new UserDrumMapping(
            this,
            this.keyParams,
            this.resolvePatch
        );
    }

    /**
     * The mapping the notes that start on this set sound with, made by the last {@link commit}.
     * Changes to the set are only heard after the program change that selects it.
     */
    public get mapping(): UserDrumMapping {
        return this._mapping;
    }

    /**
     * Resets the drum set.
     * The notes keep playing the last committed mapping until the next {@link commit}.
     */
    public reset(): void {
        // Initialize all 128 keys to the default drum patch
        for (let i = 0; i < 128; i++) {
            DrumParameterUtils.copyIntoUser(
                DrumParameterUtils.DEFAULT_USER_DATA[i],
                this.keyParams[i]
            );
        }
    }

    /**
     * Makes the notes that start from now on play the current key parameters, with a new mapping.
     * Called by the program change that selects this set.
     * @returns The replaced mapping. Its cached voices can be purged: the notes that still sound with it
     * build their voices again from its kept resolutions.
     */
    public commit(): UserDrumMapping {
        const replaced = this._mapping;
        this._mapping = new UserDrumMapping(
            this,
            this.keyParams,
            this.resolvePatch
        );
        return replaced;
    }

    /**
     * Makes a new mapping of the committed key parameters, whose keys resolve against the current presets,
     * after the preset list changed. The notes that sound keep their mapping.
     * @returns The replaced mapping.
     */
    public renew(): UserDrumMapping {
        const replaced = this._mapping;
        this._mapping = new UserDrumMapping(
            this,
            replaced.keyParams,
            this.resolvePatch
        );
        return replaced;
    }

    /**
     * Gets a snapshot of this User Drum Set instance.
     */
    public getSnapshot(): UserDrumSetParameter[] {
        return this.keyParams.map((param) => ({ ...param }));
    }

    /**
     * Returns the voice synthesis data of the current mapping.
     * @param midiNote the MIDI note number.
     * @param velocity the MIDI velocity.
     * @returns the returned sound data.
     */
    public getVoiceParameters(
        midiNote: number,
        velocity: number
    ): VoiceParameters[] {
        return this._mapping.getVoiceParameters(midiNote, velocity);
    }
}
