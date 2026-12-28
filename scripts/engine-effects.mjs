// Writes bandroom/export/engine_effects.py: what the vendored spessasynth_core takes for the effects whose settings
// depend on their type (the GS insertion effect, and the XG reverb, chorus, variation and insertion effects), and which
// generators of a sound an NRPN moves. Run it from anywhere after the vendored engine file changes;
// tests/test_effects.py fails while the two disagree.
//   node scripts/engine-effects.mjs
//
// It reads the vendored file only, writes that one module, and takes from the engine:
// - each type a block has, with each parameter's default and the lowest and highest value it keeps. The XG blocks are
//   asked by setting each parameter below and above and reading what they keep; the GS insertion block keeps what it is
//   sent whether its effect takes it or not, so its effects' own limits are read;
// - each message's address and how many data bytes it has, from the engine's own encoders (MIDIUtils), so no address is
//   typed by hand. The encoders are asked at 1 and at 200, as one of them has another address for a value past 127.
// None of these are the engine's public interface. A shape this does not know stops it, and nothing is written.
// What a parameter means is not here: bandroom/export/effect_types.py says it in Bandroom's words.
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { register } from "node:module";

const root = new URL("../", import.meta.url);
const studio = new URL("bandroom/studio/", root);
const imports = JSON.parse(readFileSync(new URL("static/vendor/imports.json", studio), "utf8"));
const files = Object.fromEntries(Object.entries(imports).map(([name, path]) => [name, new URL(path.replace(/^\//, ""), studio).href]));
register("data:text/javascript," + encodeURIComponent(`const files = ${JSON.stringify(files)};
export function resolve(name, context, next) { return next(files[name] ?? name, context); }`), import.meta.url);
const {
  GeneratorTypes, MIDIUtils, SpessaSynthProcessor,
  DefaultGSInsertion, DefaultXGReverb, DefaultXGChorus, DefaultXGVariation, DefaultXGInsertion,
} = await import("spessasynth_core");

const RATE = 48_000;
const BLOCK = 128;
const TOP = 16_383; // the highest value two data bytes carry

function known(condition, what) {
  if (!condition) throw new Error(`The engine is not the one this reads: ${what}. Nothing was written.`);
}

const code = (type) => type.toString(16).padStart(4, "0");
const byCode = (types) => Object.fromEntries([...types].sort(([a], [b]) => a - b).map(([type, row]) => [code(type), row]));

// --- types ---

function gsTypes() {
  const { effectMap } = new DefaultGSInsertion(RATE, BLOCK);
  known(effectMap instanceof Map && effectMap.size > 1, "the GS insertion block's effects");
  return byCode([...effectMap].map(([type, effect]) => {
    const defaults = Array.from(effect.defaults ?? []);
    const { limits, minimums } = effect;
    known(defaults.length === 20 && limits && minimums, `GS insertion effect ${code(type)}`);
    return [type, { defaults, low: defaults.map((_, i) => minimums[i] ?? 0), high: defaults.map((_, i) => limits[i] ?? 127) }];
  }));
}

function xgTypes(Block) {
  const block = new Block(RATE, BLOCK);
  known(block.effects instanceof Map && block.effects.size > 1, `the effects of ${Block.name}`);
  const load = (type) => { block.reset(); block.setType(type); };
  const kept = () => Array.from(block.getSnapshot().params);
  return byCode([...block.effects.keys()].map((type) => {
    load(type);
    const defaults = kept();
    known(defaults.length === 16, `XG effect ${code(type)}`);
    const reach = (value) => defaults.map((_, i) => {
      load(type);
      block.setParameter(i, value);
      return kept()[i];
    });
    return [type, { defaults, low: reach(0), high: reach(TOP) }];
  }));
}

// --- messages ---

// A message's address and data bytes, from its bytes: XG 43 10 4C a1 a2 a3 data F7, GS 41 10 42 12 a1 a2 a3 data checksum F7.
function read(message) {
  const bytes = Array.from(message.data);
  known(bytes.at(-1) === 0xf7, "how an encoder ends its message");
  if (bytes[0] === 0x43 && bytes[2] === 0x4c) return { address: bytes.slice(3, 6), data: bytes.slice(6, -1) };
  known(bytes[0] === 0x41 && bytes[2] === 0x42 && bytes[3] === 0x12, "an encoder's message");
  return { address: bytes.slice(4, 7), data: bytes.slice(7, -2) };
}

// [address, data byte count] of the message for `value`, checked to carry it whole, the high seven bits first; null when
// the encoder has no form for it.
function form(message, value) {
  const { address, data } = read(message);
  const carried = data.length === 1 ? data[0] : data.length === 2 ? (data[0] << 7) | data[1] : undefined;
  return carried === value && data.every((byte) => byte < 128) ? [address, data.length] : null;
}

function messages(encode, parameters, fields) {
  const type = read(encode("type", 0x0108));
  known(type.data.length === 2 && type.data[0] === 1 && type.data[1] === 8, "how a type is sent");
  const slots = Array.from({ length: parameters }, (_, i) => {
    const small = form(encode(i, 1), 1);
    known(small, `parameter ${i + 1}`);
    const large = form(encode(i, 200), 200);
    return [small, large];
  });
  return {
    type: type.address,
    fields: Object.fromEntries(fields.map(([name, value, carried]) => {
      const { address, data } = read(encode(name, value));
      known(data.length === 1 && data[0] === carried, `the field ${name}`);
      return [name, address];
    })),
    slots,
  };
}

// --- generators ---

// The generators a SoundFont generator NRPN (120, the generator's number) moves, by number: the engine's name and how far
// one step of the data entry moves it, in the generator's own unit. Each is sent one step above the middle to a
// synthesizer and read back from what its first part holds.
function generators() {
  const synth = new SpessaSynthProcessor(RATE);
  const names = Object.fromEntries(Object.entries(GeneratorTypes).map(([name, number]) => [number, name]));
  const moved = {};
  for (let number = 0; number < 100; number++) {
    for (const [control, value] of [[99, 120], [98, number], [38, 1], [6, 64]]) synth.processMessage([0xb0, control, value], 0);
    const step = synth.getSnapshot().midiChannels[0].generators.offsets[number];
    if (step) moved[number] = [names[number], step];
  }
  known(Object.keys(moved).length > 1 && Object.values(moved).every(([name, step]) => name && step > 0), "what a generator NRPN does");
  return moved;
}

const plain = (...names) => names.map((name) => [name, 5, 5]);
const out = {
  ENGINE_SHA256: createHash("sha256").update(readFileSync(new URL(files.spessasynth_core))).digest("hex"),
  TYPES: {
    gs_insertion: gsTypes(), xg_reverb: xgTypes(DefaultXGReverb), xg_chorus: xgTypes(DefaultXGChorus),
    xg_variation: xgTypes(DefaultXGVariation), xg_insertion: xgTypes(DefaultXGInsertion),
  },
  MESSAGES: {
    gs_insertion: messages((p, v) => MIDIUtils.setGSInsertionParameter(0, p, v), 20, [
      ...plain("sendLevelToReverb", "sendLevelToChorus", "sendLevelToDelay", "controlSource1", "controlDepth1", "controlSource2", "controlDepth2"),
      ["sendEQSwitch", true, 1]]),
    xg_reverb: messages((p, v) => MIDIUtils.setXGReverbParameter(0, p, v), 16, plain("return", "pan")),
    xg_chorus: messages((p, v) => MIDIUtils.setXGChorusParameter(0, p, v), 16, plain("return", "pan", "sendToReverb")),
    xg_variation: messages((p, v) => MIDIUtils.setXGVariationParameter(0, p, v), 16, [
      ...plain("return", "pan", "sendToReverb", "sendToChorus", "partNumber"), ["connection", "system", 1]]),
    ...Object.fromEntries([0, 1, 2, 3].map((n) => [
      `xg_insertion${n + 1}`, messages((p, v) => MIDIUtils.setXGInsertionParameter(0, n, p, v), 16, plain("partNumber"))])),
  },
  GENERATORS: generators(),
};
// one insertion block's messages are another's but for the block's number, the second address byte
known([0, 1, 2, 3].every((n) => out.MESSAGES[`xg_insertion${n + 1}`].type[1] === n), "how an insertion block is addressed");

// JSON's numbers, strings, lists and objects are Python's too; only its null has another name. No string here holds it.
const python = (value) => JSON.stringify(value).replaceAll("null", "None").replaceAll(",", ", ").replaceAll(":", ": ");
const table = (rows) => `{\n${Object.entries(rows).map(([name, row]) => `    ${JSON.stringify(name)}: ${python(row)},`).join("\n")}\n}`;
const types = `{\n${Object.entries(out.TYPES).map(([block, rows]) =>
  `    ${JSON.stringify(block)}: {\n${Object.entries(rows).map(([type, row]) => `        ${JSON.stringify(type)}: ${python(row)},`).join("\n")}\n    },`).join("\n")}\n}`;

writeFileSync(new URL("bandroom/export/engine_effects.py", root), `"""What the vendored synthesizer engine takes for the effects whose settings depend on their type, and which generators
of a sound an NRPN moves.

Written by scripts/engine-effects.mjs from the vendored spessasynth_core; do not edit it. effect_types.py gives the
effects' numbers their names and meanings, and core/lookup.py the generators.
"""

# The engine file this was read from.
ENGINE_SHA256 = "${out.ENGINE_SHA256}"

# Each block's types, by their two bytes in hexadecimal: each parameter's default, and the lowest and highest value the
# block keeps. A parameter whose three are the same is fixed: the block keeps nothing it is sent.
TYPES = ${types}

# Each block's messages: the address its type is sent to, each common field's (by the engine's name), and for each
# parameter [address, data bytes] for a value up to 127, and for one past it where there is such a form (else None).
MESSAGES = ${table(out.MESSAGES)}

# The generators a SoundFont generator NRPN moves, by the generator's number: the engine's name for it, and how far one
# step of the fourteen-bit data entry moves it, in the generator's own unit.
GENERATORS = {
${Object.entries(out.GENERATORS).map(([number, row]) => `    ${number}: ${python(row)},`).join("\n")}
}
`);
console.log(`bandroom/export/engine_effects.py: ${Object.entries(out.TYPES).map(([block, rows]) => `${block} ${Object.keys(rows).length} types`).join(", ")}, ${Object.keys(out.GENERATORS).length} generators`);
