// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): the mode messages, the damper (CC 64, with the
// GM2 re-damper), the sostenuto (CC 66, GM2 3.3.9) and All Sound Off decide on the note records (note_records.ts).
// A Bank Select LSB (CC 32) the part accepts stores the LSB binding of the message with it. The Legato Footswitch
// (CC 68) makes the part monophonic and returns it to its prior mode (MIDI 1.0, Legato Footswitch). Portamento
// Control (CC 84) arms the next received Note-On instead of setting a conditional flag and the last note. In the GM2
// system a melody part ignores Mono Mode On unless M = 1.
import type { MIDIChannel } from "./midi_channel";
import {
    type MIDIController,
    MIDIControllers,
    NonRegisteredParameterTypesMSB
} from "../../../midi/enums";
import { MIDI_DRUM_CHANNEL } from "../synth_constants";
import {
    allNotesOff,
    damperDownTransition,
    damperUp,
    sostenutoChange
} from "./note_records";

/**
 * Handles MIDI controller changes for a channel.
 * @param controller The MIDI controller number (0-127).
 * @param value The value of the controller (0-127).
 * @param sendEvent If an event should be emitted.
 * @remarks
 * This function processes MIDI controller changes, updating the channel's
 * midiControllers table and handling special cases like bank select,
 * data entry, and sustain pedal. It also computes modulators for all voices
 * in the channel based on the controller change.
 */
export function controllerChange(
    this: MIDIChannel,
    controller: MIDIController,
    value: number,
    sendEvent = true
) {
    if (controller > 127 || value < 0)
        throw new Error("Invalid MIDI Controller.");

    // The data entry LSB is the lower 7 bits of the data entry (CC 6).
    // The other LSB controllers (CC 33 to 63) are independent 7-bit controllers (SFe 4.0, section 11.3),
    // Bank select (CC 0 and 32) is handled separately
    if (controller === MIDIControllers.dataEntryLSB) {
        // A lock on either controller of the pair keeps the 14-bit value
        if (
            this.lockedControllers[MIDIControllers.dataEntryMSB] ||
            this.lockedControllers[controller]
        )
            return;
        this._midiControllers[MIDIControllers.dataEntryMSB] =
            (this._midiControllers[MIDIControllers.dataEntryMSB] & 0x3f_80) |
            (value & 0x7f);
    }
    if (this.lockedControllers[controller]) return;

    // GM2 2.5 and 3.5.6: a melody part responds to Mono Mode On only with M = 1. Any other value is invalid and the
    // whole message is ignored. GS sets mono for any value (SC-8850 manual), so this is the GM2 system only
    if (
        controller === MIDIControllers.monoModeOn &&
        value !== 1 &&
        this.channelSystem === "gm2" &&
        !this._drumChannel
    )
        return;

    // The pedals act on their transitions
    const previousValue = this._midiControllers[controller] >> 7;

    // Apply the cc to the table as the top 7 bits. Only the data entry has lower bits, which it keeps
    this._midiControllers[controller] =
        (value << 7) | (this._midiControllers[controller] & 0x7f);

    // Interpret special CCs
    {
        switch (controller) {
            // Channel mode messages
            // Mono and Poly On act as All Notes Off too, as MIDI 1.0 asks (SFe 4.0, section 11.5)
            case MIDIControllers.omniModeOff:
            case MIDIControllers.omniModeOn:
            case MIDIControllers.monoModeOn:
            case MIDIControllers.polyModeOn:
            case MIDIControllers.allNotesOff: {
                // A note off for every key that is down: the pedals hold them, like GS and XG devices do.
                // Voices that ignore note off are not held, so they get released
                allNotesOff.call(this);
                // The mode changes after the notes off, so they follow the previous mode
                if (controller === MIDIControllers.polyModeOn) {
                    this.setMIDIParameter("polyMode", true);
                } else if (controller === MIDIControllers.monoModeOn) {
                    this.setMIDIParameter("polyMode", false);
                }
                break;
            }

            case MIDIControllers.allSoundOff: {
                this.stopAllNotes(true, "allSoundOff");
                break;
            }

            // Special case: bank select
            case MIDIControllers.bankSelect: {
                // GM ignores bank selects
                if (this.channelSystem === "gm") break;
                // This emulates the XG "DRUM PART PROTECT MODE", which is not implemented yet,
                // So it is always on: part 10 only receives the drum banks 120, 126 and 127 and can never be melodic!
                // 120 is the GM2 drum bank, SFe 4.0, section 11.2.2 accepts it too
                // GM2 has no such rule, its channel 10 turns melodic with bank 121.
                // Testcase
                // Dave-Rodgers-D-j-Vu-Anonymous-20200419154845-nonstop2k.com.mid
                if (
                    this.channel % 16 === MIDI_DRUM_CHANNEL &&
                    this.channelSystem === "xg" &&
                    value !== 120 &&
                    value !== 126 &&
                    value !== 127
                ) {
                    break;
                }
                this.setBankMSB(value);
                break;
            }

            case MIDIControllers.bankSelectLSB: {
                // GM ignores bank selects
                if (this.channelSystem === "gm") break;
                // A use's message carries its binding, a raw store none (SpessaSynthProcessor.currentBinding)
                this.setBankLSB(
                    value,
                    "controlChange",
                    this.synthCore.currentBinding
                );
                break;
            }

            case MIDIControllers.pan: {
                // Pan disables random pan
                if (this._midiParameters.randomPan)
                    this.setMIDIParameter("randomPan", false);
                this.computeModulatorsAll(1, controller);
                break;
            }

            case MIDIControllers.variationDepth: {
                this.synthCore.updateActiveGSEffects();
                // The send itself is a modulator (variationEffectsSend)
                this.computeModulatorsAll(1, controller);
                break;
            }

            case MIDIControllers.registeredParameterLSB:
            case MIDIControllers.registeredParameterMSB: {
                // Clear and set state.
                // This is technically not a MIDI behavior,
                // But some MIDI files only send MSB data:
                // https://github.com/spessasus/spessasynth_core/pull/78#discussion_r3233413622
                this._midiControllers[MIDIControllers.dataEntryMSB] = 0;
                this.lastParameterIsRegistered = true;
                break;
            }

            case MIDIControllers.nonRegisteredParameterMSB: {
                // Sf spec section 9.6.2
                this.sf2NRPNGeneratorLSB = 0;

                // Clear and set state.
                // This is technically not a MIDI behavior,
                // But some MIDI files only send MSB data:
                // https://github.com/spessasus/spessasynth_core/pull/78#discussion_r3233413622
                this._midiControllers[MIDIControllers.dataEntryMSB] = 0;
                this.lastParameterIsRegistered = false;
                break;
            }

            case MIDIControllers.nonRegisteredParameterLSB: {
                if (
                    this._midiControllers[
                        MIDIControllers.nonRegisteredParameterMSB
                    ] >>
                        7 ===
                    NonRegisteredParameterTypesMSB.SF2
                ) {
                    // If a <100 value has already been sent, reset!
                    if (this.sf2NRPNGeneratorLSB % 100 !== 0)
                        this.sf2NRPNGeneratorLSB = 0;

                    switch (value) {
                        case 100: {
                            this.sf2NRPNGeneratorLSB += 100;

                            break;
                        }
                        case 101: {
                            this.sf2NRPNGeneratorLSB += 1000;

                            break;
                        }
                        case 102: {
                            this.sf2NRPNGeneratorLSB += 10_000;

                            break;
                        }
                        default: {
                            if (value < 100) this.sf2NRPNGeneratorLSB += value;
                        }
                    }
                }

                // Clear and set state.
                // This is technically not a MIDI behavior,
                // But some MIDI files only send MSB data:
                // https://github.com/spessasus/spessasynth_core/pull/78#discussion_r3233413622
                this._midiControllers[MIDIControllers.dataEntryMSB] = 0;
                this.lastParameterIsRegistered = false;
                break;
            }

            case MIDIControllers.dataEntryMSB:
            case MIDIControllers.dataEntryLSB: {
                this.dataEntry();
                break;
            }

            case MIDIControllers.resetAllControllers: {
                this.resetRP15();
                break;
            }

            case MIDIControllers.sustainPedal: {
                // The deferred Note-Offs act when the damper goes up (GM2 3.3.7)
                if (value < 64) damperUp.call(this);
                // Going down, piano timbres catch their released notes again (GM2 3.3.7, re-damper)
                else if (previousValue < 64) damperDownTransition.call(this);
                // The pedal is still a modulator source (SFe 4.0, section 7.4)
                this.computeModulatorsAll(1, controller);
                break;
            }

            case MIDIControllers.legatoFootswitch: {
                // MIDI 1.0, Legato Footswitch: on, the part goes monophonic; off, the voice assignment mode returns
                // to the state it was in before Legato On
                const wasOn = previousValue >= 64;
                const isOn = value >= 64;
                if (isOn && !wasOn) {
                    this.legatoPriorPolyMode = this._midiParameters.polyMode;
                    this.setMIDIParameter("polyMode", false);
                } else if (!isOn && wasOn) {
                    this.setMIDIParameter("polyMode", this.legatoPriorPolyMode);
                }
                this.computeModulatorsAll(1, controller);
                break;
            }

            case MIDIControllers.sostenutoPedal: {
                // GM2 3.3.9: captures the notes whose keys are down when it goes down
                sostenutoChange.call(this, previousValue >= 64, value >= 64);
                this.computeModulatorsAll(1, controller);
                break;
            }

            case MIDIControllers.portamentoControl: {
                // Portamento Control (MIDI 1.0 specification, pages 16 and 17):
                // The next Note-On the part receives uses it, even if portamento on/off (cc#65) is off
                this.portamentoControl = value;
                this.synthCore.reportTransition(
                    "portamentoControl",
                    this.channel,
                    undefined,
                    value,
                    this.synthCore.currentOrigin,
                    {}
                );
                this.computeModulatorsAll(1, controller);
                break;
            }

            // Default: just compute modulators
            default: {
                this.computeModulatorsAll(1, controller);
                break;
            }
        }
    }
    if (!sendEvent) return;

    this.synthCore.callEvent("controllerChange", {
        channel: this.channel,
        controller: controller,
        value: value
    });
}
