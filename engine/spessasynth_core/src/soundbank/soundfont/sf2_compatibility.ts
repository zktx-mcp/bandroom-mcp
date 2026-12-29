// Modified by Bandroom from spessasynth_core 4.4.16 (Apache-2.0): SF2 modulator amounts are read and written as the
// file has them (the times 5 send scaling and its limit to 1000 are gone), and an SF2 bank without a DMOD chunk gets
// the SoundFont 2.04 default modulators with their section 8.4 amounts (pan 1000, reverb and chorus sends 200, and
// 8.4.2 and 8.4.3), which is also the list the SF2 writer compares against to decide on DMOD, and the one a sound of no
// channel answers its pan and sends by (../../synthesizer/audio_engine/channel/centered_sound.ts).
import {
    copyDefaultModulators,
    DecodedModulator,
    DEFAULT_RESONANT_MOD_AMOUNT_SOURCE,
    DEFAULT_RESONANT_MOD_SOURCE,
    isIllegalSource,
    Modulator
} from "../basic_soundbank/modulator";
import { ModulatorSource } from "../basic_soundbank/modulator_source";
import { Generator } from "../basic_soundbank/generator";
import {
    type GeneratorType,
    GeneratorTypes,
    INSTRUMENT_ONLY_GENERATORS,
    PRE_VOICE_GENERATORS
} from "../basic_soundbank/generator_types";
import { CustomCurve } from "../basic_soundbank/custom_curve";
import {
    ModulatorControllerSources,
    ModulatorCurveTypes,
    ModulatorTransformTypes
} from "../enums";
import { MIDIControllers } from "../../midi/enums";
import type { BasicSoundBank } from "../basic_soundbank/basic_soundbank";
import type { BasicPreset } from "../basic_soundbank/basic_preset";
import type { BasicSample } from "../basic_soundbank/basic_sample";
import type { SF2Losses } from "../types";
import * as AudioFiles from "../../utils/audio_files/audio_files";
import { BYTES_PER_POINT } from "../../utils/audio_files/pcm";
import { isWrittenAsSilence } from "../sample_data";

/**
 * Sf2_compatibility.ts
 * purpose: everything that differs between a plain SoundFont 2 file and the bank model (which is SFe).
 * The binary reading and writing is shared with SFe, the rules are all here:
 * - what an SF2 file can't store (section 9 of the SFe specification), used by the writer and the loss report
 * - what a bank read from SF2 needs changed, used by the reader
 */

// The amount of the SoundFont 2.04 default CC 10 to pan modulator (section 8.4.6)
const SF2_PAN_AMOUNT = 1000;

// The amount of the SoundFont 2.04 default CC 91 to reverb and CC 93 to chorus send modulators (sections 8.4.8 and 8.4.9)
const SF2_SEND_AMOUNT = 200;

// The initial attenuation of an SF2 file is 2.5 times the centibels of the bank (the EMU8000 factor of 0.4)
const SF2_ATTENUATION_SCALE = 0.4;

// The amount 0 twin of the default CC 71 to filterQOffset modulator, it turns that one off in a zone (SFe 4.0, section 9.2)
const resonanceTwin = () =>
    new DecodedModulator(
        DEFAULT_RESONANT_MOD_SOURCE,
        DEFAULT_RESONANT_MOD_AMOUNT_SOURCE,
        GeneratorTypes.filterQOffset,
        0,
        0
    );

// If an instrument zone of an SF2 file without DMOD gets the twin.
// It needs a CC 71 to initialFilterQ modulator with any SF2 curve. Ignored modulators don't count
function hasResonanceModulator(modulators: readonly Modulator[]) {
    return modulators.some(
        (m) =>
            !isIgnoredModulator(m) &&
            m.destination === GeneratorTypes.initialFilterQ &&
            m.primarySource.isController(MIDIControllers.filterResonance) &&
            m.primarySource.curveType <= ModulatorCurveTypes.switch &&
            m.secondarySource.curveType <= ModulatorCurveTypes.switch
    );
}

function isEnvelopeTime(s: ModulatorSource) {
    return (
        s.isController(MIDIControllers.attackTime) ||
        s.isController(MIDIControllers.decayTime) ||
        s.isController(MIDIControllers.releaseTime)
    );
}

// The amount of 50 cents in the default modulator is 1600, SF2 has 50
const SF2_DEPTH_SCALE = 32;

function isDepthRange(s: ModulatorSource) {
    return (
        !s.isCC && s.index === ModulatorControllerSources.modulationDepthRange
    );
}

// The pitch destinations of a mod wheel vibrato
function isVibratoDestination(m: Modulator) {
    return (
        m.destination === GeneratorTypes.modLfoToPitch ||
        m.destination === GeneratorTypes.vibLfoToPitch
    );
}

/**
 * Makes an SF2 mod wheel vibrato modulator follow RPN 5: the Modulation Depth Range becomes its amount source,
 * and its amount is multiplied by 32. Other modulators are left alone.
 * @param m The modulator, changed in place.
 * @internal
 */
export function followModulationDepth(m: Modulator) {
    // CC 1 as the source, no amount source and an amount that fits after scaling
    if (
        !m.primarySource.isController(MIDIControllers.modulationWheel) ||
        m.secondarySource.toSourceEnum() !== 0x0 ||
        !isVibratoDestination(m) ||
        m.transformAmount < -1023 ||
        m.transformAmount > 1023
    ) {
        return;
    }
    m.secondarySource.index = ModulatorControllerSources.modulationDepthRange;
    m.transformAmount *= SF2_DEPTH_SCALE;
}

/**
 * The modulator as a format without the Modulation Depth Range stores it (SF2 and DLS).
 * @param m The modulator.
 * @returns The same modulator if it does not use the range, a copy without the amount source and with a
 * 32 times smaller amount (limited to -1023 to 1023) if it is a mod wheel vibrato with a pitch destination,
 * and undefined if it can't be stored.
 * @internal
 */
export function withoutModulationDepth(m: Modulator) {
    if (isDepthRange(m.primarySource)) return undefined;
    if (!isDepthRange(m.secondarySource)) return m;
    // The amount source must be the plain range (0x0011), another form would change meaning without it
    if (
        !m.primarySource.isController(MIDIControllers.modulationWheel) ||
        !isVibratoDestination(m) ||
        m.secondarySource.toSourceEnum() !==
            ModulatorControllerSources.modulationDepthRange
    ) {
        return undefined;
    }
    const copy = Modulator.copyFrom(m);
    copy.secondarySource.index = ModulatorControllerSources.noController;
    copy.secondarySource.curveType = ModulatorCurveTypes.linear;
    copy.secondarySource.isBipolar = false;
    copy.secondarySource.isNegative = false;
    copy.transformAmount = Math.max(
        -1023,
        Math.min(1023, Math.round(m.transformAmount / SF2_DEPTH_SCALE))
    );
    return copy;
}

/**
 * If SF2 can store the generator. The generators above endOper are SFe only.
 * The sampleModes values outside 0 to 3 are written in another form, see {@link toSF2Generator}.
 * @param type The generator type.
 * @internal
 */
export function sf2KeepsGenerator(type: GeneratorType) {
    return type <= GeneratorTypes.endOper;
}

/**
 * If SF2 can store the rate of the sample. A rate of 0 is illegal there (SoundFont 2.04, section 7.10),
 * so SF2 and SF3 get such a sample as silence, which is how it plays (SFe 4.0, section 9.1).
 * @param sample The sample.
 * @internal
 */
export function sf2AllowsRate(sample: BasicSample) {
    return sample.sampleRate !== 0;
}

/**
 * If SF2 can store the modulator. Destinations above endOper and custom curves are SFe only,
 * and so is the Modulation Depth Range, except for the mod wheel vibrato that follows it.
 * Ignored modulators are not written either (SFe 4.0, section 9.1).
 * @param m The modulator.
 * @param preset If the modulator is in a preset zone.
 * @internal
 */
export function sf2KeepsModulator(m: Modulator, preset = false) {
    return (
        !isIgnoredModulator(m, preset) &&
        m.destination <= GeneratorTypes.endOper &&
        !m.usesCustomCurve &&
        withoutModulationDepth(m) !== undefined
    );
}

/**
 * The initial attenuation of an SF2 file in the unit of the bank, true centibels.
 * The EMU8000 attenuation is 0.4 of what the file says, so the factor lives here and not in the synthesizer.
 * @param value The generator value of the file.
 * @internal
 */
export function fromSF2Attenuation(value: number) {
    return Math.round(value * SF2_ATTENUATION_SCALE);
}

/**
 * The generator as an SF2 file stores it. The initial attenuation is the inverse of {@link fromSF2Attenuation}.
 * @param g The generator of the bank.
 * @returns The same generator, or a copy with the scaled value if it is the initial attenuation.
 * @internal
 */
export function toSF2Generator(g: Generator) {
    if (g.type === GeneratorTypes.initialAttenuation) {
        return new Generator(
            g.type,
            Math.max(
                -32_768,
                Math.min(32_767, Math.round(g.value / SF2_ATTENUATION_SCALE))
            ),
            false
        );
    }
    // SF2 reads only the two lowest bits of sampleModes. The alternating loop becomes a forward loop
    // And any other value outside 0 to 3 becomes 0, written so the zone does not inherit the global zone's value (SFe 4.0, section 9.1)
    if (g.type === GeneratorTypes.sampleModes && (g.value < 0 || g.value > 3)) {
        return new Generator(g.type, g.value === 4 ? 1 : 0, false);
    }
    return g;
}

/**
 * The modulators of a zone or of the default list as an SF2 file stores them.
 * @param modulators The modulators of the bank.
 * @param preset If they are the modulators of a preset zone.
 * @returns The modulators to write. A mod wheel vibrato that follows RPN 5 is a copy, the rest are the same objects.
 * Amounts are written as the bank has them: SF2 and the bank share the unit of each destination (SoundFont 2.04, section 9.5).
 * @internal
 */
export function toSF2Modulators(
    modulators: readonly Modulator[],
    preset = false
) {
    const written = new Array<Modulator>();
    for (const m of modulators) {
        if (!sf2KeepsModulator(m, preset)) continue;
        written.push(withoutModulationDepth(m) ?? m);
    }
    return written;
}

/**
 * The default modulators of an SF2 bank without a DMOD chunk: the SFe list (section 7.3 of the SFe specification)
 * with the amounts of SoundFont 2.04, section 8.4, and the two modulators of that section the SFe list leaves out.
 * - 8.4.6 CC 10 to pan: 1000. Generator 17 ranges -500 to 500 (section 8.1.3) and the synthesizer limits
 *   the sum to that range, so the pan reaches its end before CC 10 does.
 * - 8.4.8 CC 91 to reverb and 8.4.9 CC 93 to chorus: 200, 20 % in the 0.1 % unit of generators 15 and 16.
 * - 8.4.2 note-on velocity to filter cutoff (-2400 cents) and 8.4.3 channel pressure to vibrato (50 cents).
 *
 * An amount is in the unit of its destination and adds to the generator (section 9.5). A zone modulator of the same
 * form replaces the default with its own amount, as read, and a preset modulator adds to it.
 * @returns the modulators and the curves they use.
 * @internal
 */
export function sf2DefaultModulators() {
    const defaults = copyDefaultModulators();
    for (const m of defaults.modulators) {
        if (m.transformType !== 0 || m.secondarySource.toSourceEnum() !== 0x0)
            continue;
        const source = m.primarySource.toSourceEnum();
        if (source === 0x02_8a && m.destination === GeneratorTypes.pan) {
            m.transformAmount = SF2_PAN_AMOUNT;
        } else if (
            (source === 0x00_db &&
                m.destination === GeneratorTypes.reverbEffectsSend) ||
            (source === 0x00_dd &&
                m.destination === GeneratorTypes.chorusEffectsSend)
        ) {
            m.transformAmount = SF2_SEND_AMOUNT;
        }
    }
    defaults.modulators.push(
        // 8.4.2 MIDI Note-On Velocity to Filter Cutoff
        new DecodedModulator(
            0x01_02,
            0x0,
            GeneratorTypes.initialFilterFc,
            -2400,
            0
        ),
        // 8.4.3 MIDI Channel Pressure to Vibrato LFO Pitch Depth
        new DecodedModulator(0x00_0d, 0x0, GeneratorTypes.vibLfoToPitch, 50, 0)
    );
    return defaults;
}

/**
 * Instrument-wide differences when collecting presets in one bank. SF2
 * §§8.4 and 9.5: an instrument override, including zero, precedes any
 * preset addition. An existing global or local override stays intact.
 */
export function sf2Overrides(
    source: BasicSoundBank,
    target: BasicSoundBank,
    global: readonly Modulator[]
) {
    const old = source.effectiveDefaultModulators;
    const defaults = target.effectiveDefaultModulators;
    const extra: Modulator[] = [];
    for (const m of old) {
        if (!defaults.some((d) => Modulator.isIdentical(d, m, true)))
            extra.push(Modulator.copyFrom(m));
    }
    for (const m of defaults) {
        if (old.some((d) => Modulator.isIdentical(d, m))) continue;
        const mute = Modulator.copyFrom(m);
        mute.transformAmount = 0;
        // A zone with its own CC71 to Q gets a resonance twin on reload.
        // When the source lacks this default, a neutral Q override
        // turns it off. The twin itself is SFe-only.
        if (Modulator.isIdentical(mute, resonanceTwin())) {
            if (hasResonanceModulator(global) || hasResonanceModulator(extra))
                continue;
            mute.destination = GeneratorTypes.initialFilterQ;
        }
        extra.push(mute);
    }
    return extra.filter((m) => !global.some((d) => Modulator.isIdentical(m, d)));
}

/**
 * If the DMOD chunk of an SF2 file is needed: SF2 does not write the default modulators an SF2 reader gives
 * a file without the chunk ({@link sf2DefaultModulators}). Removing one of them is a change too.
 * @param bank The bank to check.
 * @internal
 */
export function sf2NeedsDefaultModulators(bank: BasicSoundBank) {
    const unmatched = [...bank.defaultModulators];
    // One to one: every default is matched by exactly one modulator of the bank
    for (const d of sf2DefaultModulators().modulators) {
        const index = unmatched.findIndex((m) =>
            Modulator.isIdentical(d, m, true)
        );
        if (index === -1) return true;
        unmatched.splice(index, 1);
    }
    return unmatched.length > 0;
}

/**
 * The `wBank` of a preset in an SF2 file: 128 for drums, else the bank MSB, or the bank LSB if the MSB is 0 (XG).
 * @param preset The preset.
 * @internal
 */
export function getSF2BankNumber(preset: BasicPreset) {
    if (preset.isGMGSDrum) return 0x80;
    // A bank number is 7 bits, so a larger one from the API is limited instead of turning into another preset
    return Math.max(
        0,
        Math.min(127, preset.bankMSB === 0 ? preset.bankLSB : preset.bankMSB)
    );
}

/**
 * The mod wheel vibrato following RPN 5. Every other amount stays as the file has it.
 */
function fromSF2Modulators(modulators: readonly Modulator[]) {
    for (const m of modulators) followModulationDepth(m);
}

/**
 * The default modulators the SF2 reader adds to a list read from DMOD,
 * since SF2 can't store them.
 */
function restoredDefaults(read: readonly Modulator[]) {
    // An empty list means no default modulators
    if (read.length === 0) return { modulators: [], curves: [] };
    const defaults = copyDefaultModulators();
    // A modulator that is ignored supersedes nothing (SFe 4.0, section 9.2)
    const valid = read.filter((m) => !isIgnoredModulator(m));
    // The envelope times come back unless the list has a CC 72, 73 or 75 modulator of its own (even with amount 0)
    const hasEnvelopeTime = valid.some(
        (m) =>
            isEnvelopeTime(m.primarySource) || isEnvelopeTime(m.secondarySource)
    );
    // The same for the variation send and CC 94
    const hasVariation = valid.some(
        (m) =>
            m.primarySource.isController(MIDIControllers.variationDepth) ||
            m.secondarySource.isController(MIDIControllers.variationDepth)
    );
    const modulators = defaults.modulators.filter((m) =>
        m.destination === GeneratorTypes.variationEffectsSend
            ? !hasVariation
            : !hasEnvelopeTime && isEnvelopeTime(m.primarySource)
    );
    const curves = defaults.curves.filter((c) =>
        modulators.some(
            (m) => m.primarySource.curve === c || m.secondarySource.curve === c
        )
    );
    return { modulators, curves };
}

/**
 * Turns the default modulators read from the DMOD chunk of an SF2 file into the list of the bank.
 * @param bank The bank being read, it receives the curves of the added modulators.
 * @param read The modulators of the chunk.
 * @returns The default modulators of the bank.
 * @internal
 */
export function fromSF2DefaultModulators(
    bank: BasicSoundBank,
    read: Modulator[]
) {
    fromSF2Modulators(read);
    const restored = restoredDefaults(read);
    bank.addCustomCurveList(restored.curves);
    return [...read, ...restored.modulators];
}

// What an SF2 round trip does to a list of modulators.
// Lost: the ones SF2 can't store and the reader does not bring back.
// Added: the ones the reader adds that the list does not have.
function roundTripChanges(
    modulators: readonly Modulator[],
    restored: readonly Modulator[],
    preset = false
) {
    return {
        lost: modulators.filter((m) => {
            // An ignored modulator is not written (SFe 4.0, section 9.1), it never applied, so it is not a loss
            if (isIgnoredModulator(m, preset)) return false;
            if (!sf2KeepsModulator(m, preset)) {
                return !restored.some((r) => Modulator.isIdentical(r, m, true));
            }
            // A mod wheel vibrato that reads back with another amount
            if (!isDepthRange(m.secondarySource)) return false;
            const read = Modulator.copyFrom(withoutModulationDepth(m) ?? m);
            followModulationDepth(read);
            return !Modulator.isIdentical(read, m, true);
        }),
        added: restored.filter(
            (r) => !modulators.some((m) => Modulator.isIdentical(r, m, true))
        ).length
    };
}

// Every generator a destination can be, the invalid one and endOper aside
const KNOWN_DESTINATIONS = new Set<number>(Object.values(GeneratorTypes));
KNOWN_DESTINATIONS.delete(GeneratorTypes.invalid);
KNOWN_DESTINATIONS.delete(GeneratorTypes.endOper);

// A modulator that SFe 4.0 ignores (section 7.4), the SF2 writer drops these (SFe 4.0, section 9.1).
// The reader gives most of them the invalid destination. The rest are an unknown transform or destination,
// A destination no modulator can change (or an instrument-only one in a preset zone),
// An unknown source type, or an illegal or reserved controller as a source
function isIgnoredModulator(m: Modulator, preset = false) {
    return (
        !KNOWN_DESTINATIONS.has(m.destination) ||
        PRE_VOICE_GENERATORS.has(m.destination) ||
        (preset && INSTRUMENT_ONLY_GENERATORS.has(m.destination)) ||
        (m.transformType !== ModulatorTransformTypes.linear &&
            m.transformType !== ModulatorTransformTypes.absolute) ||
        [m.primarySource, m.secondarySource].some(
            (s) =>
                s.curveType > ModulatorCurveTypes.custom || isIllegalSource(s)
        )
    );
}

/**
 * Counts what changes when the bank is written as SF2 and read back.
 * What the SF2 reader recreates as it was (the envelope time and variation send defaults)
 * is not counted.
 * @param bank The bank to check.
 * @internal
 */
export function getSF2LossesInternal(bank: BasicSoundBank) {
    // What writeSF2 stores as silence is lost, so the writer's own rule decides.
    // It decodes all raw data that isn't 16-bit already, and keeps no copy it decoded
    const silent = new Set(
        bank.samples.filter(
            (s) => !sf2AllowsRate(s) || isWrittenAsSilence(s, "s16le")
        )
    );
    const losses: SF2Losses = {
        generators: 0,
        alternatingLoops: 0,
        modulators: 0,
        defaultModulators: 0,
        customCurves: 0,
        addedModulators: 0,
        // SF2 stores the send amounts as the bank has them
        sendAmounts: 0,
        bankNumbers: 0,
        // Mono WAV files with more than 24 bits. New audio has no format of its own, so it doesn't count.
        // A sample stored as silence loses everything, so it only counts as that
        sampleFormats: bank.samples.filter((s) => {
            const rawData = s.getRawData();
            const format = rawData && AudioFiles.getFormat(rawData);
            return (
                format !== undefined &&
                format !== "vorbis" &&
                format !== "other" &&
                BYTES_PER_POINT[format] > 3 &&
                !silent.has(s)
            );
        }).length,
        silentSamples: silent.size
    };
    const lost = new Array<Modulator>();
    const writesDMOD = sf2NeedsDefaultModulators(bank);
    if (writesDMOD) {
        const defaults = bank.defaultModulators;
        const changes = roundTripChanges(
            defaults,
            // What the reader keeps
            restoredDefaults(defaults.filter((m) => sf2KeepsModulator(m)))
                .modulators
        );
        losses.defaultModulators = changes.lost.length;
        losses.addedModulators += changes.added;
        lost.push(...changes.lost);
    }
    const presetCount = bank.presets.length;
    for (const [i, element] of [
        ...bank.presets,
        ...bank.instruments
    ].entries()) {
        for (const zone of [element.globalZone, ...element.zones]) {
            for (const g of zone.generators) {
                if (g.type === GeneratorTypes.sampleModes) {
                    // 4 is written as a forward loop, other values outside 0 to 3 as 0
                    if (g.value === 4) losses.alternatingLoops++;
                    else if (g.value < 0 || g.value > 3) losses.generators++;
                } else if (!sf2KeepsGenerator(g.type)) losses.generators++;
            }
            // Without DMOD the reader gives an instrument zone with CC 71 to Q the resonance twin again
            const restored =
                !writesDMOD &&
                i >= presetCount &&
                hasResonanceModulator(
                    zone.modulators.filter((m) => sf2KeepsModulator(m))
                )
                    ? [resonanceTwin()]
                    : [];
            const changes = roundTripChanges(
                zone.modulators,
                restored,
                i < presetCount
            );
            losses.modulators += changes.lost.length;
            losses.addedModulators += changes.added;
            lost.push(...changes.lost);
        }
    }
    // SF2 stores no curves. The only ones that come back are those of the default modulators the reader restores
    const lostSet = new Set(lost);
    const kept = new Set<CustomCurve>();
    for (const m of bank.defaultModulators) {
        if (lostSet.has(m)) continue;
        for (const curve of [m.primarySource.curve, m.secondarySource.curve])
            if (curve instanceof CustomCurve) kept.add(curve);
    }
    losses.customCurves = bank.customCurves.filter(
        (curve) => !kept.has(curve)
    ).length;
    // An SF2 file stores one bank number, which reads back as the bank MSB
    losses.bankNumbers = bank.presets.filter((p) => {
        const read = p.isGMGSDrum ? 0 : getSF2BankNumber(p);
        return read !== p.bankMSB || p.bankLSB !== 0;
    }).length;
    return losses;
}

/**
 * Updates SF2 bank to SFe format as the spec describes.
 * The zone modulators to initialFilterQ stay as they are, they lower the level with the resonance as in SF2 (SFe 4.0, section 9.2).
 * @param bank The bank that was read.
 * @param hasDMOD If the file had a DMOD chunk. Its list has no CC 71 to filterQOffset, so the zones get no twin.
 * @internal
 */
export function upgradeSF2Bank(bank: BasicSoundBank, hasDMOD: boolean) {
    for (const element of [...bank.presets, ...bank.instruments]) {
        for (const zone of [element.globalZone, ...element.zones])
            fromSF2Modulators(zone.modulators);
    }
    if (hasDMOD) return;
    // Resonance (the last step): a zone with its own CC 71 to Q turns the default CC 71 to filterQOffset off.
    // That way the resonance is not doubled. Instrument zones only, a global zone covers its local zones
    for (const instrument of bank.instruments) {
        for (const zone of [instrument.globalZone, ...instrument.zones]) {
            if (hasResonanceModulator(zone.modulators))
                zone.addModulators(resonanceTwin());
        }
    }
}
