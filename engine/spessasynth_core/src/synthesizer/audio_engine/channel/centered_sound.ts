// Added by Bandroom to spessasynth_core 4.4.16 (Apache-2.0, commit 961d979e9e70f8dbcaa538f746a1ee6481fa35dc).
// A saved vocal line has no channel and no voice, and is to be placed and sent to the effects as an instrument is. This
// gives it the four levels a centered voice would have, and calls the functions the voices call for the rest, so there
// is one calculation of the pan and the sends. It holds no amount, curve, table or gain of its own.
//
// When upgrading, check that each of these still holds, by comparing upstream's source with this directory's:
// - the default modulators of CC 10, 91 and 93 of an SF2 bank (sf2DefaultModulators in soundfont/sf2_compatibility.ts,
//   whose amounts Bandroom changed: 1000 and 200) and of CC 94 (basic_soundbank/modulator.ts): one for each controller,
//   linear in it alone, so its second source gives 1 and its transform changes nothing;
// - how a controller becomes a generator: ModulatorSource.getValue (basic_soundbank/modulator_source.ts),
//   computeModulator and finalGeneratorValue (voice/compute_modulator.ts), which alone limits it and cuts it to the whole
//   value both use; upstream cuts it by storing it in Voice.modulatedGenerators, so carry a change of that type into it;
// - what a voice does with them: getPanIndex, computeSendLevels and mixVoiceSendBuffer (render_voice.ts);
// - SpessaSynthProcessor.process (processor.ts): it adds to the output it is given, and moves the sends into the effect
//   inputs after the voices and before any effect, so what is sent before the call is in that call's block;
// - gsDelayActive, which computeSendLevels turns on and a reset turns off, and the order the effects run in.
import type { SpessaSynthProcessor } from "../../processor";
import {
    type GeneratorType,
    GeneratorTypes
} from "../../../soundbank/basic_soundbank/generator_types";
import type { Modulator } from "../../../soundbank/basic_soundbank/modulator";
import { SOURCE_VALUE_7_BIT } from "../../../soundbank/basic_soundbank/modulator_curve";
import { sf2DefaultModulators } from "../../../soundbank/soundfont/sf2_compatibility";
import { type MIDIController, MIDIControllers } from "../../../midi/enums";
import { finalGeneratorValue } from "../voice/compute_modulator";
import {
    computeSendLevels,
    getPanIndex,
    mixVoiceSendBuffer,
    type VoiceSendBuffer
} from "./render_voice";

const DEFAULT_MODULATORS = sf2DefaultModulators().modulators;

function defaultModulator(
    controller: MIDIController,
    destination: GeneratorType
) {
    const modulator = DEFAULT_MODULATORS.find(
        (m) =>
            m.destination === destination &&
            m.primarySource.isController(controller)
    );
    if (!modulator)
        throw new Error(
            `No default modulator from controller ${controller} to generator ${destination}`
        );
    return modulator;
}

const PAN = defaultModulator(MIDIControllers.pan, GeneratorTypes.pan);
const REVERB = defaultModulator(
    MIDIControllers.reverbDepth,
    GeneratorTypes.reverbEffectsSend
);
const CHORUS = defaultModulator(
    MIDIControllers.chorusDepth,
    GeneratorTypes.chorusEffectsSend
);
const VARIATION = defaultModulator(
    MIDIControllers.variationDepth,
    GeneratorTypes.variationEffectsSend
);

/**
 * The generator a controller's default modulator gives a voice whose own is 0.
 */
function generatorValue(modulator: Modulator, controllerValue: number) {
    return finalGeneratorValue(
        modulator.destination,
        modulator.primarySource.getCurveValue(
            SOURCE_VALUE_7_BIT[controllerValue]
        ) * modulator.transformAmount
    );
}

/**
 * Mixes a sound of no channel into the output and the effect sends as a centered voice of an SF2 bank without default
 * modulators of its own, then clears its buffer. Call it before {@link SpessaSynthProcessor.process} for the same block.
 * The sound is mixed at the gain it has: no channel's settings, equalizer or insertion effect apply to it.
 * @param core The synthesizer whose effects take the sends.
 * @param sound The sound's samples of the block, from index 0. Its pan and send levels are set here.
 * @param pan The value of CC 10, 0 to 127.
 * @param reverb The value of CC 91, 0 to 127.
 * @param chorus The value of CC 93, 0 to 127.
 * @param variation The value of CC 94, 0 to 127: the GS delay's, or the XG variation's while it is a system effect.
 * @param left The left output buffer, as given to `process`.
 * @param right The right output buffer, as given to `process`.
 * @param startIndex The offset of the block in the outputs.
 * @param sampleCount The number of samples in the block.
 */
export function mixCenteredSound(
    core: SpessaSynthProcessor,
    sound: VoiceSendBuffer,
    pan: number,
    reverb: number,
    chorus: number,
    variation: number,
    left: Float32Array,
    right: Float32Array,
    startIndex: number,
    sampleCount: number
) {
    const levels = computeSendLevels(
        core,
        generatorValue(REVERB, reverb),
        generatorValue(CHORUS, chorus),
        generatorValue(VARIATION, variation)
    );
    sound.panIndex = getPanIndex(generatorValue(PAN, pan));
    sound.reverb = levels.reverb;
    sound.chorus = levels.chorus;
    sound.variation = levels.variation;
    mixVoiceSendBuffer(core, sound, left, right, startIndex, sampleCount);
}
