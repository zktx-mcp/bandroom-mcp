// What the project's Resources/ folder holds, as read from its files: each voicebank and vocoder configuration found
// there, with the files it names, for Python to judge (bandroom/core/resources.py), and, by the same walk, each file
// named as a soundfont (bandroom/soundfont.py). The host runs it in its own process (src/host.ts `resources`;
// bandroom/engine/__init__.py, observe_resources and resource_walk), the job with the project folder (`root`) and the
// folders a lyrics names (`requested`). It gives one JSON object. The reader of one line's files for singing
// (singing.mjs) takes the same job fields and the same rules from here. Python checks that the folder still holds its
// project before and after (bandroom/engine/__init__.py `_project_read`).
//
// Why this is outside Python: the configurations are YAML, Bandroom's Python has no YAML reader, and the reader
// adopted for them is the Node package `yaml`, vendored and used by the server only
// (bandroom/studio/static/vendor/README.md). This file only finds, reads and parses. What a configuration declares
// and what agrees with what is decided in Python.
//
// The boundary: only what is inside Resources/ is read, and no link is followed: not Resources/ itself, not a folder
// on the way, not a configuration, not a file a configuration names. A link is reported where it is ("link") and what
// it leads to is not examined. A folder that cannot be listed is reported the same way ("unreadable"). Neither is
// reported as missing. Every path, whether a configuration names it or a lyrics does, is taken one part at a time by
// `reach`: each part is looked at before the next, so a part that is a link, missing or not a folder is what is told,
// and ".." goes back only to a folder already looked at. A path that is absolute or leaves Resources/ is not looked at
// ("outside").

import { closeSync, constants, lstatSync, openSync, readdirSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

// yaml ships CommonJS: the package.json beside it says so, in a package whose files are otherwise ES modules.
export const YAML = createRequire(import.meta.url)("../studio/static/vendor/yaml/dist/index.js");

// The configurations, by the file names the format gives them (OpenUtau's DiffSinger singer has dsconfig.yaml, and a
// vocoder has vocoder.yaml), each with the keys in it that name a file to observe.
const CONFIGS = new Map([["dsconfig.yaml", ["acoustic", "languages"]], ["vocoder.yaml", ["model"]]]);
const LANGUAGES = "languages"; // the file it names is a JSON object whose keys are the language ids

// The Resources/ folder of a job's project.
export const resourcesOf = (job) => join(job.root, "Resources");

// A failure to look at or read something: whether it is not there, a link (O_NOFOLLOW) or anything else.
export function problem(error) {
  if (error.code === "ENOENT") return "missing";
  if (error.code === "ELOOP") return "link";
  return "unreadable";
}

// A file's bytes, read without following a link in its place.
export function readBytes(path) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    return readFileSync(fd);
  } finally {
    closeSync(fd);
  }
}

// How Resources/ (`root`) itself stands: "folder", "link", "not_folder" or why it could not be looked at.
export function standing(root) {
  try {
    const stat = lstatSync(root);
    return stat.isSymbolicLink() ? "link" : stat.isDirectory() ? "folder" : "not_folder";
  } catch (error) {
    return problem(error);
  }
}

// Where `path` leads in Resources/ (`root`) from `folder` (the parts of a folder already looked at), and how it stands
// there as a `kind` ("file" or "folder"): {state} with the state "file" or "folder" and the `parts` reached, or why not.
export function reach(root, folder, path, kind) {
  if (path.startsWith("/")) return { state: "outside" };
  const parts = [...folder];
  let stat = null; // of where `parts` leads when looked at here; null for a folder already looked at
  for (const step of path.split("/")) {
    if (stat && !stat.isDirectory()) return { state: "not_folder" }; // any part after it, "" and "." too, needs a folder
    if (step === "" || step === ".") continue;
    if (step === "..") {
      if (parts.pop() === undefined) return { state: "outside" };
      stat = null;
      continue;
    }
    parts.push(step);
    try {
      stat = lstatSync(join(root, ...parts));
    } catch (error) {
      return { state: problem(error) };
    }
    if (stat.isSymbolicLink()) return { state: "link" };
  }
  const isFolder = stat === null || stat.isDirectory();
  if (kind === "folder") return { state: isFolder ? "folder" : "not_folder", parts };
  return { state: stat !== null && stat.isFile() ? "file" : "not_file", parts };
}

// Whether parsed YAML or JSON is a mapping (an object that is not a list).
export const isMapping = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

// A configuration file read and parsed, the one way both readers (this one and singing.mjs) take it: {bytes, content}
// (a YAML mapping), or {problem}: why it could not be read, or "invalid" (not YAML, more than one document, more
// aliases than the reader expands, or not a mapping).
export function parseConfig(path) {
  let bytes, content;
  try {
    bytes = readBytes(path);
  } catch (error) {
    return { problem: problem(error) };
  }
  try {
    content = YAML.parse(bytes.toString("utf8"));
  } catch {
    return { problem: "invalid" };
  }
  return isMapping(content) ? { bytes, content } : { problem: "invalid" };
}

// A JSON table a configuration names (phonemes, languages), the same way: {bytes, table} (a JSON object), or {problem}.
export function parseTable(path) {
  let bytes, table;
  try {
    bytes = readBytes(path);
  } catch (error) {
    return { problem: problem(error) };
  }
  try {
    table = JSON.parse(bytes.toString("utf8"));
  } catch {
    return { problem: "invalid" };
  }
  return isMapping(table) ? { bytes, table } : { problem: "invalid" };
}

const SOUNDFONT = /\.sf[23]$/i; // a soundfont's suffix, in any case (Python's core/sounds.py judges the path whole)

// One walk of Resources/ (`root`), in name order, links never followed: each configuration found, as `config` reads
// it (none read without it), each file or link whose name ends as a soundfont's does ({path, state}: "file" or
// "link"), and each folder or link not looked into, with why.
function walked(root, config) {
  const configs = [];
  const soundfonts = [];
  const unexamined = [];

  function walk(folder) {
    let entries;
    try {
      entries = readdirSync(join(root, ...folder), { withFileTypes: true });
    } catch (error) {
      unexamined.push([folder.join("/"), problem(error)]);
      return;
    }
    entries.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    const path = folder.join("/");
    for (const entry of entries) {
      const at = [...folder, entry.name].join("/");
      if (SOUNDFONT.test(entry.name) && (entry.isFile() || entry.isSymbolicLink())) {
        soundfonts.push({ path: at, state: entry.isFile() ? "file" : "link" });
      }
      if (entry.isSymbolicLink()) {
        if (CONFIGS.has(entry.name)) configs.push({ path, file: entry.name, problem: "link" });
        else unexamined.push([at, "link"]);
        continue;
      }
      if (config && CONFIGS.has(entry.name)) configs.push(entry.isFile() ? config(folder, entry.name) : { path, file: entry.name, problem: "not_file" });
      if (entry.isDirectory()) walk([...folder, entry.name]);
    }
  }

  walk([]);
  return { configs, soundfonts, unexamined };
}

/** The soundfonts in the project folder `job.root`'s Resources/: how Resources/ itself stands, every file or link
 * named as a soundfont ({path, state}) and every folder or link not looked into, for Python to judge
 * (bandroom/soundfont.py). Nothing is read of the files. */
export function soundfonts(job) {
  const root = resourcesOf(job);
  const resources = standing(root);
  if (resources !== "folder") return { resources, soundfonts: [], unexamined: [] };
  const { soundfonts: found, unexamined } = walked(root, null);
  return { resources, soundfonts: found, unexamined };
}

/** What the project folder `job.root`'s Resources/ holds for singing (the header says what), for Python to judge
 * (bandroom/core/resources.py). */
export function observe(job) {
  const root = resourcesOf(job);

  function config(folder, file) {
    const out = { path: folder.join("/"), file };
    const parsed = parseConfig(join(root, ...folder, file));
    if (parsed.problem) return { ...out, problem: parsed.problem };
    const { content } = parsed;
    const files = {};
    for (const key of CONFIGS.get(file)) {
      if (typeof content[key] !== "string") continue;
      const found = reach(root, folder, content[key], "file");
      files[key] = found.state;
      if (key !== LANGUAGES || found.state !== "file") continue;
      const languages = parseTable(join(root, ...found.parts));
      if (languages.problem) files[key] = languages.problem;
      else out.language_ids = Object.keys(languages.table);
    }
    return { ...out, content, files };
  }

  const resources = standing(root);
  const requested = {};
  let configs = [];
  let unexamined = [];
  if (resources === "folder") {
    ({ configs, unexamined } = walked(root, config));
    for (const path of job.requested) requested[path] = reach(root, [], path, "folder").state;
  }
  return { resources, unexamined, configs, requested };
}
