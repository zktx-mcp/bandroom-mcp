// The files one line of lyrics is sung with, read from the project's Resources/ folder for the studio's page, which
// sings it (bandroom/studio/static/singing.js). The server runs it as `node singing.mjs <job>`
// (bandroom/engine/__init__.py: singing_inputs, singing_model), the job one JSON argument with the project folder
// (`root`) and its log (`log`) as resources.mjs takes them, and `configs`: the configurations the lyrics' voice and
// vocoder give, each as [folder inside Resources/, file name], by the role Python gives them (bandroom/core/singing.py).
// The folders come from the lyrics as the song keeps them, never from a request.
//
// Two jobs:
// - inputs (no `model`): each configuration with what it names that a model is given: its models, by SHA-256 and size;
//   its phoneme and language tables (JSON objects); its speakers, each the `.emb` file of a name in its `speakers`
//   list, as little-endian float32 numbers. One JSON object to stdout.
// - a model (`model`: {config, key} and `sha256`): the bytes of the model the configuration of that role names under
//   that key, as they were when the inputs were read: the bytes are written to stdout only when their SHA-256 is the
//   one given; otherwise the exit status is CHANGED, with one JSON object saying why ({problem}).
//
// The rules of resources.mjs hold for every file: only what is inside Resources/ is read, no link is followed, each
// path is taken one part at a time (`reach`), and the folder must hold the log the server opened before anything is
// read and again before anything is told (REPLACED otherwise). This file reads and parses only; what is sung, and with
// which numbers, is decided in Python.

import { createHash } from "node:crypto";
import { closeSync, constants, openSync, readSync } from "node:fs";
import { join } from "node:path";
import { REPLACED, parseConfig, parseTable, problem, reach, readBytes, resourcesOf, sameProject, standing } from "./resources.mjs";

// What a configuration names, by its file name: the keys that name a model, those that name a JSON table, and the key
// of its list of speakers (each a name whose `.emb` file is in the configuration's own folder).
const NAMED = new Map([
  ["dsconfig.yaml", { models: ["acoustic", "linguistic", "variance"], tables: ["phonemes", "languages"], speakers: "speakers" }],
  ["vocoder.yaml", { models: ["model"], tables: [], speakers: null }],
]);
const SPEAKER = ".emb";
const CHANGED = 4; // the exit status when a model is not there as it was read, or its bytes are not the ones asked for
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

function inputs(job, root) {
  const configs = {};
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
  return { configs };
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

const job = JSON.parse(process.argv[2]);
const root = resourcesOf(job);
if (!sameProject(job.log)) process.exit(REPLACED);
const read = job.model ? model(job, root) : { text: JSON.stringify(inputs(job, root)) };
if (!sameProject(job.log)) process.exit(REPLACED);
if (read.problem) {
  process.stdout.write(JSON.stringify({ problem: read.problem }));
  process.exitCode = CHANGED;
} else process.stdout.write(read.bytes ?? read.text);
