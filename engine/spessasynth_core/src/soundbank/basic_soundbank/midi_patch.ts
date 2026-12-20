// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): preset selection is one ordered search
// (MIDIPatchTools.select) whose bank LSB comparisons ask an eligibility which candidates they admit and on which
// ground, and which records the test, term and ground that selected the preset. selectPatch is that search with
// every number compared as it is, its result unchanged.
import type { MIDISystem } from "../types";
import { BankSelectHacks } from "../../utils/midi_hacks";
import { SpessaLog } from "../../utils/loggin";
import { ConsoleColors } from "../../utils/other";

/**
 * The test of the preset selection that selected a preset, in the order the search runs them.
 *
 * - `exact`: program, bank MSB, bank LSB and drum flag.
 * - `kitAtMap`, `kitAtProgram`, `drumAtProgram`, `anyDrums`: a GM/GS drum request: a kit at the program and the map
 *   (bank LSB), a kit at the program, a drum preset at the program, any drums.
 * - `xgKitAtProgram`, `xgDrumAtProgram`, `xgAnyDrums`: an XG or GM2 drum request.
 * - `firstPreset`: a melodic request whose program no melodic preset has.
 * - `variationBank`, `effectBank`, `defaultBank`, `baseBank`: XG and GM2 melodic tests at bank LSB 0: the SF2
 *   variation stored as the MSB, the sound effect banks 64 and 126, the default bank of the system, bank 0.
 * - `capital`: GS and GM, bank MSB 0 at the request's bank LSB.
 * - `lsbTier`: XG and GM2, the request's bank LSB.
 * - `msbTier`: GS and GM, the request's bank MSB.
 * - `anyBank`: either bank number equal to the larger of the request's two.
 * - `firstOfProgram`: the first melodic preset of the program.
 *
 * @group Sound Banks.MIDI Patch System
 */
export type PatchSelectionTest =
    | "exact"
    | "kitAtMap"
    | "kitAtProgram"
    | "drumAtProgram"
    | "anyDrums"
    | "xgKitAtProgram"
    | "xgDrumAtProgram"
    | "xgAnyDrums"
    | "firstPreset"
    | "variationBank"
    | "effectBank"
    | "defaultBank"
    | "baseBank"
    | "capital"
    | "lsbTier"
    | "msbTier"
    | "anyBank"
    | "firstOfProgram";

/**
 * Which comparison of the selecting test admitted the preset:
 * its bank LSB, its bank MSB, or only its program and drum flags.
 *
 * @group Sound Banks.MIDI Patch System
 */
export type PatchSelectionTerm = "bankLSB" | "bankMSB" | "program";

/**
 * Why a comparison admitted a preset: its number, or the sound bank the request's binding names.
 *
 * @group Sound Banks.MIDI Patch System
 */
export type PatchAdmissionGround = "number" | "source";

/**
 * The bank LSB comparisons of one selection request. Each test of the search admits a candidate through these;
 * the other comparisons are on the numbers. The search never reorders candidates.
 *
 * @group Sound Banks.MIDI Patch System
 */
export interface PatchEligibility<T extends MIDIPatchFull> {
    /**
     * A comparison of the candidate's bank LSB with the request's bank LSB.
     * @returns The ground that admits the candidate, or undefined.
     */
    requestLSB(candidate: T): PatchAdmissionGround | undefined;

    /**
     * A comparison of the candidate's bank LSB with 0. The negative condition of the SF2 variation test is the
     * negation of the same comparison.
     */
    zeroLSB(candidate: T): boolean;

    /**
     * The bank LSB term of the `anyBank` test: the candidate's bank LSB equal to `bank`,
     * the larger of the request's bank MSB and bank LSB.
     * @returns The ground that admits the candidate, or undefined.
     */
    anyBankLSB(candidate: T, bank: number): PatchAdmissionGround | undefined;
}

/**
 * The result of a preset selection: the preset, and the test, term and ground that selected it.
 *
 * @group Sound Banks.MIDI Patch System
 */
export interface PatchSelection<T extends MIDIPatchFull> {
    preset: T;
    test: PatchSelectionTest;
    term: PatchSelectionTerm;
    ground: PatchAdmissionGround;
}

/**
 * Every bank LSB compared as it is, as a single sound bank or a stack of native banks holds it.
 * @param request The request.
 */
function nativeEligibility<T extends MIDIPatchFull>(
    request: MIDIPatch
): PatchEligibility<T> {
    return {
        requestLSB: (candidate) =>
            candidate.bankLSB === request.bankLSB ? "number" : undefined,
        zeroLSB: (candidate) => candidate.bankLSB === 0,
        anyBankLSB: (candidate, bank) =>
            candidate.bankLSB === bank ? "number" : undefined
    };
}

/**
 * SpessaSynth 4.0 brings the full bank LSB support in the API.
 *
 * The system now operates on _MIDI Patches_ - a way of selecting MIDI presets using 4 properties,
 * compatible with GM, GS, XG and GM2.
 * The existing MIDI files will continue to work as the preset selection system has been fine-tuned for various types of MIDI files.
 *
 * @group Sound Banks.MIDI Patch System
 */
export interface MIDIPatch {
    /**
     * The MIDI program number.
     */
    program: number;

    /**
     * Bank MSB (CC#0) of this patch.
     *
     * It is used for sound variation in GS, and for channel type in XG and GM2.
     * This means that with bank MSB of 127 for example, a channel in XG mode will turn into a drum channel.
     */
    bankMSB: number;

    /**
     * Bank LSB (CC#32) of this patch.
     *
     * This is mostly used in XG and GM2 for selecting variations of instruments, much like MSB in GS.
     *
     * > **Note**
     * >
     * > The SF2 format does not support writing the bank LSB number so the `wBank` is still interpreted as both and flattened when writing.
     */
    bankLSB: number;

    /**
     * If the preset is marked as GM/GS drum preset.
     *
     * This flag is exclusive to GM and GS systems. These don't use bank MSB as a drum flag.
     * GM has channel 9 hardcoded as drums, and GS has a system exclusive for setting them.
     * This allows XG and GS drums to coexist in a single sound bank and can be thought of as bank 128 in SF2.
     *
     * > **Warning**
     * >
     * > The `isGMGSDrum` flag being set does *not* necessarily mean that this patch is a drum patch!
     * > The {@link MIDIPatchFull} sent with the `presetListChange` event provides an additional property `isDrum` which correctly identifies drums across all MIDI systems.
     */
    isGMGSDrum: boolean;
}

/**
 * An extended version of {@link MIDIPatch} containing two new properties.
 * This object is sent with the `presetListChange` event of the synthesizer,
 * and it is what {@link BasicPreset} implements.
 *
 * @group Sound Banks.MIDI Patch System
 */
export interface MIDIPatchFull extends MIDIPatch {
    /**
     * The name of the patch.
     */
    name: string;

    /**
     * Indicates if this patch is a drum patch.
     * This is the recommended way of determining if this is a drum preset.
     *
     * If this value is true:
     * - If `isGMGSDrum` is true, then this is a GM/GS drum preset.
     * - If `isGMGSDrum` is false, then this is a GM2/XG drum preset.
     *
     * > **Tip**
     * >
     * > This is the recommended way of determining if this is a drum preset.
     */
    isDrum: boolean;
}

/**
 * A class containing useful functions for working with MIDI patches.
 *
 * @group Sound Banks.MIDI Patch System
 */
export class MIDIPatchTools {
    /**
     * Converts a given {@link MIDIPatch} to a string.
     * The format is:
     * - `DRUM:bankMSB:bankLSB:program` for `isGMGSDrum` set to `true`.
     * - `bankLSB:bankMSB:program` for `isGMGSDrum` set to `false`.
     * @param patch The patch to convert.
     */
    public static toMIDIString(patch: MIDIPatch) {
        if (patch.isGMGSDrum) {
            return `DRUM:${patch.bankMSB}:${patch.bankLSB}:${patch.program}`;
        }
        return `${patch.bankLSB}:${patch.bankMSB}:${patch.program}`;
    }

    // noinspection JSUnusedGlobalSymbols
    /**
     * Gets {@link MIDIPatch} from a given string.
     * @param string The string in the {@link MIDIPatchTools.toMIDIString} format.
     */
    public static fromMIDIString(string: string): MIDIPatch {
        const parts = string.split(":");
        if (string.startsWith("DRUM")) {
            // DRUM:MSB:LSB:program,
            // DRUM:program (older format LSB = 0)
            // Or LSB:MSB:program
            if (parts.length !== 4 && parts.length !== 2) {
                throw new Error(`Invalid MIDI string: ${string}`);
            }
            const long = parts.length === 4;
            return {
                bankMSB: long ? Number.parseInt(parts[1]) : 0,
                bankLSB: long ? Number.parseInt(parts[2]) : 0,
                program: Number.parseInt(parts[parts.length - 1]),
                isGMGSDrum: true
            };
        }
        // LSB:MSB:program
        if (parts.length !== 3) {
            throw new Error(`Invalid MIDI string: ${string}`);
        }
        return {
            bankLSB: Number.parseInt(parts[0]),
            bankMSB: Number.parseInt(parts[1]),
            program: Number.parseInt(parts[2]),
            isGMGSDrum: false
        };
    }

    /**
     * Converts a given {@link MIDIPatchFull} to string.
     * The format is:
     * - `<MIDIPatch string> D <name>` for `isDrum` set to `true`.
     * - `<MIDIPatch string> M <name>` for `isDrum` set to `false`.
     * @param patch The patch to convert.
     */
    public static toFullMIDIString(patch: MIDIPatchFull) {
        return `${this.toMIDIString(patch)} ${patch.isDrum ? "D" : "M"} ${patch.name}`;
    }

    // noinspection JSUnusedGlobalSymbols
    /**
     * Gets {@link MIDIPatchFull} from a given string.
     * @param string The string in the {@link MIDIPatchTools.toFullMIDIString} format.
     */
    public static fromFullMIDIString(string: string): MIDIPatchFull {
        const firstSpace = string.indexOf(" ");
        const secondSpace = string.indexOf(" ", firstSpace + 1);

        if (firstSpace === -1 || secondSpace === -1)
            throw new Error(`Invalid named MIDI string: ${string}`);

        const midiPart = string.slice(0, firstSpace);
        const drumMode = string.slice(firstSpace + 1, secondSpace);
        const name = string.slice(Math.max(0, secondSpace + 1));
        const patch = MIDIPatchTools.fromMIDIString(midiPart);

        return {
            ...patch,
            isDrum: drumMode === "D",
            name
        };
    }

    /**
     * Checks if two MIDI patches represent the same one.
     * @param patch1 The first patch.
     * @param patch2 The second patch.
     */
    public static matches(patch1: MIDIPatch, patch2: MIDIPatch) {
        if (patch1.isGMGSDrum || patch2.isGMGSDrum) {
            // Drum kits are told apart by the program,
            // The MSB and the LSB
            return (
                patch1.isGMGSDrum === patch2.isGMGSDrum &&
                patch1.program === patch2.program &&
                patch1.bankMSB === patch2.bankMSB &&
                patch1.bankLSB === patch2.bankLSB
            );
        }
        return (
            patch1.program === patch2.program &&
            patch1.bankLSB === patch2.bankLSB &&
            patch1.bankMSB === patch2.bankMSB
        );
    }

    /**
     * A comparison function for `.sort()` or `.toSorted()`,
     * ordering the patches in ascending order: by program, then bank MSB, then bank LSB, with GM/GS drums last.
     * @param a The first patch.
     * @param b The second patch.
     */
    public static compare(a: MIDIPatch, b: MIDIPatch): number {
        // Force drum presets to be last
        if (a.isGMGSDrum && !b.isGMGSDrum) return 1;
        if (!a.isGMGSDrum && b.isGMGSDrum) return -1;

        // First, sort by program
        if (a.program !== b.program) return a.program - b.program;

        // Next, sort by bankMSB
        if (a.bankMSB !== b.bankMSB) return a.bankMSB - b.bankMSB;

        // Finally, sort by bankLSB
        return a.bankLSB - b.bankLSB;
    }

    /**
     * Checks if the given {@link MIDIPatchFull} is an XG/GM2 drum patch.
     * @param p The patch to check.
     */
    public static isXGDrum(p: MIDIPatchFull) {
        return p.isDrum && !p.isGMGSDrum;
    }

    /**
     * A sophisticated patch selection system based on the MIDI Patch system.
     * This is the algorithm that the synthesizer uses for selecting presets.
     * @param patches The {@link MIDIPatchFull} array to select from.
     * @param patch The {@link MIDIPatch} to select.
     * @param system The MIDI system to select for.
     * @param channel10 If the request comes from channel 10 (of any group of 16 channels).
     * In XG, such a request with the bank MSB 126 that has no exact match falls back to drums instead of melodic presets,
     * as channel 10 cannot become melodic there.
     * @returns The selected patch.
     * @throws Error An error if the array is empty.
     */
    public static selectPatch<T extends MIDIPatchFull>(
        patches: T[],
        patch: MIDIPatch,
        system: MIDISystem,
        channel10 = false
    ): T {
        // The caller's preset type selects, so the selected preset is of that type
        return this.select<T>(
            patches,
            patch,
            system,
            channel10,
            nativeEligibility
        ).preset;
    }

    /**
     * The preset selection: one ordered search over the candidates, each test a single `find` in candidate order.
     * The bank LSB comparisons admit a candidate through the eligibility, every other comparison on the numbers.
     * Admission never reorders the candidates, and the order never admits one.
     * @param patches The candidates, in their order.
     * @param patch The request.
     * @param system The MIDI system to select for.
     * @param channel10 If the request comes from channel 10, see {@link selectPatch}.
     * @param eligibility Gives the bank LSB comparisons of the request the search makes. A GM/GS drum request in
     * GM2 or XG is replaced by the system's drum bank at bank LSB 0 first (`normalized`).
     * @returns The selected preset, and the test, term and ground that selected it.
     * @throws Error An error if the array is empty.
     * @internal
     */
    public static select<T extends MIDIPatchFull>(
        patches: T[],
        patch: MIDIPatch,
        system: MIDISystem,
        channel10: boolean,
        eligibility: (
            request: MIDIPatch,
            normalized: boolean
        ) => PatchEligibility<T>
    ): PatchSelection<T> {
        if (patches.length === 0) {
            throw new Error("No presets!");
        }
        let normalized = false;
        if (patch.isGMGSDrum && BankSelectHacks.isSystemXG(system)) {
            // GM/GS drums with XG. This shouldn't happen. Force XG drums.
            patch = {
                ...patch,
                isGMGSDrum: false,
                bankLSB: 0,
                bankMSB: BankSelectHacks.getDrumBank(system)
            };
            normalized = true;
        }
        const admits = eligibility(patch, normalized);
        const { isGMGSDrum, bankLSB, bankMSB, program } = patch;
        const isXG = BankSelectHacks.isSystemXG(system);
        const xgDrums = BankSelectHacks.isXGDrum(bankMSB) && isXG;
        // The XG SFX kits stay melodic on an exact match, but on channel 10 the fallback must keep the drums
        const xgDrumFallback =
            xgDrums || (channel10 && system === "xg" && bankMSB === 126);

        const selected = (
            preset: T,
            test: PatchSelectionTest,
            term: PatchSelectionTerm = "program",
            ground: PatchAdmissionGround = "number"
        ): PatchSelection<T> => {
            if (test !== "exact")
                SpessaLog.info(
                    `%cPreset %c${MIDIPatchTools.toMIDIString(patch)}%c not found. (${system}) Replaced with %c${this.toFullMIDIString(preset)}`,
                    ConsoleColors.warn,
                    ConsoleColors.unrecognized,
                    ConsoleColors.warn,
                    ConsoleColors.value
                );
            return { preset, test, term, ground };
        };
        // A test on the request's bank LSB, the other numbers compared as they are
        const byRequestLSB = (test: PatchSelectionTest, p: T | undefined) =>
            p ? selected(p, test, "bankLSB", admits.requestLSB(p)) : undefined;

        // Check for exact match
        const exact = byRequestLSB(
            "exact",
            patches.find(
                (p) =>
                    p.isGMGSDrum === isGMGSDrum &&
                    p.program === program &&
                    p.bankMSB === bankMSB &&
                    admits.requestLSB(p) !== undefined
            )
        );
        if (
            exact && // Special case:
            // Non XG banks sometimes specify melodic "MT" presets at bank 127,
            // Which matches XG banks.
            // Testcase: 4gmgsmt-sf2_04-compat.sf2
            // Only match if the preset declares itself as drums
            (!xgDrums || this.isXGDrum(exact.preset))
        ) {
            return exact;
        }

        // No exact match...
        if (isGMGSDrum) {
            // GM/GS drums: same program and LSB (the kit map), then the program alone
            const kitAtMap = byRequestLSB(
                "kitAtMap",
                patches.find(
                    (p) =>
                        p.isGMGSDrum &&
                        p.program === program &&
                        admits.requestLSB(p) !== undefined
                )
            );
            if (kitAtMap) return kitAtMap;
            const kit = patches.find(
                (p) => p.isGMGSDrum && p.program === program
            );
            if (kit) return selected(kit, "kitAtProgram");

            // No match, pick any matching drum (rule 3.1.3).
            // Below program 49 GS and XG kits still mean the same.
            // A kit at bank MSB 120 (GM2) numbers its kits like GS, so it counts at any program
            const p = patches.find(
                (p) =>
                    p.isDrum &&
                    p.program === program &&
                    (program < 49 || p.bankMSB === 120)
            );
            if (p) return selected(p, "drumAtProgram");

            // No match, pick the first drum preset, preferring GM/GS
            return selected(this.getAnyDrums(patches, false), "anyDrums");
        }
        if (xgDrumFallback) {
            // XG drums: Look for an XG drum kit with the same program
            let p = patches.find(
                (p) => p.program === program && p.isDrum && !p.isGMGSDrum
            );
            if (p) return selected(p, "xgKitAtProgram");

            // No match, pick any matching drum
            p = patches.find((p) => p.isDrum && p.program === program);

            // Program 49 and above start to diverge between GS and XG.
            // For example,
            // XG MU2000 and similar have regular drums on program 56, while GS has the SFX kit.
            // So avoid selecting it and pick any XG drums.
            // GM2 numbers its kits like GS, so there any program is fine (SFe 4.0, section 11.2.3 rule 3.2.2)
            if (p && (p.program < 49 || system === "gm2"))
                return selected(p, "xgDrumAtProgram");

            // Pick any drums, preferring XG
            return selected(this.getAnyDrums(patches, true), "xgAnyDrums");
        }
        // Melodic preset
        const matchingPrograms = patches.filter(
            (p) => p.program === program && !p.isDrum
        );
        if (matchingPrograms.length === 0) {
            // The first preset
            return selected(patches[0], "firstPreset");
        }
        // A test at bank LSB 0, on the candidates the eligibility gives that bank LSB
        const atZero = (test: PatchSelectionTest, msb: number) => {
            const p = matchingPrograms.find(
                (p) => p.bankMSB === msb && admits.zeroLSB(p)
            );
            return p ? selected(p, test, "bankLSB") : undefined;
        };
        if (isXG) {
            // SF2 stores one bank number, read as the MSB, so an XG variation may sit there.
            // A program with variations on MSB 0 stores them by the LSB, so its other MSBs are real banks.
            // MSB 48, 64 and 126 are voice banks of their own (extra voices, SFX and SFX kits in MU2000EX).
            // In a stack, such a program also hides the SF2 variations of other banks.
            // We keep this because the presets don't say which bank they come from.
            // For the same reason, trimming away its unused variations on MSB 0 turns the check back on.
            // This only matters if a file also selects that SF2 preset by its MSB, so it stays.
            const sf2Variation =
                bankMSB === 0 &&
                bankLSB !== 48 &&
                bankLSB !== 64 &&
                bankLSB !== 126 &&
                !matchingPrograms.some(
                    (p) => p.bankMSB === 0 && !admits.zeroLSB(p)
                );
            // A sound effect request stays in its bank if the program has LSB 0 there.
            // Otherwise, XG devices play MSB 0 LSB 0 for a variation they do not have.
            // The same LSB on another MSB is often an unrelated voice.
            // GM2 has its base voices on its default MSB, so that one goes first.
            // Testcase: th06_08.mid (the Kr.Palto47 MU2000EX one)
            const p =
                (sf2Variation ? atZero("variationBank", bankLSB) : undefined) ??
                (bankMSB === 64 || bankMSB === 126
                    ? atZero("effectBank", bankMSB)
                    : undefined) ??
                atZero("defaultBank", BankSelectHacks.getDefaultBank(system)) ??
                atZero("baseBank", 0);
            if (p) return p;
        } else {
            // In GS (and GM, which follows it) the LSB selects the map and a missing variation stays in its map.
            // So we prefer capital rather than lsb with same msb + program
            const p = byRequestLSB(
                "capital",
                matchingPrograms.find(
                    (p) => p.bankMSB === 0 && admits.requestLSB(p) !== undefined
                )
            );
            if (p) return p;
        }
        if (isXG) {
            // XG uses LSB so search for that.
            const p = byRequestLSB(
                "lsbTier",
                matchingPrograms.find((p) => admits.requestLSB(p) !== undefined)
            );
            if (p) return p;
        } else {
            // GS uses MSB so search for that.
            const p = matchingPrograms.find((p) => p.bankMSB === bankMSB);
            if (p) return selected(p, "msbTier", "bankMSB");
        }
        // Special XG case: 64 on LSB can't default to 64 MSB.
        // Testcase: Cybergate.mid
        // Selects 64 LSB on warm pad, on DLSbyXG.dls it gets replaced with Bird 2 SFX
        if (bankLSB !== 64 || !isXG) {
            const bank = Math.max(bankMSB, bankLSB);
            // Any matching bank: one find, whichever of the two terms admits the candidate
            const p = matchingPrograms.find(
                (p) =>
                    admits.anyBankLSB(p, bank) !== undefined ||
                    p.bankMSB === bank
            );
            if (p) {
                const ground = admits.anyBankLSB(p, bank);
                return ground === undefined
                    ? selected(p, "anyBank", "bankMSB")
                    : selected(p, "anyBank", "bankLSB", ground);
            }
        }
        // The first matching program
        return selected(matchingPrograms[0], "firstOfProgram");
    }

    private static getAnyDrums<T extends MIDIPatchFull>(
        presets: T[],
        preferXG: boolean
    ): T {
        const p: T | undefined = preferXG // Get any XG drums
            ? presets.find((p) => this.isXGDrum(p)) // Get any GM/GS drums
            : presets.find((p) => p.isGMGSDrum);
        if (p) {
            // Return the found preset
            return p;
        }
        // Return any drum preset
        return (
            presets.find((p) => p.isDrum) ?? // ...no?
            // Then just return any preset
            presets[0]
        );
    }
}
