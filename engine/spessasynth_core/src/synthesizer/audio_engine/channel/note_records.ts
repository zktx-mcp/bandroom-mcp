// Added by Bandroom to spessasynth_core 4.4.16 (Apache-2.0, the license of the rest of the library).
//
// Every receiver decision about a note is made here, on the note records of a part (accepted_note.ts).
// The voice side follows the decision: release, short release (kill), move (take-over), catch again or start.
// A note's voices are found through the voice pool (voicesOf, soundingVoices), the record keeps none.
// Operations are stamped with the group of the message that caused them (SpessaSynthProcessor.currentGroup).
import type { MIDIChannel } from "./midi_channel";
import {
    type AcceptedNote,
    beganAt,
    isHeldNote,
    type KeyUpCause,
    materialOf,
    NO_GLIDE,
    type NoteCutReason,
    type NoteEndReason,
    type NoteGlide,
    type ZoneRecord,
    presetIdentity,
    soundingVoices,
    voicesOf,
    zonePreset
} from "./accepted_note";
import type { SynthesizerPatch } from "../../types";
import type { CachedVoice } from "../voice/voice_cache";
import type { Voice } from "../voice/voice";
import { MIN_EXCLUSIVE_LENGTH } from "../synth_constants";
import { GeneratorTypes } from "../../../soundbank/basic_soundbank/generator_types";
import { MIDIControllers } from "../../../midi/enums";
import {
    activateGlide,
    attackGlide,
    senseVelocity,
    shiftedKey,
    soundKey,
    startVoices
} from "./note_on";
import { soundMaterial } from "../user_drum_set";
import { rhythmGroupOf } from "./gm2_rhythm_sets";

/**
 * The endings that release a held note the way a key or a pedal does: the one release of a note (releaseNote),
 * which the re-damper can catch.
 */
type KeyOrPedalRelease = "noteOff" | "damperOff" | "sostenutoOff" | "allNotesOff";

function damperDown(this: MIDIChannel) {
    return this._midiControllers[MIDIControllers.sustainPedal] >= 8192;
}

/**
 * Forgets the notes that nothing refers to any more: no key down, not held, no active voice (a tail keeps its note,
 * so the voice can still be traced to its owner).
 */
function pruneNotes(this: MIDIChannel) {
    const realized = new Set<AcceptedNote>();
    for (const v of this.synthCore.voices)
        if (v.isActive && v.note) realized.add(v.note);
    const notes = this.notes;
    let kept = 0;
    for (const n of notes) {
        if (n.keyDown || isHeldNote(n) || realized.has(n)) notes[kept++] = n;
    }
    notes.length = kept;
}

/**
 * Releases the voices that sound a note as held, on their normal release, like a Note-Off does.
 * Voices that ignore note off play out on their own (XG drum "Rcv Note Off").
 */
function releaseVoices(this: MIDIChannel, note: AcceptedNote) {
    const now = this.synthCore.currentTime;
    for (const v of soundingVoices(note, this.synthCore.voices)) {
        if (v.modulatedGenerators[GeneratorTypes.ignoreNoteOff]) continue;
        v.releaseVoice(now);
    }
}

/**
 * Stops every voice of a note nearly instantly, its tails included. A voice keeps a release decided earlier
 * (Voice.releaseVoice).
 */
function killVoices(this: MIDIChannel, note: AcceptedNote) {
    const now = this.synthCore.currentTime;
    for (const v of voicesOf(note, this.synthCore.voices)) v.killRelease(now);
}

/**
 * The receiver stops holding a note, or stops pairing a note whose sound was taken over.
 */
function finish(this: MIDIChannel, note: AcceptedNote, reason: NoteEndReason) {
    const held = isHeldNote(note);
    note.keyDown = false;
    note.damperHeld = false;
    note.latched = false;
    const transferredTo = note.transferredTo?.id ?? -1;
    if (held) {
        note.ended = reason;
        this.synthCore.reportTransition(
            "end",
            this.channel,
            note,
            note.key,
            note.origin,
            { reason, transferredTo }
        );
    } else {
        this.synthCore.reportTransition(
            "keyUp",
            this.channel,
            note,
            note.key,
            note.origin,
            { cause: reason, transferredTo }
        );
    }
}

/**
 * Creates the note for an accepted Note-On.
 * @param key The received key.
 * @param velocity The received velocity.
 * @param preset The preset of the part.
 * @param material The material of the part (soundMaterial).
 */
export function acceptNote(
    this: MIDIChannel,
    key: number,
    velocity: number,
    preset: SynthesizerPatch,
    material: SynthesizerPatch
): AcceptedNote {
    const core = this.synthCore;
    pruneNotes.call(this);
    const note: AcceptedNote = {
        id: core.nextNoteId(),
        part: this.channel,
        origin: core.currentOrigin,
        key,
        velocity,
        acceptedPreset: preset,
        acceptedGroup: core.currentGroup,
        rhythm: this._drumChannel,
        soundPreset: material,
        soundVelocity: velocity,
        realizedZoneKey: undefined,
        keyDown: true,
        damperHeld: false,
        latched: false,
        cut: undefined,
        ended: undefined,
        transferredTo: undefined,
        takeOver: undefined,
        soundGroup: core.currentGroup,
        glide: NO_GLIDE,
        exclusiveScope: undefined,
        exclusiveClasses: [],
        terminatedClasses: [],
        assignGroup: 0,
        rhythmGroup: 0
    };
    this.notes.push(note);
    if (core.onNoteTransition)
        core.reportTransition("accept", this.channel, note, key, note.origin, {
            velocity,
            preset: presetIdentity(preset)
        });
    return note;
}

/**
 * Ends every note of a key and stops its voices nearly instantly
 * (a single-assign retrigger, a drum Rx Note Off, the black MIDI mode).
 * @param key The key.
 * @param reason Why.
 * @param except A note to leave alone (the retriggering one).
 */
export function endKey(
    this: MIDIChannel,
    key: number,
    reason: NoteEndReason,
    except?: AcceptedNote
) {
    for (const n of this.notes) {
        if (n === except || n.key !== key) continue;
        killVoices.call(this, n);
        if (n.keyDown || isHeldNote(n)) finish.call(this, n, reason);
    }
}

/**
 * Silences a note while the receiver keeps holding it.
 */
function cutNote(
    this: MIDIChannel,
    note: AcceptedNote,
    reason: NoteCutReason,
    by: AcceptedNote
) {
    if (!isHeldNote(note) || note.cut !== undefined) return;
    note.cut = reason;
    this.synthCore.reportTransition(
        "cut",
        this.channel,
        note,
        note.key,
        note.origin,
        { reason, by: by.id, classes: [] }
    );
}

/**
 * Silences every melodic note of a key nearly instantly while the receiver keeps holding it (the mono take-over).
 * A rhythm note of the key, accepted before the part became melodic, is not part of the mono melody and keeps sounding.
 * @param key The key.
 * @param reason Why.
 * @param by The note that caused it, left alone.
 */
export function cutKey(
    this: MIDIChannel,
    key: number,
    reason: NoteCutReason,
    by: AcceptedNote
) {
    for (const n of this.notes) {
        if (n === by || n.key !== key || n.rhythm) continue;
        killVoices.call(this, n);
        cutNote.call(this, n, reason, by);
    }
}

/**
 * The nonzero SF2 exclusive classes of zones.
 * @param voices The cached voices of the zones. A zone played as silence still counts.
 */
function classesOf(voices: CachedVoice[]) {
    const classes: number[] = [];
    for (const cached of voices) {
        const exclusiveClass = cached.exclusiveClass;
        if (exclusiveClass !== 0 && !classes.includes(exclusiveClass))
            classes.push(exclusiveClass);
    }
    return classes;
}

/**
 * The preset that scopes the SF2 exclusive classes of the zones a material sounds for a key: the key's source
 * preset in a GS user drum set, the material otherwise.
 * @param material The material.
 * @param zoneKey The key the zones are selected with.
 */
export function exclusiveScopeOf(material: SynthesizerPatch, zoneKey: number) {
    return zonePreset(material, zoneKey)?.preset ?? material;
}

/**
 * The exclusive decisions of a new attack or mono recovery on the part.
 * - SF2 exclusive classes (SoundFont 2.04, generator 57): the voices of the same preset holding one of the attack's
 *   classes end, not the whole note. A held note records the classes it lost, so its other layers stay a source for
 *   a take-over, and a restart starts only those.
 * - The part's groups, each compared on its own, and a later note of a group cuts the other notes of that group on
 *   the part as a whole, whatever kit sounds them:
 *   - the drum assign group (the part's drum setup at the attack, SC-8850; no text settles the interaction across
 *     kits, so the part compares the group numbers as it did);
 *   - for a rhythm note in the GM2 system, the mutually exclusive group of the key in the rhythm set of the note's
 *     material (GM2 2.8.1, Appendix B [EXC]: instruments with the same EXC number do not sound simultaneously, in any
 *     set), apart from the SF2 classes of the bank and from any drum setup.
 *
 * Each decision ends a voice with the exclusive class release. For a GM2 rhythm group it starts at this attack (GM2
 * 2.8.1: the earlier note "is promptly muted"), otherwise after the engine's minimum exclusive length from the voice's
 * start, as before. The voice keeps the earliest release decided for it (Voice.releaseVoice), so an SF2 class or an
 * assign group, of this attack or a later one, never delays a GM2 group exclusion or any other release already
 * decided, also for a note already paired off. The release itself is the same exclusive class release in both cases.
 * A delayed voice that has not started yet never sounds.
 * @param note The attacking note.
 * @param voices Its cached voices. A zone played as silence still counts.
 * @param scope The preset of its zones (exclusiveScopeOf).
 */
export function applyExclusiveClasses(
    this: MIDIChannel,
    note: AcceptedNote,
    voices: CachedVoice[],
    scope: SynthesizerPatch
) {
    const core = this.synthCore;
    const now = core.currentTime;
    const classes = classesOf(voices);
    note.exclusiveScope = scope;
    note.exclusiveClasses = classes;
    note.assignGroup = note.rhythm ? this.drumParams[note.key].assignGroup : 0;
    note.rhythmGroup =
        note.rhythm && this.channelSystem === "gm2"
            ? rhythmGroupOf(note.soundPreset, note.key)
            : 0;

    const end = (v: Voice, minLength: number) => {
        if (v.startTime > now) v.isActive = false;
        else v.exclusiveRelease(now, minLength);
    };

    if (classes.length > 0) {
        for (const v of core.voices) {
            if (
                !v.isActive ||
                v.note === note ||
                v.note?.part !== this.channel ||
                v.exclusiveScope !== scope ||
                !classes.includes(v.exclusiveClass)
            )
                continue;
            end(v, MIN_EXCLUSIVE_LENGTH);
        }
        for (const other of this.notes) {
            if (
                other === note ||
                !isHeldNote(other) ||
                other.exclusiveScope !== scope
            )
                continue;
            const ended = other.exclusiveClasses.filter(
                (c) =>
                    classes.includes(c) && !other.terminatedClasses.includes(c)
            );
            if (ended.length === 0) continue;
            other.terminatedClasses.push(...ended);
            core.reportTransition(
                "cut",
                this.channel,
                other,
                other.key,
                other.origin,
                { reason: "exclusiveClass", by: note.id, classes: ended }
            );
        }
    }

    const { assignGroup, rhythmGroup } = note;
    if (assignGroup !== 0 || rhythmGroup !== 0) {
        for (const other of this.notes) {
            if (other === note) continue;
            const inAssignGroup =
                assignGroup !== 0 && other.assignGroup === assignGroup;
            const inRhythmGroup =
                rhythmGroup !== 0 && other.rhythmGroup === rhythmGroup;
            if (!inAssignGroup && !inRhythmGroup) continue;
            // Its tails too: a note already paired off still sounds
            for (const v of voicesOf(other, core.voices))
                end(v, inRhythmGroup ? 0 : MIN_EXCLUSIVE_LENGTH);
            cutNote.call(
                this,
                other,
                inAssignGroup ? "assignGroup" : "rhythmGroup",
                note
            );
        }
    }
}

/**
 * A held, uncut melodic note of a key that has voices sounding it as held, newest first. A take-over is melodic, so a
 * rhythm note accepted before the part became melodic is never its source.
 */
function soundingNoteOf(
    this: MIDIChannel,
    key: number,
    target: AcceptedNote
): AcceptedNote | undefined {
    const pool = this.synthCore.voices;
    for (let i = this.notes.length - 1; i >= 0; i--) {
        const n = this.notes[i];
        if (
            n !== target &&
            !n.rhythm &&
            n.key === key &&
            isHeldNote(n) &&
            n.cut === undefined &&
            soundingVoices(n, pool).length > 0
        )
            return n;
    }
    return undefined;
}

/**
 * The note whose sound a Portamento Control takes over (MIDI 1.0 4.2.1: "a currently sounding voice whose note
 * number is coincident with the source note number"): a held, uncut note of the source key that has voices sounding
 * it as held. A held key whose oscillator has ended or was stolen supplies only the pitch reference.
 * The footswitch can still continue another sounding note (legatoSource).
 * @param key The source key of the Portamento Control.
 * @param target The new note.
 */
export function soundingSource(
    this: MIDIChannel,
    key: number,
    target: AcceptedNote
): AcceptedNote | undefined {
    return soundingNoteOf.call(this, key, target);
}

/**
 * The note a legato Note-On takes over (MIDI 1.0, Legato Footswitch: "if a new Note-On is received before the Note-Off
 * for the currently sounding note, pitch is changed without re-attacking"): the currently sounding note of the part,
 * while its key is still down and it sounds.
 * - Once the part has attacked in mono mode, that is its mono note.
 * - Before that (Legato On switched on over notes attacked in poly mode, which no mono note names), it is the one
 *   held, uncut melodic note whose key is down and that sounds. With several such notes the text names no one of
 *   them, so none is taken over and the new note attacks, as before.
 * @param target The new note.
 */
export function legatoSource(
    this: MIDIChannel,
    target: AcceptedNote
): AcceptedNote | undefined {
    const current = this.monoNote;
    if (current) {
        if (!current.keyDown) return undefined;
        return soundingNoteOf.call(this, current.key, target) === current
            ? current
            : undefined;
    }
    let only: AcceptedNote | undefined;
    for (const n of this.notes) {
        if (n === target || !n.keyDown) continue;
        if (soundingNoteOf.call(this, n.key, target) !== n) continue;
        if (only) return undefined;
        only = n;
    }
    return only;
}

/**
 * A new note takes over the sound of a held note (Portamento Control, MIDI 1.0 4.2.1, or legato).
 * The voices sounding the source change pitch to the new key without a new attack: at once to the glide origin and
 * then along the glide (MIDI 1.0 4.2.1: "an immediate pitch jump to the key specified by the portamento Control
 * message, and then a glide"). Its release tails stay with the source. The taken-over note keeps its key down for
 * pairing, so its own Note-Off changes nothing. The target records the take-over and its glide as its sound, so the
 * cut can start that sound again without deciding it again.
 * @param source The note from soundingSource or legatoSource.
 * @param target The new note.
 * @param glide The glide of the Note-On (attackGlide, in the source material's keys). Zones with a fixed key do not
 * follow the key and do not glide.
 * @param cause What decided the take-over.
 */
export function transferNote(
    this: MIDIChannel,
    source: AcceptedNote,
    target: AcceptedNote,
    glide: NoteGlide,
    cause: "portamentoControl" | "legato"
) {
    const core = this.synthCore;
    const group = core.currentGroup;
    source.transferredTo = target;
    // Only a take-over decided in this same group still leads to material (materialOf), so an older one is not kept
    if (source.soundGroup !== group) source.takeOver = undefined;
    target.takeOver = source;
    target.soundGroup = group;
    target.soundPreset = source.soundPreset;
    target.realizedZoneKey = source.realizedZoneKey;
    target.soundVelocity = source.soundVelocity;
    target.exclusiveScope = source.exclusiveScope;
    target.exclusiveClasses = source.exclusiveClasses;
    target.terminatedClasses = [...source.terminatedClasses];
    target.assignGroup = source.assignGroup;
    target.rhythmGroup = source.rhythmGroup;
    target.glide = { ...glide, fixedKeys: false };

    core.reportTransition(
        "transfer",
        this.channel,
        target,
        target.key,
        target.origin,
        {
            cause,
            source: source.id,
            sourceKey: source.key,
            sourceOrigin: source.origin,
            sourceVelocity: source.velocity
        }
    );

    // Each pooled voice once, so each moves once: to where the target's key sounds with the material the voices play
    // (shiftedKey, as its attack and its restart at the cut select it). The received keys' distance would carry the
    // MIDI Tuning Standard key of the source over to the target
    const moving = soundingVoices(source, core.voices);
    const material = target.soundPreset;
    const sounds = shiftedKey.call(this, target.key, material, target.rhythm);
    // For the record: how far the move goes, from where the source's key sounds now
    const shift =
        sounds - shiftedKey.call(this, source.key, material, source.rhythm);
    const start = core.currentTime;
    const zones: ZoneRecord[] = [];
    for (const v of moving) {
        // A zone with a fixed key does not follow the key
        const fixed = v.generators[GeneratorTypes.keyNum] > -1;
        if (!fixed) v.targetKey = sounds;
        v.midiNote = target.key;
        v.noteID = target.id;
        v.note = target;
        activateGlide.call(this, v, target.glide, start, fixed, zones);
    }
    if (core.onNoteTransition) {
        const zone = zonePreset(material, target.key);
        core.reportTransition(
            "realize",
            this.channel,
            target,
            target.key,
            target.origin,
            {
                operation: "transfer",
                zoneKey: -1,
                soundVelocity: target.soundVelocity,
                material: presetIdentity(material),
                preset: zone ? presetIdentity(zone.preset) : undefined,
                sourceKey: -1,
                shift,
                zones
            }
        );
    }
}

/**
 * Releases a held note now, the way its Note-Off does without pedals: the one release of a key or a pedal, whichever
 * of them let the note go last (its Note-Off, All Notes Off, the damper or the sostenuto going up, also by Reset All
 * Controllers).
 * Releasing the sounding note of a mono part sounds the highest key still down again (recoverMono). Mono is the part's
 * own mode, so it takes the part as it is now: a part that became rhythmic forgot its mono note (setDrumFlag) and
 * recovers nothing. With no key down, the released note stays the last mono note, so the next note of another key cuts
 * its release, like the Sound Canvas.
 * Testcase: Sound Canvas MIDI Collection_Nintendo_Mario_sm1_01.mid (ghost notes cut the long release)
 * @param note The note.
 * @param reason What released it.
 */
function releaseNote(
    this: MIDIChannel,
    note: AcceptedNote,
    reason: KeyOrPedalRelease
) {
    releaseVoices.call(this, note);
    finish.call(this, note, reason);
    if (
        note === this.monoNote &&
        !this._midiParameters.polyMode &&
        !this._drumChannel
    )
        recoverMono.call(this, note);
}

/**
 * The key of a note goes up: its paired Note-Off, or a mode message acting as one.
 * The damper defers the release in every mode (MIDI 1.0 A-4, A-5, GM2 3.3.7), the sostenuto keeps a captured note
 * until the later of the two (GM2 3.3.9).
 * @param note The note.
 * @param cause The message.
 * @returns If the note is to be released now: the receiver holds it and no pedal does.
 */
function keyUp(this: MIDIChannel, note: AcceptedNote, cause: KeyUpCause) {
    const core = this.synthCore;
    note.keyDown = false;
    if (!isHeldNote(note)) {
        // Taken over by a later note or already ended: no change
        core.reportTransition("keyUp", this.channel, note, note.key, note.origin, {
            cause,
            transferredTo: note.transferredTo?.id ?? -1
        });
        return false;
    }
    if (damperDown.call(this)) note.damperHeld = true;
    if (note.damperHeld || note.latched) {
        core.reportTransition("hold", this.channel, note, note.key, note.origin, {
            cause,
            damper: note.damperHeld,
            sostenuto: note.latched
        });
        return false;
    }
    return true;
}

/**
 * The paired Note-Off of a note: its key goes up, and without a pedal holding it the note is released.
 * @param note The note.
 */
export function liftKey(this: MIDIChannel, note: AcceptedNote) {
    if (keyUp.call(this, note, "noteOff")) releaseNote.call(this, note, "noteOff");
}

/**
 * A Note-Off that a GM2 rhythm part ignores (GM2 2.8.1): it pairs with the note and ends its key, so later
 * Note-Offs pair with later notes, but it releases no voice. The voices play out.
 * @param note The paired note.
 */
export function ignoredRhythmNoteOff(this: MIDIChannel, note: AcceptedNote) {
    finish.call(this, note, "rhythmNoteOff");
}

/**
 * A mono part sounds the highest melodic key still down after the sounding note ended. A rhythm note whose key is
 * still down from before the part became melodic is no key of the mono melody.
 * The sound is the vendor's: the current material of the part and the last mono velocity.
 * The note keeps its own origin, velocity and accepted preset.
 * A note that still sounds as held is not attacked again: no mono attack cut it, since it was attacked before the
 * part became mono (Legato On or the mono mode switched on over held notes, where several sounding keys name no one
 * sounding note, legatoSource). It becomes the part's mono note as it sounds, with its own sound; a second attack would
 * sound its key twice.
 * @param ended The note that was sounding.
 */
export function recoverMono(this: MIDIChannel, ended: AcceptedNote) {
    let next: AcceptedNote | undefined;
    for (const n of this.notes) {
        if (
            n.keyDown &&
            !n.rhythm &&
            isHeldNote(n) &&
            (!next || n.key >= next.key)
        )
            next = n;
    }
    if (!next) return;
    const core = this.synthCore;
    const preset = this.preset;
    if (!preset || this._systemParameters.isMuted) return;
    const material = soundMaterial(preset);
    const bankKey = soundKey.call(this, next.key, material, next.rhythm);
    if (bankKey < 0) return;

    // The ended key is cut, unless the same key comes back
    if (next.key !== ended.key)
        cutKey.call(this, ended.key, "monoTakeOver", next);

    // Ordinary portamento, as for an attack. A waiting Portamento Control is left for the next received Note-On. The
    // recovered key is the last key either way
    const glide = attackGlide.call(this, next.key, -1, material);

    this.monoNote = next;
    if (next.cut === undefined && soundingVoices(next, core.voices).length > 0)
        return;
    next.cut = undefined;
    // A new attack of all its zones, as the vendor's recovery is
    next.terminatedClasses = [];
    next.soundPreset = material;
    next.realizedZoneKey = undefined;
    next.soundVelocity = this.monoVelocity;
    core.reportTransition("recover", this.channel, next, next.key, next.origin, {
        after: ended.id,
        velocity: next.velocity,
        acceptedPreset: presetIdentity(next.acceptedPreset)
    });
    const voices = core.getVoicesForPreset(
        material,
        bankKey,
        senseVelocity.call(this, next.soundVelocity)
    );
    applyExclusiveClasses.call(
        this,
        next,
        voices,
        exclusiveScopeOf(material, bankKey)
    );
    startVoices.call(this, next, voices, glide, "recover", bankKey);
}

/**
 * All Notes Off and the mode messages: every key goes up, the pedals still hold
 * (MIDI 1.0 A-4: a Hold pedal takes priority over Note Off and All Notes Off).
 * Every key is up before any note is released, so no release of this message finds a key still down to recover.
 */
export function allNotesOff(this: MIDIChannel) {
    const released: AcceptedNote[] = [];
    for (const n of this.notes) {
        if (n.keyDown && keyUp.call(this, n, "allNotesOff")) released.push(n);
    }
    for (const n of released) releaseNote.call(this, n, "allNotesOff");
    // Voices that ignore note off are released here too, as before
    const now = this.synthCore.currentTime;
    for (const n of this.notes) {
        for (const v of soundingVoices(n, this.synthCore.voices)) {
            if (v.modulatedGenerators[GeneratorTypes.ignoreNoteOff])
                v.releaseVoice(now);
        }
    }
    // The host was told about a stop when no damper could hold, keep that
    if (!damperDown.call(this))
        this.synthCore.callEvent("stopAll", {
            channel: this.channel,
            force: false
        });
}

/**
 * The damper went up: the deferred Note-Offs act now, unless the sostenuto still holds the note.
 * Releasing the sounding note of a mono part recovers the highest key still down (releaseNote).
 */
export function damperUp(this: MIDIChannel) {
    for (const n of [...this.notes]) {
        if (!n.damperHeld) continue;
        n.damperHeld = false;
        if (!isHeldNote(n)) continue;
        if (n.latched) {
            this.synthCore.reportTransition(
                "hold",
                this.channel,
                n,
                n.key,
                n.origin,
                { cause: "damperOff", damper: false, sostenuto: true }
            );
            continue;
        }
        releaseNote.call(this, n, "damperOff");
    }
}

/**
 * The endings of releaseNote, which the re-damper can catch.
 */
const KEY_OR_PEDAL_RELEASES: readonly KeyOrPedalRelease[] = [
    "noteOff",
    "damperOff",
    "sostenutoOff",
    "allNotesOff"
];
const RELEASED_BY_KEY_OR_PEDAL: ReadonlySet<NoteEndReason> =
    new Set<NoteEndReason>(KEY_OR_PEDAL_RELEASES);

/**
 * A piano timbre responds to re-damper (GM2 3.3.7, required): a melodic material at programs 0 to 7 (GM2 Appendix
 * A, Piano). SF2 carries no other identity of a timbre.
 * @param material The material that sounds the note.
 */
function isPianoTimbre(material: SynthesizerPatch) {
    return !material.isDrum && material.program <= 7;
}

/**
 * The damper went down on a part in the GM2 system: a note released by a key or a pedal whose voices are above their
 * sustain level is caught when the material that sounds it is a piano timbre (GM2 3.3.7, required), whatever the part
 * selected since, a rhythm set included: a later selection does not change an earlier release. Those voices go back
 * to their decay or sustain (Voice.catchRelease) and the damper holds the note again. A note accepted on a rhythm part
 * is never caught, whatever its material and whatever the part selected since (GM2 3.3.7 recommends that Rhythm
 * Channels do not respond): a part can be rhythmic without a drum set (reset or snapshot without one). Notes
 * currently sounding are unaffected, and a note released below its sustain level is not caught.
 */
export function damperDownTransition(this: MIDIChannel) {
    if (this.channelSystem !== "gm2") return;
    const core = this.synthCore;
    const now = core.currentTime;
    for (const n of this.notes) {
        if (
            n.ended === undefined ||
            !RELEASED_BY_KEY_OR_PEDAL.has(n.ended) ||
            n.transferredTo !== undefined ||
            n.cut !== undefined ||
            n.rhythm ||
            !isPianoTimbre(n.soundPreset)
        )
            continue;
        let caught = false;
        for (const v of voicesOf(n, core.voices)) {
            if (v.catchRelease(now)) caught = true;
        }
        if (!caught) continue;
        n.ended = undefined;
        n.damperHeld = true;
        core.reportTransition("hold", this.channel, n, n.key, n.origin, {
            cause: "reDamper",
            damper: true,
            sostenuto: n.latched
        });
    }
}

/**
 * The sostenuto changed (GM2 3.3.9), on any part: the required latch has no mono exception, and the vendor's parts
 * answer it on rhythm parts too, which GM2 only recommends against.
 * Going down captures the notes whose keys are down. Going up releases the captured notes
 * whose keys are up, unless the damper deferred their Note-Off (releaseNote).
 * @param wasDown The pedal was down before.
 * @param isDown The pedal is down now.
 */
export function sostenutoChange(
    this: MIDIChannel,
    wasDown: boolean,
    isDown: boolean
) {
    const core = this.synthCore;
    if (isDown && !wasDown) {
        for (const n of this.notes) {
            if (!n.keyDown || !isHeldNote(n) || n.latched) continue;
            n.latched = true;
            core.reportTransition(
                "latch",
                this.channel,
                n,
                n.key,
                n.origin,
                {}
            );
        }
        return;
    }
    if (isDown || !wasDown) return;
    for (const n of [...this.notes]) {
        if (!n.latched) continue;
        n.latched = false;
        if (!isHeldNote(n)) continue;
        if (n.keyDown || n.damperHeld) {
            core.reportTransition(
                "unlatch",
                this.channel,
                n,
                n.key,
                n.origin,
                { keyDown: n.keyDown, damper: n.damperHeld }
            );
            continue;
        }
        releaseNote.call(this, n, "sostenutoOff");
    }
}

/**
 * The receiver stops holding every note of the part (a stop, a reset, All Sound Off).
 * The caller stops the voices.
 * @param reason Why.
 */
export function endAllNotes(this: MIDIChannel, reason: NoteEndReason) {
    for (const n of this.notes) {
        if (n.keyDown || isHeldNote(n)) finish.call(this, n, reason);
    }
}

/**
 * GM1 and GM2 System On: "all currently sounding Notes immediately mute without producing a click" (GM2 4.9.1,
 * 4.9.2). Every note of the part ends and every voice of the part, tails and voices started just before included,
 * takes the shortest release the envelope allows from now: the minimum length of an ordinary note does not delay
 * a mute. A delayed voice that has not started yet never sounds.
 */
export function muteAllNotes(this: MIDIChannel) {
    endAllNotes.call(this, "systemOn");
    const now = this.synthCore.currentTime;
    for (const v of this.synthCore.voices) {
        if (!v.isActive || v.channel !== this.channel) continue;
        if (v.startTime > now) {
            v.isActive = false;
            continue;
        }
        v.killRelease(now, 0);
    }
    this.monoNote = undefined;
}

/**
 * Starts a held note again at the cut, with fresh voices that realize what the receiver decided for it before the
 * cut. Nothing is decided again: no take-over, exclusive class, assign group or glide decision runs, and the decisions
 * already reported are not reported again.
 * - The zones are those of its material at the key and received velocity of the note that carries them (materialOf).
 *   A note underway starts again at its received velocity, also when a mono recovery sounded it in the onset group.
 *   A note that took over material in the onset group sounds the zones of that material, moved to where its own key
 *   sounds with it (shiftedKey), as the take-over moved them.
 * - The layers of the SF2 exclusive classes it lost stay silent.
 * - A sound decided in the onset group (a take-over or a mono recovery) keeps the glide decided with it. A sound
 *   decided before starts without a glide, also when it had decayed or ended.
 * - Its role stays the one it was accepted in, also when the part changed role since: the key shift and the drum
 *   setup apply to it as to a note of that role (startVoices).
 * The classes of the new zones are recorded.
 * @param note The note.
 * @param onsetGroup The group whose onsets stay as they are, undefined for none.
 */
function restartNote(
    this: MIDIChannel,
    note: AcceptedNote,
    onsetGroup: number | undefined
) {
    const core = this.synthCore;
    const material = materialOf(note, onsetGroup);
    const preset = note.soundPreset;
    // A transfer can reach a pitch outside the retained preset's zone addresses.
    // It already has playable material. Keep that address and shift its voices below.
    const requested = soundKey.call(this, material.key, preset, note.rhythm);
    const bankKey = requested >= 0 ? requested : note.realizedZoneKey;
    if (bankKey === undefined) return;
    const glide = note.soundGroup === onsetGroup ? note.glide : NO_GLIDE;
    const previousSoundVelocity = note.soundVelocity;
    note.soundVelocity = material.velocity;
    core.reportTransition("restart", this.channel, note, note.key, note.origin, {
        material: material.id,
        velocity: material.velocity,
        previousSoundVelocity,
        damper: note.damperHeld,
        sostenuto: note.latched,
        keyDown: note.keyDown,
        terminatedClasses: [...note.terminatedClasses]
    });
    const zones = core.getVoicesForPreset(
        preset,
        bankKey,
        senseVelocity.call(this, material.velocity)
    );
    note.exclusiveClasses = classesOf(zones);
    const voices = zones.filter(
        (cached) => !note.terminatedClasses.includes(cached.exclusiveClass)
    );
    startVoices.call(
        this,
        note,
        voices,
        glide,
        "restart",
        bankKey,
        shiftedKey.call(this, note.key, preset, note.rhythm) - bankKey
    );
}

/**
 * The cut, after the processor stopped every voice but those of the notes that began in the onset group (beganAt).
 * Those notes are the operation of the group: they stay as they are, with their glide.
 * Every other note the part still holds, and that is not cut, starts again (restartNote).
 * A note whose sound another note took over is not held, so it does not start: its material sounds for that note.
 * A key a mono part suppressed stays down, silent, for a later recovery.
 * No Note-On is processed, so an armed Portamento Control stays armed.
 * @param onsetGroup The group whose onsets stay as they are, undefined for none.
 */
export function restartHeldNotes(
    this: MIDIChannel,
    onsetGroup: number | undefined
) {
    for (const n of this.notes) {
        if (!isHeldNote(n) || n.cut !== undefined || beganAt(n, onsetGroup))
            continue;
        restartNote.call(this, n, onsetGroup);
    }
}
