// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): a processed message may carry the sender's origin,
// the sound bank a bank select names (binding), whether a program change asks for a drum kit chosen from it (kit) and
// its group (SynthMethodOptions); a listed sound bank may have a role in a performance (SoundBankRole).
import type { MIDIPatchFull } from "../soundbank/basic_soundbank/midi_patch";

import type { BasicSoundBank } from "../soundbank/basic_soundbank/basic_soundbank";
import type { VoiceParameters } from "../soundbank/types";
import type {
    GSChorusProcessor,
    GSDelayProcessor,
    GSEqualizerProcessor,
    GSInsertionBlock,
    GSReverbProcessor
} from "./audio_engine/effects/gs/types";
import type { XGReverbBlock } from "./audio_engine/effects/xg/interface/xg_reverb_block";
import type { XGChorusBlock } from "./audio_engine/effects/xg/interface/xg_chorus_block";
import type { XGVariationBlock } from "./audio_engine/effects/xg/interface/xg_variation_block";
import type { XGInsertionBlock } from "./audio_engine/effects/xg/interface/xg_insertion_block";

/**
 * Represents a single entry in the {@link SoundBankManager} list.
 *
 * @group Synthesizer.Sound Bank Integration
 */
export interface SoundBankManagerListEntry {
    /**
     * The unique string identifier of the sound bank,
     * used to specify which one to add/remove.
     */
    id: string;
    /**
     * The sound bank itself.
     */
    soundBank: BasicSoundBank;
    /**
     * The bank MSB offset for this sound bank.
     * This value will be added to all {@link BasicPreset.bankMSB} fields when resolving the preset list,
     * except for the XG drum banks (120 and 127). The result is capped at 127.
     */
    bankOffset: number;
    /**
     * The role of the sound bank in a performance, undefined for a bank without one.
     * See {@link SoundBankRole}.
     */
    role?: SoundBankRole;
}

/**
 * The role a sound bank has in a performance, which decides how preset selection compares its bank LSBs.
 *
 * - `default`: the bank whose presets a bank select names with their own numbers.
 * Without a binding, a bank LSB comparison admits its presets at their own bank LSB.
 * - `alternate`: a bank a bank select names only by its binding ({@link SynthMethodOptions.binding}).
 * Its bank LSBs never meet a request's bank LSB by number.
 *
 * A bank without a role compares every number as it is, as a stack of native banks does.
 *
 * @group Synthesizer.Sound Bank Integration
 */
export type SoundBankRole = "default" | "alternate";

export * from "./events";

/**
 * Additional scheduling options for {@link SpessaSynthProcessor}.
 *
 * @group Synthesizer.Options
 */
export interface SynthMethodOptions {
    /**
     * The {@link SpessaSynthProcessor.currentTime} when the event should execute, in seconds.
     */
    time: number;
    /**
     * Who sent the message, as the sender names it. The receiver does not interpret it:
     * it stays with every note the message starts and with every reported decision about them,
     * and decides which voices {@link SpessaSynthProcessor.setMutedOrigins} silences.
     */
    origin?: unknown;
    /**
     * The ID of the listed sound bank that the bank select of this message names.
     * Only a Control Change carries it: a Bank Select LSB (CC 32) that a part stores keeps it as the part's LSB
     * binding, which preset selection reads. Every other store of the bank LSB (a message without one, a System
     * Exclusive, a reset, a part mode change) leaves the part without one.
     */
    binding?: string;
    /**
     * If this message asks for a drum kit its use chose by its program, without a bank number.
     * Only a Program Change carries it. GM2 and XG ask for drums by a bank number, and a GM/GS kit has none, so there
     * the part selects the kit the bound sound bank holds at the program. Without such a kit it selects by its numbers.
     */
    kit?: boolean;
    /**
     * The sequence number of the group of messages this message belongs to, in schedule order.
     * Every decision the message causes is stamped with it, and a cut separates the onsets of its group from earlier
     * material by it ({@link SpessaSynthProcessor.cut}). A message without one is a group of its own.
     * The receiver's own numbers are negative, so a sender's groups are 0 or more.
     */
    group?: number;
}

/**
 * Additional options when initializing a {@link SpessaSynthProcessor}.
 *
 * @group Synthesizer.Options
 */
export interface SynthProcessorOptions {
    /**
     * The most decoded sample data the synthesizer keeps, in bytes.
     * When over it, the least recently played samples drop their decoded data and decode again when played.
     * Only samples with raw data are dropped, since only they can decode it again. New audio data stays.
     * Defaults to Infinity, which keeps everything.
     *
     * > **Tip**
     * >
     * > Decoded data is 4 bytes per sample point, twice the size of 16-bit data.
     * > This helps with very large sound banks.
     */
    decodedSampleBudget: number;
    /**
     * The maximum buffer size the synthesizer can render at once.
     * Attempting to `.process()` more samples than this will result in an error.
     * Defaults to 128.
     *
     * > **Important**
     * >
     * > It is recommended to not increase this value.
     */
    maxBufferSize: number;
    /**
     * If the synthesizer processes the audio effects.
     * This can be changed later.
     */
    effectsEnabled: boolean;
    /**
     * If the event system is enabled.
     * This can be changed later.
     *
     * Event types are described here: {@link SynthesizerEvent}
     */
    eventsEnabled: boolean;
    /**
     * The initial time of the synthesizer, in seconds.
     */
    initialTime: number;

    /**
     * Optional custom GS reverb processor for the synthesizer. Leave undefined to use {@link DefaultGSReverb}.
     */
    gsReverbProcessor?: GSReverbProcessor;

    /**
     * Optional custom GS chorus processor for the synthesizer. Leave undefined to use {@link DefaultGSChorus}.
     */
    gsChorusProcessor?: GSChorusProcessor;

    /**
     * Optional custom GS delay processor for the synthesizer. Leave undefined to use {@link DefaultGSDelay}.
     */
    gsDelayProcessor?: GSDelayProcessor;

    /**
     * Optional custom GS equalizer processor for the synthesizer. Leave undefined to use {@link DefaultGSEqualizer}.
     */
    gsEqualizerProcessor?: GSEqualizerProcessor;

    /**
     * Optional custom GS insertion block for the synthesizer. Leave undefined to use {@link DefaultGSInsertion}.
     */
    gsInsertionBlock?: GSInsertionBlock;

    /**
     * Optional custom XG reverb block for the synthesizer. Leave undefined to use {@link DefaultXGReverb}.
     *
     * > **Note**
     * >
     * > Only active in XG mode.
     */
    xgReverbBlock?: XGReverbBlock;

    /**
     * Optional custom XG chorus block for the synthesizer. Leave undefined to use {@link DefaultXGChorus}.
     *
     * > **Note**
     * >
     * > Only active in XG mode.
     */
    xgChorusBlock?: XGChorusBlock;

    /**
     * Optional custom XG variation block for the synthesizer. Leave undefined to use {@link DefaultXGVariation}.
     *
     * > **Note**
     * >
     * > Only active in XG mode.
     */
    xgVariationBlock?: XGVariationBlock;

    /**
     * Optional custom XG insertion blocks for the synthesizer. Leave undefined to use {@link DefaultXGInsertion}.
     * Default amount is 4 but theoretically any amount up to 127 (so 128 blocks) can be addressed.
     *
     * > **Note**
     * >
     * > Only active in XG mode.
     */
    xgInsertionBlocks?: XGInsertionBlock[];
}

export * from "./audio_engine/effects/types";

/**
 * A generic synthesizer patch that can return voice parameters.
 * This is used for the virtual GS user drum preset.
 *
 * @group Synthesizer.Sound Bank Integration
 */
export interface SynthesizerPatch extends MIDIPatchFull {
    /**
     * Returns the voice synthesis data for this preset.
     * @param midiNote the MIDI note number.
     * @param velocity the MIDI velocity.
     * @returns the returned sound data.
     */
    getVoiceParameters(midiNote: number, velocity: number): VoiceParameters[];
}
