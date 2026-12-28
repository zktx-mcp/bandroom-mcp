// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0).
// SF2 overrides for moving instruments between banks with different defaults.
// SF2_PAN_AMOUNT and SF2_SEND_AMOUNT are the amounts of the default pan, reverb and chorus modulators of an SF2 bank
// without a DMOD chunk, for a host that mixes other audio with the parts.
export {
    SF2_PAN_AMOUNT,
    SF2_SEND_AMOUNT,
    sf2Overrides
} from "./soundfont/sf2_compatibility";
export * from "./types";
export * from "./enums";
export * from "./basic_soundbank/midi_patch";

export { Generator } from "./basic_soundbank/generator";
export {
    Modulator,
    SPESSASYNTH_DEFAULT_MODULATORS
} from "./basic_soundbank/modulator";
export { ModulatorSource } from "./basic_soundbank/modulator_source";
export { ModulatorCurve } from "./basic_soundbank/modulator_curve";
export {
    CustomCurve,
    type CustomCurvePoint,
    type CustomCurveUser
} from "./basic_soundbank/custom_curve";
export { BasicZone } from "./basic_soundbank/basic_zone";
export {
    BasicLinkedZone,
    type LinkableZoneChild
} from "./basic_soundbank/basic_linked_zone";
export { BasicSample, EmptySample } from "./basic_soundbank/basic_sample";
export { BasicInstrumentZone } from "./basic_soundbank/basic_instrument_zone";
export { BasicInstrument } from "./basic_soundbank/basic_instrument";
export { BasicPreset } from "./basic_soundbank/basic_preset";
export { BasicPresetZone } from "./basic_soundbank/basic_preset_zone";
export { BasicSoundBank } from "./basic_soundbank/basic_soundbank";
export {
    SoundBankCloner,
    DEFAULT_SOUND_BANK_CLONE_OPTIONS
} from "./basic_soundbank/sound_bank_cloner";
export {
    SoundBankLoader,
    DEFAULT_SOUND_BANK_LOAD_OPTIONS
} from "./sound_bank_loader";
