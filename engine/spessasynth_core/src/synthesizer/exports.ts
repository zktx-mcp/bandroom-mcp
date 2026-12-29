// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): exports the types of the receiver's records and
// held facts (accepted notes, selections, GS user drum set mappings).
// Non-rendering comparisons use the same material, pitch and rhythm decisions as attacks and releases.
// mixCenteredSound, with the VoiceSendBuffer it takes, is for a host that plays a sound of no channel through the same
// pan, sends and effects as the voices.
export { zonePreset, presetIdentity } from "./audio_engine/channel/accepted_note";
export { soundingPitch, soundKey, senseVelocity } from "./audio_engine/channel/note_on";
export { rhythmGroupOf, rhythmKeyRespondsToNoteOff } from "./audio_engine/channel/gm2_rhythm_sets";
export { MATRIX_CHANNEL_ROW, MATRIX_DESTINATION_COUNT } from "./audio_engine/channel/controller_matrix";
export * from "./types";
export * from "./enums";
export { DefaultGSReverb } from "./audio_engine/effects/gs/implementation/reverb";
export { DefaultGSChorus } from "./audio_engine/effects/gs/implementation/chorus";
export { DefaultGSDelay } from "./audio_engine/effects/gs/implementation/delay";
export { DefaultGSEqualizer } from "./audio_engine/effects/gs/implementation/equalizer";
export { DefaultGSInsertion } from "./audio_engine/effects/gs/implementation/insertion";
export { DefaultXGReverb } from "./audio_engine/effects/xg/implementation/reverb";
export { DefaultXGChorus } from "./audio_engine/effects/xg/implementation/chorus";
export { DefaultXGVariation } from "./audio_engine/effects/xg/implementation/variation";
export { DefaultXGInsertion } from "./audio_engine/effects/xg/implementation/insertion";
export { DefaultXGEffect } from "./audio_engine/effects/xg/implementation/effect";
export { DefaultXGSystemEffect } from "./audio_engine/effects/xg/implementation/system_effect";

export { SoundBankManager } from "./audio_engine/sound_bank_manager";
export { SpessaSynthProcessor } from "./processor";
export { MIDIChannel } from "./audio_engine/channel/midi_channel";
export { DEFAULT_GLOBAL_SYSTEM_PARAMETERS } from "./audio_engine/parameters/system";
export { DEFAULT_GLOBAL_MIDI_PARAMETERS } from "./audio_engine/parameters/midi";
export { DEFAULT_CHANNEL_SYSTEM_PARAMETERS } from "./audio_engine/channel/parameters/system";
export { DEFAULT_CHANNEL_MIDI_PARAMETERS } from "./audio_engine/channel/parameters/midi";
export {
    SPESSASYNTH_GAIN_FACTOR,
    SPESSA_BUFSIZE,
    MIDI_DRUM_CHANNEL,
    DEFAULT_SYNTH_MODE,
    VOICE_CAP
} from "./audio_engine/synth_constants";
export * from "./audio_engine/channel/types";
export type { GlobalMIDIParameter } from "./audio_engine/parameters/midi";
export type { GlobalSystemParameter } from "./audio_engine/parameters/system";
export type { ChannelSystemParameter } from "./audio_engine/channel/parameters/system";
export type { ChannelMIDIParameter } from "./audio_engine/channel/parameters/midi";
export type { SynthesizerSnapshot } from "./audio_engine/synthesizer_snapshot";
export type { ControllerMatrixSnapshot } from "./audio_engine/channel/controller_matrix";
export type {
    AcceptedNote,
    BankLSBStore,
    HoldCause,
    KeyUpCause,
    NoteCutReason,
    NoteEndReason,
    NoteGlide,
    NoteIgnoreReason,
    NoteTransition,
    NoteTransitionBase,
    NoteTransitionKind,
    PartStateField,
    PresetIdentity,
    RealizeOperation,
    SelectionCause,
    SelectionRecord,
    ZoneRecord
} from "./audio_engine/channel/accepted_note";
export type { PresetSelection } from "./audio_engine/sound_bank_manager";
export type {
    UserDrumKeySource,
    UserDrumMapping
} from "./audio_engine/user_drum_set";
export {
    DEFAULT_DRUM_REVERB,
    DEFAULT_MIDI_CONTROLLERS
} from "./audio_engine/channel/reset";
export { VoiceSendBuffer } from "./audio_engine/channel/render_voice";
export { mixCenteredSound } from "./audio_engine/channel/centered_sound";
