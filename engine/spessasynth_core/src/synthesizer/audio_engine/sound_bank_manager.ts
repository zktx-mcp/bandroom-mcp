// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): every preset of a sound bank with a role in a
// performance stays a candidate of its own bank, and the first preset at a number wins only within that bank; banks
// without a role keep the shared first-bank override. Selection takes the request's LSB binding and records what it
// selected and why (selectPreset). A drum kit a use chose from the bound bank is that bank's own in GM2 and XG too,
// which have no bank number for it. The GS user drum sets resolve against the current presets again after a change of
// the list. Removing the banks releases them without destroying them, since other holders may still use them.
import type { MIDISystem } from "../../soundbank/types";
import type { BasicSoundBank } from "../../soundbank/basic_soundbank/basic_soundbank";
import { BasicPreset } from "../../soundbank/basic_soundbank/basic_preset";
import {
    type MIDIPatch,
    type MIDIPatchFull,
    MIDIPatchTools,
    type PatchAdmissionGround,
    type PatchEligibility,
    type PatchSelectionTerm,
    type PatchSelectionTest
} from "../../soundbank/basic_soundbank/midi_patch";
import { BankSelectHacks } from "../../utils/midi_hacks";
import type {
    SoundBankManagerListEntry,
    SoundBankRole,
    SynthesizerPatch
} from "../types";
import { UserDrumSet } from "./user_drum_set";
import { GS_USER_DRUM_1, GS_USER_DRUM_2 } from "./synth_constants";

/**
 * A modified version of basic preset that seamlessly integrates bank offset.
 * It belongs to one listed sound bank, which it names with that bank's role.
 */
class SoundBankManagerPreset extends BasicPreset implements SynthesizerPatch {
    /**
     * The ID of the listed sound bank this preset belongs to.
     */
    public readonly soundBankID: string;
    /**
     * The role of that sound bank, undefined for a bank without one.
     */
    public readonly role: SoundBankRole | undefined;

    public constructor(p: BasicPreset, entry: SoundBankManagerListEntry) {
        super(p.parentSoundBank, p.globalZone);
        this.bankMSB = BankSelectHacks.addBankOffset(
            p.bankMSB,
            entry.bankOffset,
            true
        );

        this.name = p.name;
        this.bankLSB = p.bankLSB;
        this.isGMGSDrum = p.isGMGSDrum;
        this.program = p.program;

        this.genre = p.genre;
        this.morphology = p.morphology;
        this.library = p.library;
        this.zones = p.zones;

        this.soundBankID = entry.id;
        this.role = entry.role;
    }
}

/**
 * The ID of the listed sound bank a preset belongs to.
 * @param preset A preset the {@link SoundBankManager} selected.
 * @returns The ID, or undefined for a preset of no listed bank (a GS user drum set, a fallback preset).
 */
export function soundBankOf(preset: SynthesizerPatch): string | undefined {
    return preset instanceof SoundBankManagerPreset
        ? preset.soundBankID
        : undefined;
}

/**
 * One preset selection as the sound bank manager decided it.
 *
 * @group Synthesizer.Sound Bank Integration
 */
export interface PresetSelection {
    /**
     * The patch the selection was asked for: the part's stored numbers, before the selection's own replacement of a
     * GM/GS drum request in GM2 or XG.
     */
    readonly request: Readonly<MIDIPatch>;
    /**
     * The MIDI system the selection was made for.
     */
    readonly system: MIDISystem;
    /**
     * The LSB binding the request came with: the ID of the sound bank its bank LSB names, undefined for none.
     * A binding that names no listed bank with a role selects as no binding does.
     */
    readonly binding: string | undefined;
    /**
     * The selected preset, undefined when no preset was found.
     */
    readonly preset: SynthesizerPatch | undefined;
    /**
     * The ID of the sound bank the selected preset belongs to, undefined for a GS user drum set or none.
     */
    readonly soundBank: string | undefined;
    /**
     * The first test that selected it, `chosenKit` for a drum kit a use chose from the bound bank (GM2 and XG),
     * `userDrumSet` for a GS user drum set, undefined for none.
     */
    readonly test: PatchSelectionTest | "chosenKit" | "userDrumSet" | undefined;
    /**
     * The comparison of that test that admitted the preset.
     */
    readonly term: PatchSelectionTerm | undefined;
    /**
     * Its ground: the preset's number, or the sound bank the binding names.
     */
    readonly ground: PatchAdmissionGround | undefined;
}

/**
 * The least position the legacy studio route gave a sound bank of each role (the default 0, an alternate 1).
 * A binding admits its bank at the `anyBank` test's bank LSB term when the request's bank MSB is at most that:
 * only then did the bank's position equal the larger of the two numbers at every position the role allows.
 */
const LEAST_POSITION: Record<SoundBankRole, number> = {
    default: 0,
    alternate: 1
};

/**
 * Manages the sound banks of the parent {@link SpessaSynthProcessor}.
 *
 * It can be accessed through {@link SpessaSynthProcessor.soundBankManager}.
 *
 * @group Synthesizer.Sound Bank Integration
 */
export class SoundBankManager {
    /**
     * All the sound banks, ordered from the most important to the least.
     */
    public soundBankList: SoundBankManagerListEntry[] = [];
    /**
     * The two GS user drum sets, available on programs 65 and 66.
     * These override any sound bank presets at those program numbers.
     * Note that these are not selectable in XG mode (implied by the bank selection system)
     * @internal
     */
    public readonly userDrumSets: readonly [UserDrumSet, UserDrumSet];
    private readonly presetListChangeCallback: (resetSynth: boolean) => unknown;
    private readonly bankRemovedCallback?: (bank: BasicSoundBank) => unknown;

    private selectablePresetList: SoundBankManagerPreset[] = [];

    /**
     * @internal
     * @param presetListChangeCallback Supplied by the parent synthesizer class,
     * this is called whenever the preset list changes.
     * The argument tells if the synthesizer should reset after updating its channels.
     * @param bankRemovedCallback Called when a sound bank leaves the manager (deleted, replaced or released),
     * so the synthesizer can drop what it holds of it.
     */
    public constructor(
        presetListChangeCallback: (resetSynth: boolean) => unknown,
        bankRemovedCallback?: (bank: BasicSoundBank) => unknown
    ) {
        this.presetListChangeCallback = presetListChangeCallback;
        this.bankRemovedCallback = bankRemovedCallback;

        // Patch resolver for GS user drum: a key's map and program, without a binding
        const resolvePatch = (patch: MIDIPatch) =>
            this.selectPreset(patch, this.systemGetter(), false, undefined);

        this.userDrumSets = [
            new UserDrumSet(GS_USER_DRUM_1, "User Drum Set 1", resolvePatch),
            new UserDrumSet(GS_USER_DRUM_2, "User Drum Set 2", resolvePatch)
        ];
    }

    private _presetList: MIDIPatchFull[] = [];

    /**
     * The list of all presets in the sound bank stack with bank offsets applied.
     * A bank with a role lists its presets even where another bank has the same numbers.
     *
     * > **Warning**
     * >
     * > `isDrum` is the correct way of distinguishing between drum and melodic presets.
     * >
     * > _Do not_ use `isGMGSDrum` as the indication!
     */
    public get presetList() {
        return [...this._presetList];
    }

    /**
     * The current sound bank priority order.
     *
     * Presets in the first bank override the second bank if they have the same MIDI patch and so on.
     * Banks with a role do not override each other: at the same numbers, the earlier one comes first.
     * @returns The IDs of the sound banks in the current order.
     */
    public get priorityOrder() {
        return this.soundBankList.map((s) => s.id);
    }

    /**
     * The current sound bank priority order.
     *
     * Presets in the first bank override the second bank if they have the same MIDI patch and so on.
     * @param newList The new order of sound bank IDs.
     */
    public set priorityOrder(newList: string[]) {
        // Banks missing from the list keep their relative order at the end
        const rank = (id: string) => {
            const index = newList.indexOf(id);
            return index === -1 ? newList.length : index;
        };
        this.soundBankList.sort((a, b) => rank(a.id) - rank(b.id));
        this.generatePresetList();
    }

    /**
     * A getter that returns the current MIDI system.
     * Used by the custom drum sets to resolve patches.
     * @internal
     */
    public systemGetter: () => MIDISystem = () => "gs";

    /**
     * This method removes a sound bank with a given ID from the sound bank list.
     * @param id The ID of the sound bank to delete.
     * @param reset If the synthesizer should reset (put every channel's controllers back to defaults) after the change.
     * Set it to `false` to keep a song playing, the channels then only update to the new presets.
     * @throws Error An error if there's no sound bank with the given ID.
     */
    public deleteSoundBank(id: string, reset = true) {
        const index = this.soundBankList.findIndex((s) => s.id === id);
        if (index === -1) {
            throw new Error(`No sound bank with id "${id}"`);
        }
        const [removed] = this.soundBankList.splice(index, 1);
        this.bankRemoved(removed.soundBank);
        this.generatePresetList(reset);
    }

    // noinspection JSUnusedGlobalSymbols
    /**
     * Adds a new sound bank with a given ID, or replaces an existing one.
     * @param bank The sound bank to add.
     * @param id The unique ID to assign to the sound bank.
     * If a sound bank with this ID already exists, it will be replaced.
     * @param bankOffset The bank offset of the sound bank. Offsets the bank MSB value of all presets in this sound bank.
     * Presets that would end up above bank 127 are left out.
     * @param reset If the synthesizer should reset (put every channel's controllers back to defaults) after the change.
     * Set it to `false` to keep a song playing, the channels then only update to the new presets.
     * @param role The role of the sound bank in a performance, see {@link SoundBankRole}.
     * Leave it undefined for a bank without one.
     */
    public addSoundBank(
        bank: BasicSoundBank,
        id: string,
        bankOffset = 0,
        reset = true,
        role?: SoundBankRole
    ) {
        const foundBank = this.soundBankList.find((s) => s.id === id);
        if (foundBank === undefined) {
            this.soundBankList.push({
                id: id,
                soundBank: bank,
                bankOffset: bankOffset,
                role
            });
        } else {
            // Replace
            const old = foundBank.soundBank;
            foundBank.soundBank = bank;
            foundBank.bankOffset = bankOffset;
            foundBank.role = role;
            this.bankRemoved(old);
        }
        this.generatePresetList(reset);
    }

    /**
     * Rebuilds the preset list from the current sound banks.
     * Call it after editing a sound bank that is already added,
     * for example after adding, removing or renumbering presets.
     *
     * The synthesizer then updates its channels to the new presets without resetting,
     * see {@link SpessaSynthProcessor.refreshPresets}.
     */
    public refresh() {
        this.generatePresetList(false);
    }

    /**
     * Gets a given preset from the sound bank stack, for a request without an LSB binding.
     * @param patch The MIDI patch to search for.
     * @param system The MIDI system to select the preset for.
     * @param channel10 If the request comes from channel 10, see {@link MIDIPatchTools.selectPatch}.
     * @returns The preset with the added bank offset or undefined if no sound banks are present.
     * @internal
     */
    public getPreset(
        patch: MIDIPatch,
        system: MIDISystem,
        channel10 = false
    ): SynthesizerPatch | undefined {
        return this.selectPreset(patch, system, channel10, undefined).preset;
    }

    /**
     * Selects a preset from the sound bank stack: the one selection every caller uses.
     * @param patch The MIDI patch to search for: the stored numbers, the written bank LSB included.
     * @param system The MIDI system to select the preset for.
     * @param channel10 If the request comes from channel 10, see {@link MIDIPatchTools.selectPatch}.
     * @param binding The LSB binding of the request: the ID of the sound bank its bank LSB names, or undefined.
     * @param kit If the request's use asks for a GM/GS drum kit of that bank by its program, see
     * {@link SynthMethodOptions.kit}.
     * @returns The selection.
     * @internal
     */
    public selectPreset(
        patch: MIDIPatch,
        system: MIDISystem,
        channel10: boolean,
        binding: string | undefined,
        kit = false
    ): PresetSelection {
        // The numbers only: a preset can be the request (a locked part)
        const request: MIDIPatch = {
            bankMSB: patch.bankMSB,
            bankLSB: patch.bankLSB,
            program: patch.program,
            isGMGSDrum: patch.isGMGSDrum
        };
        if (
            this.soundBankList.length === 0 ||
            this.selectablePresetList.length === 0
        ) {
            return {
                request,
                system,
                binding,
                preset: undefined,
                soundBank: undefined,
                test: undefined,
                term: undefined,
                ground: undefined
            };
        }

        const bound = this.soundBankList.find(
            (s) => s.id === binding && s.role !== undefined
        );
        // GM2 and XG ask for drums by a bank number, and a GM/GS kit has none.
        // Its program alone would lose the bank it was chosen from, or its being a kit
        if (kit && bound && BankSelectHacks.isSystemXG(system)) {
            const chosen = this.selectablePresetList.find(
                (p) =>
                    p.soundBankID === bound.id &&
                    p.isGMGSDrum &&
                    p.program === patch.program
            );
            if (chosen)
                return {
                    request,
                    system,
                    binding,
                    preset: chosen,
                    soundBank: chosen.soundBankID,
                    test: "chosenKit",
                    term: "program",
                    ground: "source"
                };
        }
        const selection = MIDIPatchTools.select(
            this.selectablePresetList,
            patch,
            system,
            channel10,
            // The selection's own replacement of a drum request carries no binding
            (asked, normalized) =>
                this.eligibility(asked, normalized ? undefined : bound)
        );
        const preset = selection.preset;
        // The GS user drum sets exist in every map except the SC-55 map (bank LSB 1),
        // And drum parts ignore the bank MSB (measured on the SC-88 and SC-88Pro).
        // A kit of the sound banks at the same program hides them
        if (
            !BankSelectHacks.isSystemXG(system) &&
            patch.isGMGSDrum &&
            patch.bankLSB !== 1 &&
            !(preset.isGMGSDrum && preset.program === patch.program)
        ) {
            const drumSet = this.userDrumSets.find(
                (d) => d.program === patch.program
            );
            if (drumSet)
                return {
                    request,
                    system,
                    binding,
                    preset: drumSet,
                    soundBank: undefined,
                    test: "userDrumSet",
                    term: "program",
                    ground: "number"
                };
        }
        return {
            request,
            system,
            binding,
            preset,
            soundBank: preset.soundBankID,
            test: selection.test,
            term: selection.term,
            ground: selection.ground
        };
    }

    /**
     * Releases every sound bank without destroying it: a bank's data stays with whoever else holds it,
     * and the garbage collector frees what nobody holds.
     *
     * @internal
     */
    public destroy() {
        for (const s of this.soundBankList) {
            this.bankRemovedCallback?.(s.soundBank);
        }
        this.soundBankList = [];
        this.selectablePresetList = [];
        this._presetList = [];
    }

    /**
     * The bank LSB comparisons of one request (MIDIPatchTools.select).
     * - A bank without a role compares every number as it is.
     * - With a binding, a comparison with the request's bank LSB admits the bound bank's presets and no other.
     *   The `anyBank` term admits them when the request's bank MSB is at most the least position of the bound
     *   bank's role. Otherwise it admits the default bank's presets at their own bank LSB.
     * - Without a binding, both admit the default bank's presets at their own bank LSB.
     * - A comparison with 0 admits the default bank's presets at their own bank LSB 0, never an alternate's.
     * @param request The request, after the selection's own replacement.
     * @param bound The listed bank the binding names, undefined for none.
     */
    private eligibility(
        request: MIDIPatch,
        bound: SoundBankManagerListEntry | undefined
    ): PatchEligibility<SoundBankManagerPreset> {
        const boundID = bound?.id;
        const boundAtAnyBank =
            bound?.role !== undefined &&
            request.bankMSB <= LEAST_POSITION[bound.role];
        const atOwnLSB = (c: SoundBankManagerPreset, lsb: number) =>
            c.role !== "alternate" && c.bankLSB === lsb;
        return {
            requestLSB: (c) => {
                if (c.role === undefined)
                    return c.bankLSB === request.bankLSB ? "number" : undefined;
                if (boundID !== undefined)
                    return c.soundBankID === boundID ? "source" : undefined;
                return atOwnLSB(c, request.bankLSB) ? "number" : undefined;
            },
            zeroLSB: (c) => atOwnLSB(c, 0),
            anyBankLSB: (c, bank) => {
                if (c.role === undefined)
                    return c.bankLSB === bank ? "number" : undefined;
                if (boundAtAnyBank)
                    return c.soundBankID === boundID ? "source" : undefined;
                return atOwnLSB(c, bank) ? "number" : undefined;
            }
        };
    }

    private bankRemoved(bank: BasicSoundBank) {
        // The same bank can be added under another ID,
        // Its samples are still in use then
        if (!this.soundBankList.some((s) => s.soundBank === bank)) {
            this.bankRemovedCallback?.(bank);
        }
    }

    private generatePresetList(resetSynth = true) {
        const presetList = new Array<SoundBankManagerPreset>();

        // The first preset at a number wins within its namespace:
        // each bank with a role is one, and the banks without a role share one
        const namespaces = new Map<string | undefined, Set<string>>();
        // Every number a bank holds, for the user drum sets they hide
        const held = new Set<string>();

        for (const s of this.soundBankList) {
            const bank = s.soundBank;
            const bankOffset = s.bankOffset;
            const namespace = s.role === undefined ? undefined : s.id;
            let added = namespaces.get(namespace);
            if (!added) {
                added = new Set<string>();
                namespaces.set(namespace, added);
            }
            for (const p of bank.presets) {
                // A preset offset past bank 127 can't be selected.
                // For RMIDI spec compliance.
                if (
                    p.bankMSB + bankOffset > 127 &&
                    !BankSelectHacks.isXGDrum(p.bankMSB)
                ) {
                    continue;
                }
                const selectablePreset = new SoundBankManagerPreset(p, s);
                const key = selectablePreset.toMIDIString();
                if (!added.has(key)) {
                    added.add(key);
                    held.add(key);
                    presetList.push(selectablePreset);
                }
            }
        }
        presetList.sort(MIDIPatchTools.compare.bind(MIDIPatchTools));
        this.selectablePresetList = presetList;
        // If there are no presets, don't report as having GS user drums.
        // A preset of a sound bank at the same place hides the user drum set
        const reported: SynthesizerPatch[] = [...presetList];
        if (presetList.length > 0) {
            for (const drumSet of this.userDrumSets) {
                if (!held.has(MIDIPatchTools.toMIDIString(drumSet))) {
                    reported.push(drumSet);
                }
            }
            reported.sort(MIDIPatchTools.compare.bind(MIDIPatchTools));
        }
        this._presetList = reported.map((p) => {
            return {
                bankMSB: p.bankMSB,
                bankLSB: p.bankLSB,
                program: p.program,
                isGMGSDrum: p.isGMGSDrum,
                name: p.name,
                isDrum: p.isDrum
            };
        });
        // The committed user drum sets resolve their keys against the new presets.
        // Notes keep the mappings they sound with
        for (const drumSet of this.userDrumSets) drumSet.renew();
        this.presetListChangeCallback(resetSynth);
    }
}
