// The files one line of lyrics is sung with, read from the project's Resources/ folder for the studio's page, which
// sings it (bandroom/studio/static/singing.js). The host runs it in its own process (src/host.ts `singing`;
// bandroom/engine/__init__.py: singing_inputs, singing_model), the job with the project folder (`root`) as
// resources.mjs takes it, and `configs`: the configurations the lyrics' voice and vocoder give, each as [folder inside
// Resources/, file name], by the role Python gives them (bandroom/core/singing.py). The folders and files come from
// the lyrics as the song keeps them, never from a request. Python checks that the folder still holds its project
// before and after (bandroom/engine/__init__.py `_project_read`).
//
// Two jobs:
// - inputs (no `model`): each configuration with what it names that a model is given: its models, by SHA-256 and size;
//   its phoneme and language tables (JSON objects); its speakers, each the `.emb` file of a name in its `speakers`
//   list, as little-endian float32 numbers. With them, each of `dictionaries` ({language: [folder, file]}: a
//   voicebank's phoneme dictionary, a YAML mapping whose `entries` are {grapheme, phonemes} and whose `symbols` are
//   {symbol, type}), as {path, file, sha256, entries: {grapheme: [phoneme]}, symbols: {symbol: type}}, the first entry
//   of a grapheme kept; and each of `lexicons` ({language: path inside Resources/}: a pronunciation lexicon the lyrics
//   name, plain text in the common lexicon format: one word and its units per line, separated by white space, a
//   word's further pronunciations written `word(2)`, and `#` beginning a comment), as {path, sha256, entries: {word:
//   [unit]}}: of the words `words` gives for that language only, each word's first pronunciation as written. Either is
//   {path, problem} when it cannot be read. One JSON object to stdout.
// - a model (`model`: {config, key} and `sha256`): the bytes of the model the configuration of that role names under
//   that key, as they were when the inputs were read: the bytes, only when their SHA-256 is the one given; otherwise
//   one JSON object saying why ({problem}).
//
// The rules of resources.mjs hold for every file: only what is inside Resources/ is read, no link is followed, and
// each path is taken one part at a time (`reach`). This file reads and parses only; what is sung, and with which
// numbers, is decided in Python.

import { createHash } from "node:crypto";
import { closeSync, constants, openSync, readSync } from "node:fs";
import { join } from "node:path";
import { isMapping, parseConfig, parseTable, problem, reach, readBytes, resourcesOf, standing } from "./resources.mjs";

// What a configuration names, by its file name: the keys that name a model, those that name a JSON table, and the key
// of its list of speakers (each a name whose `.emb` file is in the configuration's own folder).
const NAMED = new Map([
  ["dsconfig.yaml", { models: ["acoustic", "linguistic", "variance", "dur", "pitch"], tables: ["phonemes", "languages"], speakers: "speakers" }],
  ["vocoder.yaml", { models: ["model"], tables: [], speakers: null }],
]);
const SPEAKER = ".emb";
const CHUNK = 1 << 20;

const sha256 = (bytes) => createHash("sha256").update(bytes).digest("hex");

// A model's SHA-256 and size, read in pieces, so a large one is not held whole.
function digest(path) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    const hash = createHash("sha256");
    const buffer = Buffer.allocUnsafe(CHUNK);
    let size = 0;
    for (let n; (n = readSync(fd, buffer, 0, CHUNK, null)) > 0; size += n) hash.update(buffer.subarray(0, n));
    return { sha256: hash.digest("hex"), size };
  } finally {
    closeSync(fd);
  }
}

// A configuration of a role: [folder, file] as the job gives it, read as a mapping, with the parts of its folder.
function configuration(root, [folder, file]) {
  const out = { path: folder, file };
  const at = reach(root, [], folder, "folder");
  if (at.state !== "folder") return { ...out, problem: at.state };
  const found = reach(root, at.parts, file, "file");
  if (found.state !== "file") return { ...out, problem: found.state };
  const parsed = parseConfig(join(root, ...found.parts)); // as resources.mjs finds it
  if (parsed.problem) return { ...out, problem: parsed.problem };
  return { ...out, sha256: sha256(parsed.bytes), content: parsed.content, parts: at.parts };
}

// A file a configuration names (`name`, from its folder), read by `take` from its path: what `take` gives, with the
// file's path inside Resources/, or why it could not be (`take` gives {problem}, or throws).
function named(root, config, name, take) {
  const found = reach(root, config.parts, name, "file");
  if (found.state !== "file") return { name, problem: found.state };
  const path = join(root, ...found.parts);
  try {
    const taken = take(path);
    return taken.problem ? { name, problem: taken.problem } : { path: found.parts.join("/"), ...taken };
  } catch (error) {
    return { name, problem: error.invalid ? "invalid" : problem(error) };
  }
}

function table(path) {
  const parsed = parseTable(path); // as resources.mjs reads the language table
  return parsed.problem ? parsed : { sha256: sha256(parsed.bytes), table: parsed.table };
}

function speaker(path) {
  const bytes = readBytes(path);
  if (bytes.length % 4) throw Object.assign(new Error("not float32 numbers"), { invalid: true });
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
  return { sha256: sha256(bytes), vector: Array.from({ length: bytes.length / 4 }, (_, i) => view.getFloat32(i * 4, true)) };
}

// What a configuration names, by key.
function files(root, config) {
  const { models, tables, speakers } = NAMED.get(config.file);
  const { content } = config;
  const out = {};
  for (const key of models) if (typeof content[key] === "string") out[key] = named(root, config, content[key], digest);
  for (const key of tables) if (typeof content[key] === "string") out[key] = named(root, config, content[key], table);
  if (speakers && speakers in content) {
    const list = content[speakers];
    out[speakers] = Array.isArray(list) && list.every((name) => typeof name === "string")
      ? list.map((name) => named(root, config, `${name}${SPEAKER}`, speaker))
      : { problem: "invalid" };
  }
  return out;
}

const isText = (value) => typeof value === "string";
const invalid = () => Object.assign(new Error("invalid"), { invalid: true });

// A phoneme dictionary as read: its entries by grapheme (the first of each) and its symbols' types; invalid when its
// entries or symbols are not lists of what they hold.
function dictionary(root, [folder, file]) {
  const out = { path: folder, file };
  const config = configuration(root, [folder, file]);
  if (config.problem) return { ...out, problem: config.problem };
  const { entries, symbols } = config.content;
  try {
    if (!Array.isArray(entries) || !Array.isArray(symbols)) throw invalid();
    const graphemes = {};
    for (const entry of entries) {
      if (!isMapping(entry) || !isText(entry.grapheme) || !Array.isArray(entry.phonemes) || !entry.phonemes.every(isText)) throw invalid();
      if (!Object.hasOwn(graphemes, entry.grapheme)) graphemes[entry.grapheme] = entry.phonemes;
    }
    const types = {};
    for (const symbol of symbols) {
      if (!isMapping(symbol) || !isText(symbol.symbol) || !isText(symbol.type)) throw invalid();
      if (!Object.hasOwn(types, symbol.symbol)) types[symbol.symbol] = symbol.type;
    }
    return { ...out, sha256: config.sha256, entries: graphemes, symbols: types };
  } catch (error) {
    return { ...out, problem: error.invalid ? "invalid" : problem(error) };
  }
}

const COMMENT = "#";
const FURTHER = /\(\d+\)$/; // a word's further pronunciation: word(2)

// The first pronunciation of each word of `words` a lexicon in the common format gives.
function lexicon(root, path, words) {
  const out = { path };
  const found = reach(root, [], path, "file");
  if (found.state !== "file") return { ...out, problem: found.state };
  let bytes;
  try {
    bytes = readBytes(join(root, ...found.parts));
  } catch (error) {
    return { ...out, problem: problem(error) };
  }
  const wanted = new Set(words);
  const entries = {};
  for (const line of bytes.toString("utf8").split(/\r\n|\r|\n/)) {
    const tokens = line.trim().split(/\s+/);
    const comment = tokens.findIndex((token) => token.startsWith(COMMENT));
    if (comment !== -1) tokens.length = comment;
    if (tokens.length < 2 || FURTHER.test(tokens[0])) continue;
    const [word, ...units] = tokens;
    if (wanted.has(word) && !Object.hasOwn(entries, word)) entries[word] = units;
  }
  return { ...out, sha256: sha256(bytes), entries };
}

function inputs(job, root) {
  const configs = {};
  const dictionaries = {};
  const lexicons = {};
  const resources = standing(root);
  for (const [role, where] of Object.entries(job.configs)) {
    if (resources !== "folder") {
      configs[role] = { path: where[0], file: where[1], problem: resources };
      continue;
    }
    const config = configuration(root, where);
    if (config.problem) {
      configs[role] = config;
      continue;
    }
    const { parts, ...told } = config;
    configs[role] = { ...told, files: files(root, config) };
  }
  for (const [language, where] of Object.entries(job.dictionaries ?? {})) {
    dictionaries[language] = resources === "folder" ? dictionary(root, where) : { path: where[0], file: where[1], problem: resources };
  }
  for (const [language, path] of Object.entries(job.lexicons ?? {})) {
    lexicons[language] = resources === "folder" ? lexicon(root, path, job.words?.[language] ?? []) : { path, problem: resources };
  }
  return { configs, dictionaries, lexicons };
}

// The bytes of one model ({bytes}), or why they are not the ones asked for ({problem}).
function model(job, root) {
  const { config: role, key } = job.model;
  const where = job.configs[role];
  if (!where || !NAMED.get(where[1])?.models.includes(key)) throw new Error(`no model ${role}.${key}`);
  const resources = standing(root);
  if (resources !== "folder") return { problem: resources };
  const config = configuration(root, where);
  if (config.problem) return { problem: config.problem };
  if (typeof config.content[key] !== "string") return { problem: "missing" };
  const found = reach(root, config.parts, config.content[key], "file");
  if (found.state !== "file") return { problem: found.state };
  let bytes;
  try {
    bytes = readBytes(join(root, ...found.parts));
  } catch (error) {
    return { problem: problem(error) };
  }
  return sha256(bytes) === job.sha256 ? { bytes } : { problem: "changed" };
}

/** One job of this reader on the project folder `job.root`: the inputs, as one JSON object; or a model's bytes, or
 * {problem} when they are not the ones asked for. */
export function read(job) {
  const root = resourcesOf(job);
  if (!job.model) return inputs(job, root);
  const found = model(job, root);
  return found.problem ? { problem: found.problem } : found.bytes;
}
