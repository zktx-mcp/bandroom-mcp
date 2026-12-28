// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): the part selects with the LSB binding stored with
// its bank LSB and whether the program is a chosen drum kit's (SoundBankManager.selectPreset), and its own
// replacement of a GS drum request in GM2 or XG stores bank LSB 0 without a binding. Every selection is
// recorded on the part and reported where it is decided ("select"), with its cause, including the selections the
// receiver makes by itself (reset, drum switch, part mode), with the preset it selected or none. A
// selected GS user drum set commits a new mapping, and the voices cached for the replaced one are dropped. In the GS
// system the drum setup is initialized when the selection replaces the kit, not when it selects the same kit again
// (SC-8850). The other systems initialize it at every selection, as before.
import type { MIDIChannel } from "./midi_channel";
import {
    GS_USER_DRUM_1,
    GS_USER_DRUM_2,
    MIDI_DRUM_CHANNEL
} from "../synth_constants";
import { UserDrumSet } from "../user_drum_set";
import { SpessaLog } from "../../../utils/loggin";
import { DrumParameterUtils } from "../../../midi/drum_parameters";
import { ConsoleColors } from "../../../utils/other";
import { BankSelectHacks } from "../../../utils/midi_hacks";
import {
    presetIdentity,
    type SelectionCause,
    selectionRecord
} from "./accepted_note";

/**
 * Changes the program (preset) of the channel.
 * @param program The program number (0-127) to change to.
 * @param cause What made the part select, for the record.
 */
export function programChange(
    this: MIDIChannel,
    program: number,
    cause: SelectionCause = "program"
) {
    if (this._systemParameters.presetLock) {
        return;
    }

    // XG and GM2 choose drums by the bank alone, a set drum flag becomes the drum bank
    if (
        this.patch.isGMGSDrum &&
        BankSelectHacks.isSystemXG(this.channelSystem)
    ) {
        this.setIsGMGSDrum(false);
        this.setBankLSB(0, "drumNormalization");
        this.setBankMSB(BankSelectHacks.getDrumBank(this.channelSystem));
    }

    this.patch.program = program;
    // A refresh selects the same program again
    if (cause !== "refresh") this.kitProgram = this.synthCore.currentKit;
    const selection = this.synthCore.soundBankManager.selectPreset(
        this.patch,
        this.channelSystem,
        this.channel % 16 === MIDI_DRUM_CHANNEL,
        this.bankLSBBinding,
        this.kitProgram
    );
    const record = selectionRecord(selection);
    this.selection = { cause, record };
    let preset = selection.preset;
    const fallback = preset
        ? undefined
        : this.synthCore.onMissingPreset(this.patch, this.channelSystem);
    this.synthCore.reportTransition(
        "select",
        this.channel,
        undefined,
        -1,
        this.synthCore.currentOrigin,
        {
            cause,
            lsbStore: this.bankLSBStore,
            selection: record,
            fallback: fallback ? presetIdentity(fallback) : undefined
        }
    );
    preset ??= fallback;
    if (!preset) {
        // A channel without a selected preset plays nothing until a later selection finds one (SFe 4.0, section 11.2.3)
        this.preset = undefined;
        // The empty name tells the host there is no preset
        this.synthCore.callEvent("programChange", {
            channel: this.channel,
            bankLSB: this.patch.bankLSB,
            bankMSB: this.patch.bankMSB,
            program: this.patch.program,
            name: "",
            isGMGSDrum: this.patch.isGMGSDrum,
            isDrum: this._drumChannel
        });
        return;
    }

    const replaced = preset !== this.preset;
    this.preset = preset;

    // Drums first
    if (preset.isDrum !== this._drumChannel) {
        this.setDrumFlag(preset.isDrum);
    }
    // In GS, changing the drum set initializes the drum setup (SC-8850 p.240), and selecting the same kit again keeps
    // the setup the part received, NRPN values included (p.228: a Program Change does not reset them).
    // No source gives the other systems that distinction, so they initialize it at every selection, as before
    if (replaced || this.channelSystem !== "gs") this.resetDrumParams();

    // Commit changes made to user drums.
    // SCVA does not play drum sounds until the change is sent, even if this patch was selected before then.
    // See the corresponding test in MIDI tests.
    // With the User Drum lock on, the set still gets copied here, the lock only keeps MIDI from editing it.
    if (
        preset.isGMGSDrum &&
        (preset.program === GS_USER_DRUM_1 || preset.program === GS_USER_DRUM_2)
    ) {
        SpessaLog.info(
            `%cCommitting changes to User Drum Set ${preset.program - 63}!`,
            ConsoleColors.info
        );
        // Copy drum param data
        if (preset instanceof UserDrumSet) {
            // The notes that start from now on sound the new mapping, held notes keep theirs.
            // Their voices rebuild from its kept resolutions, so the cached ones only free memory here
            this.synthCore.purgeCachedPatch(preset.commit());
            const keyParams = preset.mapping.keyParams;
            // The commit gives the part the set's drum setup, also when the same set is selected again.
            // The drum lock keeps the channel's own drum parameters, like resetDrumParams above
            if (!this.synthCore.systemParameters.drumLock)
                for (let i = 0; i < keyParams.length; i++) {
                    const binding = keyParams[i];
                    DrumParameterUtils.copyInto(binding, this.drumParams[i]);
                    // SC-55 uses 100 cents, SC-88 and above is 50
                    // Refer to source binding and convert the copy to semitones
                    this.drumParams[i].pitchCoarse *=
                        binding.sourceDrumSet === 1 ? 1 : 0.5;
                }
        } else {
            // A preset of a listed bank at a user drum set number: its cached voices are dropped, as before
            this.synthCore.purgeCachedPatch(preset);
            SpessaLog.warn(
                `Current patch should be GS User Drum! Instead found ${preset.name}.`
            );
        }
    }

    // Do not spread the preset as we don't want to copy it entirely.
    this.synthCore.callEvent("programChange", {
        channel: this.channel,
        bankLSB: this.preset.bankLSB,
        bankMSB: this.preset.bankMSB,
        program: this.preset.program,
        name: this.preset.name,
        isGMGSDrum: this.preset.isGMGSDrum,
        isDrum: this.preset.isDrum
    });
}
