// Added by Bandroom to spessasynth_core 4.4.16 (Apache-2.0, the license of the rest of the library).
//
// What the GM2 rhythm sets decide on a GM2 rhythm part (GM2 2.8.1 and Appendix B): the keys that respond to Note-Off
// and the mutually exclusive keys. A set is told by the program of the material that sounds the note (Appendix B
// numbers the sets from 1, PC#1 is program 0); SF2 carries no other identity of a set.
import type { SynthesizerPatch } from "../../types";

const ORCHESTRA_SET = 48;
const SFX_SET = 56;

/**
 * The [EXC] groups of the STANDARD SET instruments (GM2 2.8.1, Appendix B): Scratch Push and Pull [EXC7], the
 * hi-hats [EXC1], the whistles [EXC2], guiros [EXC3], cuicas [EXC4], triangles [EXC5] and surdos [EXC6].
 * The ROOM, POWER, ELECTRONIC, JAZZ and BRUSH sets play the Standard Set instruments at these keys ("@" in
 * Appendix B), and the ANALOG SET has its own hi-hats in the same group [EXC1] (Analog CHH 1, CHH 2, OHH).
 */
const STANDARD_GROUPS: ReadonlyMap<number, number> = new Map([
    [29, 7],
    [30, 7],
    [42, 1],
    [44, 1],
    [46, 1],
    [71, 2],
    [72, 2],
    [73, 3],
    [74, 3],
    [78, 4],
    [79, 4],
    [80, 5],
    [81, 5],
    [86, 6],
    [87, 6]
]);

/**
 * The ORCHESTRA SET: its own hi-hats at 27 to 29 [EXC1], and the Standard Set instruments from 60 on.
 * Its keys 29, 30 and 42 to 46 hold its own instruments (Open Hi-hat 2, Ride Cymbal 1, timpani), not the Standard
 * Set's scratches and hi-hats.
 */
const ORCHESTRA_GROUPS: ReadonlyMap<number, number> = new Map([
    [27, 1],
    [28, 1],
    [29, 1],
    ...[...STANDARD_GROUPS].filter(([key]) => key >= 60)
]);

/**
 * The SFX SET: Scratch Push and Pull at 41 and 42 [EXC7].
 */
const SFX_GROUPS: ReadonlyMap<number, number> = new Map([
    [41, 7],
    [42, 7]
]);

/**
 * The groups of the rhythm set at a program, undefined for a program that is no GM2 rhythm set.
 * @param program The program of the material.
 */
function groupsOf(program: number) {
    switch (program) {
        // STANDARD, ROOM, POWER, ELECTRONIC, ANALOG, JAZZ, BRUSH
        case 0:
        case 8:
        case 16:
        case 24:
        case 25:
        case 32:
        case 40: {
            return STANDARD_GROUPS;
        }
        case ORCHESTRA_SET: {
            return ORCHESTRA_GROUPS;
        }
        case SFX_SET: {
            return SFX_GROUPS;
        }
        default: {
            return undefined;
        }
    }
}

/**
 * The mutually exclusive group of a key in the rhythm set of a material (GM2 2.8.1, Appendix B [EXC]: instruments
 * that have the same EXC number do not sound simultaneously), 0 for none.
 * @param material The material that sounds the note.
 * @param key The received key.
 */
export function rhythmGroupOf(material: SynthesizerPatch, key: number) {
    return groupsOf(material.program)?.get(key) ?? 0;
}

/**
 * If a key of the rhythm set of a material responds to Note-Off (GM2 2.8.1): the ORCHESTRA SET at key 88 and the
 * SFX SET at keys 47 to 84. The other keys of a rhythm part ignore it.
 * @param material The material that sounds the note.
 * @param key The received key.
 */
export function rhythmKeyRespondsToNoteOff(
    material: SynthesizerPatch,
    key: number
) {
    if (material.program === ORCHESTRA_SET) return key === 88;
    if (material.program === SFX_SET) return key >= 47 && key <= 84;
    return false;
}
