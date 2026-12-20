// Added by Bandroom to spessasynth_core 4.4.16 (Apache-2.0, the license of the rest of the library).
//
// The receiver keeps one record for every Note-On it accepts on a part.
// Pairing, holds, Portamento Control, legato, mono take-over and recovery, exclusive classes, assign groups, GM2
// rhythm groups, mode messages, stops and the cut are decided on these records. Voices only realize the sound of a record.
// A record keeps the role its part had at the acceptance (rhythm or melody) and its material, so a later change of the
// part decides only what the part does from then on, never how an earlier note ends, holds or sounds again.
// The link between them is kept in one place, the voice (`Voice.note`). Voices are pooled objects that are set up
// again for later notes, so a record never keeps references to them: its voices are the active pool voices naming it.
// Operations are stamped with the group of the message that caused them, never with processor time.
// Every receiver decision is reported once, where it is made, as a typed NoteTransition.
import type { Voice } from "../voice/voice";
import type { SynthesizerPatch } from "../../types";
import type { MIDISystem } from "../../../soundbank/types";
import type {
    MIDIPatch,
    PatchAdmissionGround,
    PatchSelectionTerm,
    PatchSelectionTest
} from "../../../soundbank/basic_soundbank/midi_patch";
import {
    type PresetSelection,
    soundBankOf
} from "../sound_bank_manager";
import { UserDrumMapping, UserDrumSet } from "../user_drum_set";

/**
 * Why the receiver stopped holding a note. Its voices may still play their release.
 *
 * @group Synthesizer.Receiver Records
 */
export type NoteEndReason =
    // Its paired Note-Off, with no pedal holding it
    | "noteOff"
    // A Note-Off on a GM2 rhythm part that ignores it (GM2 2.8.1): the key ends, no voice is released
    | "rhythmNoteOff"
    // The damper (CC 64) went up
    | "damperOff"
    // The sostenuto (CC 66) went up
    | "sostenutoOff"
    // All Notes Off or a mode message (CC 123 to 127), with no pedal holding it
    | "allNotesOff"
    // All Sound Off (CC 120)
    | "allSoundOff"
    // A Note-On of the same key on a single-assign part
    | "retrigger"
    // A Note-Off that kills its key (drum Rx Note Off, black MIDI mode)
    | "kill"
    // GM1 or GM2 System On, which mutes every note at once
    | "systemOn"
    // A stop from the host, a reset, or a part parameter that stops every note
    | "stop";

/**
 * Why a held note was silenced as a whole while the receiver still holds it.
 * An SF2 exclusive class ends layers, not the note (`terminatedClasses`).
 *
 * @group Synthesizer.Receiver Records
 */
export type NoteCutReason =
    // A mono part took the voice over for another key
    | "monoTakeOver"
    // A later note of the same drum assign group (the part's drum setup) on the part
    | "assignGroup"
    // A later note of the same mutually exclusive group of the GM2 rhythm sets on a GM2 rhythm part (GM2 2.8.1).
    // Its voices start their release at that attack
    | "rhythmGroup";

/**
 * The glide decided with the sound of a note.
 *
 * @group Synthesizer.Receiver Records
 */
export interface NoteGlide {
    /** Commanded pitch in semitones, with its octave tuning in cents. */
    readonly from: number;
    readonly octaveCents: number;
    /** CC5 at the operation. Each layer determines its own duration. */
    readonly time: number;
    /**
     * Zones with a fixed key (generator 46) glide too, as in an attack or a mono recovery.
     * A take-over moves only the zones that follow the key.
     */
    readonly fixedKeys: boolean;
}

/**
 * No glide.
 * @internal
 */
export const NO_GLIDE: NoteGlide = {
    from: 0,
    octaveCents: 0,
    time: 0,
    fixedKeys: true
};

/**
 * One accepted Note-On on one part.
 *
 * @group Synthesizer.Receiver Records
 */
export interface AcceptedNote {
    /**
     * Unique within the processor, in acceptance order.
     */
    readonly id: number;
    /**
     * The receiving part (MIDI channel index of the processor).
     */
    readonly part: number;
    /**
     * The origin supplied with the message, undefined when the sender supplied none.
     * It owns the voices that realize the note.
     */
    readonly origin: unknown;
    /**
     * The received key. Note-Off pairing uses it.
     */
    readonly key: number;
    /**
     * The received velocity, before the velocity sense of the part.
     */
    readonly velocity: number;
    /**
     * The preset of the part when the Note-On was accepted.
     */
    readonly acceptedPreset: SynthesizerPatch;
    /**
     * The group of the acceptance.
     */
    readonly acceptedGroup: number;
    /**
     * The part was a rhythm part when the Note-On was accepted: the note is a rhythm note (a note of a Rhythm Channel,
     * GM2 2.8.1 and 3.3.1), otherwise a melodic note. It keeps this role when the part becomes melodic or rhythmic later
     * (GM2 3.2 and 3.3.1: sounding notes continue as before until their Note-Off). What its Note-Off does, whether
     * re-damper catches it, its groups, its drum setup and key when its voices start again, and its part in mono and
     * take-over decisions follow this role.
     */
    readonly rhythm: boolean;
    /**
     * The material whose zones realize the sound of this note: a preset, or the mapping of a GS user drum set
     * ({@link UserDrumMapping}) that was current at the operation.
     * It differs from the part's material after a take-over or a mono recovery under another preset.
     */
    soundPreset: SynthesizerPatch;
    /** Valid address that supplied the voices of this material, absent until realized. */
    realizedZoneKey: number | undefined;
    /**
     * The received velocity whose zones realize the sound of this note.
     * A mono recovery sounds with the last mono velocity of the part, a take-over keeps the velocity of the taken voice,
     * and the cut sounds the received velocity of the note whose zones sound (materialOf).
     */
    soundVelocity: number;
    /**
     * Between the Note-On and its paired Note-Off, or a message that acts as one.
     */
    keyDown: boolean;
    /**
     * The key went up while the damper (CC 64) was down, or the damper caught its release again (re-damper),
     * so the damper holds it.
     */
    damperHeld: boolean;
    /**
     * The sostenuto (CC 66) captured it when the pedal went down.
     */
    latched: boolean;
    /**
     * Silenced by the receiver while still held, undefined otherwise.
     */
    cut: NoteCutReason | undefined;
    /**
     * Why the receiver stopped holding it, undefined while held.
     */
    ended: NoteEndReason | undefined;
    /**
     * The note that took its sound over (Portamento Control or legato).
     * The taken-over note keeps its key for pairing, so its own Note-Off changes nothing.
     */
    transferredTo: AcceptedNote | undefined;
    /**
     * The note whose voices it took over, undefined once it starts voices of its own. When a later note takes this
     * note's sound over in another group, it is dropped, so records keep no older chain: only a take-over decided in
     * the group asked about leads to its material (materialOf).
     */
    takeOver: AcceptedNote | undefined;
    /**
     * The group of the operation that decided the sound the note has now: its attack, mono recovery, take-over,
     * or its start again at the cut.
     */
    soundGroup: number;
    /**
     * The glide decided with that sound.
     */
    glide: NoteGlide;
    /**
     * The preset whose SF2 exclusive classes the note's zones hold (SoundFont 2.04, generator 57: classes are
     * scoped to a preset): its material, or for a key of a GS user drum set the key's source preset.
     * Undefined until its zones are known.
     */
    exclusiveScope: SynthesizerPatch | undefined;
    /**
     * Nonzero SF2 exclusive classes of the zones that realize it.
     */
    exclusiveClasses: number[];
    /**
     * SF2 exclusive classes whose layers a later attack of the same preset ended while the receiver held the note.
     * Its other layers keep sounding, and a restart does not start these again.
     */
    terminatedClasses: number[];
    /**
     * The drum assign group of its key in the part's drum setup at the attack, 0 for none (and for a melodic note).
     * A later attack of the same group on the part cuts the note (SC-8850, Assign Group), whatever the kit.
     */
    assignGroup: number;
    /**
     * For a rhythm note in the GM2 system, the mutually exclusive group of its key in the rhythm set of its material at
     * the attack (GM2 2.8.1, Appendix B [EXC]), 0 for none. A later attack of the same group on the part cuts the note,
     * whatever the set, and its voices start their release at that attack ("promptly muted").
     */
    rhythmGroup: number;
}

/**
 * The receiver still holds the note: it has not ended and no later note took its sound over.
 * This is the state of the key and the pedals, not whether an oscillator still sounds.
 * @param note the note.
 */
export function isHeldNote(note: AcceptedNote) {
    return note.ended === undefined && note.transferredTo === undefined;
}

/**
 * The note whose onset the sound of a note carries in a group: the note itself, or, when its sound is a take-over
 * decided in that group, the material of the note it took over. The take-overs between them moved its voices, and the
 * layers lost on the way are recorded on the note (terminatedClasses).
 * @param note the note.
 * @param group the group, undefined for none.
 */
export function materialOf(
    note: AcceptedNote,
    group: number | undefined
): AcceptedNote {
    let material = note;
    while (material.takeOver && material.soundGroup === group)
        material = material.takeOver;
    return material;
}

/**
 * The sound of the note is an onset of the group: its material was accepted in it and its voices started in it.
 * At the cut this is the operation of the onset group, which stays as it is. Material accepted earlier is underway
 * there, also when a mono recovery or a take-over decided its sound in the group.
 * @param note the note.
 * @param group the group, undefined for none.
 */
export function beganAt(note: AcceptedNote, group: number | undefined) {
    if (group === undefined) return false;
    const material = materialOf(note, group);
    return material.acceptedGroup === group && material.soundGroup === group;
}

/**
 * Every active voice that realizes the note, release tails included. Each pooled voice is counted once,
 * and a voice set up again for another note belongs to that note only.
 * @param note the note.
 * @param pool the voices of the processor.
 */
export function voicesOf(note: AcceptedNote, pool: readonly Voice[]): Voice[] {
    const found: Voice[] = [];
    for (const v of pool) if (v.isActive && v.note === note) found.push(v);
    return found;
}

/**
 * The voices that sound the note as held: active, realizing it, with no release scheduled.
 * A held note may have none (its sample ended, its voice was stolen), and a released note's tails are not among them.
 * This is the state of the oscillators, not a measure of what is heard: an active zone waiting for its delayed start
 * or one that plays only on release counts.
 * @param note the note.
 * @param pool the voices of the processor.
 */
export function soundingVoices(
    note: AcceptedNote,
    pool: readonly Voice[]
): Voice[] {
    return voicesOf(note, pool).filter(
        (v) => !Number.isFinite(v.releaseStartTime)
    );
}

/**
 * What identifies a preset in a record: the listed sound bank it belongs to and its numbers.
 *
 * @group Synthesizer.Receiver Records
 */
export interface PresetIdentity {
    /**
     * The ID of the listed sound bank, undefined for a GS user drum set or a preset of no listed bank.
     */
    readonly soundBank: string | undefined;
    readonly name: string;
    readonly bankMSB: number;
    readonly bankLSB: number;
    readonly program: number;
    readonly isGMGSDrum: boolean;
    readonly isDrum: boolean;
}

/**
 * The identity of a preset, a GS user drum set or one of its mappings (which is identified as its set).
 * @param preset The preset.
 */
export function presetIdentity(preset: SynthesizerPatch): PresetIdentity {
    return {
        soundBank: soundBankOf(preset),
        name: preset.name,
        bankMSB: preset.bankMSB,
        bankLSB: preset.bankLSB,
        program: preset.program,
        isGMGSDrum: preset.isGMGSDrum,
        isDrum: preset.isDrum
    };
}

/**
 * A selection of the sound bank manager, as recorded.
 *
 * @group Synthesizer.Receiver Records
 */
export interface SelectionRecord {
    /**
     * The stored numbers the selection was asked for.
     */
    readonly request: Readonly<MIDIPatch>;
    readonly system: MIDISystem;
    /**
     * The LSB binding of the request: the ID of the sound bank its stored bank LSB names, undefined for none.
     */
    readonly binding: string | undefined;
    /**
     * The selected preset, undefined for none.
     */
    readonly preset: PresetIdentity | undefined;
    /**
     * The first test that selected it.
     */
    readonly test: PatchSelectionTest | "userDrumSet" | undefined;
    /**
     * The comparison of that test that admitted it, and its ground.
     */
    readonly term: PatchSelectionTerm | undefined;
    readonly ground: PatchAdmissionGround | undefined;
}

/**
 * The record of a selection of the sound bank manager.
 * @param selection The selection.
 */
export function selectionRecord(selection: PresetSelection): SelectionRecord {
    return {
        request: selection.request,
        system: selection.system,
        binding: selection.binding,
        preset: selection.preset
            ? presetIdentity(selection.preset)
            : undefined,
        test: selection.test,
        term: selection.term,
        ground: selection.ground
    };
}

/**
 * The operation that stored the bank LSB of a part. Only a store writes the LSB binding.
 * - `powerOn`: the part's start.
 * - `controlChange`: a Bank Select LSB (CC 32) the part accepted, with the binding of a use if the message carried
 *   one. Raw stores (XG Part Setup, the reset's controllers) carry none.
 * - `reset`, `partMode` (a GS part mode or map change), `drumNormalization` (a GS drum request in GM2 or XG):
 *   bank LSB 0 without a binding.
 * - `snapshot`: an applied snapshot, without a binding.
 *
 * @group Synthesizer.Receiver Records
 */
export type BankLSBStore =
    | "powerOn"
    | "controlChange"
    | "reset"
    | "partMode"
    | "drumNormalization"
    | "snapshot";

/**
 * What made a part select its preset.
 * - `program`: a program number received by message (Program Change, GS Tone Number, XG Part Setup).
 * - `drums`: a drum switch of the part (setDrums).
 * - `partMode`: a part mode or drum map change.
 * - `reset`: a system or part reset.
 * - `refresh`: a change of the preset list.
 * - `snapshot`: an applied snapshot.
 *
 * @group Synthesizer.Receiver Records
 */
export type SelectionCause =
    | "program"
    | "drums"
    | "partMode"
    | "reset"
    | "refresh"
    | "snapshot";

/**
 * Why a received Note-On was not accepted.
 *
 * @group Synthesizer.Receiver Records
 */
export type NoteIgnoreReason =
    | "blackMIDI"
    | "muted"
    | "noPreset"
    | "range"
    | "rxNoteOn"
    | "keyShiftRange";

/**
 * Which message lifted a key.
 *
 * @group Synthesizer.Receiver Records
 */
export type KeyUpCause = "noteOff" | "allNotesOff";

/**
 * What a pedal record is about.
 *
 * @group Synthesizer.Receiver Records
 */
export type HoldCause = KeyUpCause | "damperOff" | "reDamper";

/**
 * The operation that started or moved voices.
 *
 * @group Synthesizer.Receiver Records
 */
export type RealizeOperation = "attack" | "transfer" | "recover" | "restart";

/**
 * One zone an operation realized: a voice it started or moved.
 *
 * @group Synthesizer.Receiver Records
 */
export interface ZoneRecord {
    /**
     * The name of the zone's sample.
     */
    readonly sample: string;
    /**
     * The key the zone sounds (its target key).
     */
    readonly targetKey: number;
    /** Actual movement of this layer, in cents, from the commanded pitch. */
    readonly glide: { from: number; cents: number; seconds: number } | null;
    /**
     * The SF2 exclusive class of the zone, 0 for none.
     */
    readonly exclusiveClass: number;
}

/**
 * Part state the receiver reports where it changes, also during silence.
 * - `rxChannel`: the channel the part receives on, -1 for none (reception).
 * - `drumMap`: the part mode (GS USE FOR RHYTHM PART, XG PART MODE).
 * - `polyMode`: poly (true) or mono (false).
 * - `drums`: the part became rhythmic (true, it gains its drum setup) or melodic (false, its drum setup ends).
 *
 * @group Synthesizer.Receiver Records
 */
export type PartStateField = "rxChannel" | "drumMap" | "polyMode" | "drums";

/**
 * The fields every {@link NoteTransition} has.
 *
 * @group Synthesizer.Receiver Records
 */
export interface NoteTransitionBase {
    /**
     * Processor time of the decision, in seconds.
     */
    time: number;
    /**
     * The group of the operation (see {@link SynthMethodOptions.group}).
     */
    group: number;
    /**
     * The part, -1 for a decision not made on one part.
     */
    part: number;
    /**
     * The note id, -1 when no note is involved.
     */
    note: number;
    /**
     * The key, -1 when none.
     */
    key: number;
    /**
     * The origin of the message being processed, or of the note.
     */
    origin: unknown;
}

/**
 * The record of one receiver decision, reported once where it is made.
 *
 * @group Synthesizer.Receiver Records
 */
export type NoteTransition = NoteTransitionBase &
    (
        | {
              // A channel message reached these parts, possibly none
              kind: "deliver";
              status: string;
              channel: number;
              data1: number;
              data2: number;
              parts: number[];
          }
        | {
              // A part state changed
              kind: "partState";
              field: PartStateField;
              value: number | boolean;
          }
        | {
              // A part selected a preset, or none
              kind: "select";
              cause: SelectionCause;
              lsbStore: BankLSBStore;
              selection: SelectionRecord;
              // The host's preset (onMissingPreset) when the selection found none
              fallback: PresetIdentity | undefined;
          }
        | {
              // A Note-On was not accepted
              kind: "ignore";
              velocity: number;
              reason: NoteIgnoreReason;
          }
        | {
              // A Note-On was accepted as a note, with the part's preset
              kind: "accept";
              velocity: number;
              preset: PresetIdentity;
          }
        | {
              // A Portamento Control (CC 84) set the register and armed the command for the next Note-On (key)
              kind: "portamentoControl";
          }
        | {
              // The next received Note-On used the armed command: source is the taken-over note or -1,
              // ignored is the reason when the part did not accept that Note-On
              kind: "portamentoConsumed";
              from: number;
              source: number;
              sourceOrigin: unknown;
              drum: boolean;
              ignored: NoteIgnoreReason | undefined;
          }
        | {
              // A note took over the sounding voices of a held note (its realization follows)
              kind: "transfer";
              cause: "portamentoControl" | "legato";
              source: number;
              sourceKey: number;
              sourceOrigin: unknown;
              sourceVelocity: number;
          }
        | {
              // The paired Note-Off (or a message acting as one) lifted the key of a note that is not held
              kind: "keyUp";
              cause: KeyUpCause | NoteEndReason;
              transferredTo: number;
          }
        | {
              // A Note-Off found no note of its key down on the part
              kind: "unpaired";
          }
        | {
              // A pedal holds the note after its key went up, or caught its release again (reDamper)
              kind: "hold";
              cause: HoldCause;
              damper: boolean;
              sostenuto: boolean;
          }
        | {
              // The sostenuto captured the note
              kind: "latch";
          }
        | {
              // The sostenuto went up while the key or the damper still holds the note
              kind: "unlatch";
              keyDown: boolean;
              damper: boolean;
          }
        | {
              // The receiver stopped holding the note
              kind: "end";
              reason: NoteEndReason;
              transferredTo: number;
          }
        | {
              // A held note was silenced as a whole, or the layers of SF2 exclusive classes (classes)
              kind: "cut";
              reason: NoteCutReason | "exclusiveClass";
              by: number;
              classes: number[];
          }
        | {
              // A mono part sounds a held note again after the sounding one ended (its realization follows)
              kind: "recover";
              after: number;
              velocity: number;
              acceptedPreset: PresetIdentity;
          }
        | {
              // The cut sounds a held note again, as decided before it (its realization follows).
              // material is the note whose zones sound
              kind: "restart";
              material: number;
              velocity: number;
              previousSoundVelocity: number;
              damper: boolean;
              sostenuto: boolean;
              keyDown: boolean;
              terminatedClasses: number[];
          }
        | {
              // Voices realize the sound of a note: the zones started or moved by the operation, at the key
              // and velocity they were selected with, from the preset that holds them. For a key of a GS user
              // drum set the preset is the key's source preset and sourceKey its key there, -1 otherwise
              kind: "realize";
              operation: RealizeOperation;
              zoneKey: number;
              soundVelocity: number;
              material: PresetIdentity;
              preset: PresetIdentity | undefined;
              sourceKey: number;
              shift: number;
              zones: ZoneRecord[];
          }
        | {
              // The processor took a voice of the note for another note (polyphony limit)
              kind: "steal";
          }
    );

/**
 * The kinds of {@link NoteTransition}.
 *
 * @group Synthesizer.Receiver Records
 */
export type NoteTransitionKind = NoteTransition["kind"];

/**
 * The fields of a {@link NoteTransition} of one kind, without the common ones.
 * @internal
 */
export type NoteTransitionDetail<K extends NoteTransitionKind> = Omit<
    Extract<NoteTransition, { kind: K }>,
    keyof NoteTransitionBase | "kind"
>;

/**
 * The preset that holds the zones of a key of a material: the source preset of a GS user drum set key,
 * or the material itself.
 * @param material The material.
 * @param key The key whose zones sound.
 * @returns The preset and the key in it, undefined when a user drum set key has no source.
 */
export function zonePreset(
    material: SynthesizerPatch,
    key: number
): { preset: SynthesizerPatch; key: number } | undefined {
    if (material instanceof UserDrumMapping) {
        const source = material.sourceOf(key);
        return source ? { preset: source.preset, key: source.key } : undefined;
    }
    if (material instanceof UserDrumSet) return zonePreset(material.mapping, key);
    return { preset: material, key };
}
