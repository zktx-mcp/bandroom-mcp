// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): a Note-Off pairs with the oldest note of its key
// whose key is still down on the part (the same first-in, first-out pairing as before, now on note records). For a
// rhythm note in the GM2 system it ends that key but releases no voice, except for the keys of the note's rhythm set
// that respond to it (GM2 2.8.1, gm2_rhythm_sets.ts). The note's role at its acceptance decides this, not the part's
// role when the Note-Off arrives. Otherwise the pedals decide on the note (liftKey), and the release of the sounding
// note of a mono part recovers the highest held key itself, so its origin and velocity stay with it.
import type { MIDIChannel } from "./midi_channel";
import { GeneratorTypes } from "../../../soundbank/basic_soundbank/generator_types";
import { voicesOf } from "./accepted_note";
import { endKey, ignoredRhythmNoteOff, liftKey } from "./note_records";
import { rhythmKeyRespondsToNoteOff } from "./gm2_rhythm_sets";

/**
 * Releases a note by its MIDI note number.
 * If the synthesizer is in high performance mode and the channel is not a drum channel,
 * or the drum channel has an rxNoteOff enabled,
 * it kills the note instead of releasing it.
 * @param midiNote The MIDI note number to release (0-127).
 */
export function noteOff(this: MIDIChannel, midiNote: number) {
    if (midiNote > 127 || midiNote < 0) return;
    const core = this.synthCore;

    if (
        // If high performance mode, kill notes instead of stopping them
        (core.systemParameters.blackMIDIMode &&
            // If the channel is percussion channel, do not kill the notes
            !this._drumChannel) ||
        // If "receive note off" is enabled, kill the note (force quick release)
        (this._drumChannel && this.drumParams[midiNote].rxNoteOff)
    ) {
        // Instantly kill every note of the key
        endKey.call(this, midiNote, "kill");
        core.callEvent("noteOff", {
            midiNote,
            channel: this.channel
        });
        return;
    }

    // Overlapping notes of a key pair in order
    // Testcase: overlapping_notes_test (multiple note off)
    const note = this.notes.find((n) => n.key === midiNote && n.keyDown);
    if (!note) {
        core.reportTransition(
            "unpaired",
            this.channel,
            undefined,
            midiNote,
            core.currentOrigin,
            {}
        );
    } else {
        // Start on release never starts its sample when the voice ignores note off,
        // So end the silent voice instead of leaking it
        for (const v of voicesOf(note, core.voices)) {
            if (
                v.modulatedGenerators[GeneratorTypes.ignoreNoteOff] &&
                v.loopingMode === 2
            )
                v.isActive = false;
        }
        // A note accepted on a rhythm part stays a rhythm note after the part became melodic, and a melodic note stays
        // melodic after the part became rhythmic: it continues until its own Note-Off (GM2 3.2, 3.3.1)
        if (
            note.rhythm &&
            this.channelSystem === "gm2" &&
            !rhythmKeyRespondsToNoteOff(note.soundPreset, note.key)
        )
            ignoredRhythmNoteOff.call(this, note);
        else liftKey.call(this, note);
    }
    core.callEvent("noteOff", {
        midiNote,
        channel: this.channel
    });
}
