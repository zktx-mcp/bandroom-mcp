// What the project's Resources/ folder holds, as read from its files: each voicebank and vocoder configuration found
// there, with the files it names, for Python to judge (bandroom/core/resources.py), or, by the same walk, each file named
// as a soundfont (bandroom/soundfont.py, soundfont_folder). The host runs it in its own process (src/host.mts
// `resources`; bandroom/engine/__init__.py, observe_resources), the job with the project folder (`root`) and, for the
// soundfonts, the suffixes their names end in (`suffixes`); for singing, the folders a lyrics names (`requested`; or one
// `voice`, to be told its type alone) and, by a configuration's file, what the singing engine takes it to hold where a
// key is left out (`defaults`; none without an engine). It gives one JSON object. The files a track is sung with are read by the singing
// engine itself (engine/vocal/Files.cs). Python checks that the folder still holds its project before and after.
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
const YAML = createRequire(import.meta.url)("../studio/static/vendor/yaml/dist/index.js");

// The configurations, by the file names the format gives them (OpenUtau's DiffSinger singer has dsconfig.yaml, and a
// vocoder has vocoder.yaml), each with the keys in it that name a file to observe.
const CONFIGS = new Map([["dsconfig.yaml", ["acoustic", "languages"]], ["vocoder.yaml", ["model"]]]);
const LANGUAGES = "languages"; // the file it names is a JSON object whose keys are the language ids
const CHARACTER = "character.txt"; // OpenUtau finds a voicebank, of any type, by it

// The Resources/ folder of a job's project.
const resourcesOf = (job) => join(job.root, "Resources");

// A failure to look at or read something: whether it is not there, a link (O_NOFOLLOW) or anything else.
function problem(error) {
  if (error.code === "ENOENT") return "missing";
  if (error.code === "ELOOP") return "link";
  return "unreadable";
}

// A file's bytes, read without following a link in its place.
function readBytes(path) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    return readFileSync(fd);
  } finally {
    closeSync(fd);
  }
}

// How Resources/ (`root`) itself stands: "folder", "link", "not_folder" or why it could not be looked at.
function standing(root) {
  try {
    const stat = lstatSync(root);
    return stat.isSymbolicLink() ? "link" : stat.isDirectory() ? "folder" : "not_folder";
  } catch (error) {
    return problem(error);
  }
}

// Where `path` leads in Resources/ (`root`) from `folder` (the parts of a folder already looked at), and how it stands
// there as a `kind` ("file" or "folder"): {state} with the state "file" or "folder" and the `parts` reached, or why not.
function reach(root, folder, path, kind) {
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
const isMapping = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

// A file read and parsed as a mapping (`parse`: YAML.parse for a configuration, JSON.parse for a table one names):
// {content}, or {problem}: why it could not be read, or "invalid" (not of that kind, more than one YAML document, more
// aliases than the reader expands, or not a mapping).
function parsedFile(path, parse) {
  let bytes, content;
  try {
    bytes = readBytes(path);
  } catch (error) {
    return { problem: problem(error) };
  }
  try {
    content = parse(bytes.toString("utf8"));
  } catch {
    return { problem: "invalid" };
  }
  return isMapping(content) ? { content } : { problem: "invalid" };
}

// What OpenUtau takes a voicebank's type from: what its character.yaml says it is (`singer_type`), and whether an
// enuconfig.yaml is there (an Enunu voice's, where no type is said); with the character.yaml's `subbanks` as written, or
// why it could not be read (`yaml_problem`).
function typed(root, folder) {
  const told = { enuconfig: reach(root, folder, "enuconfig.yaml", "file").state === "file" };
  const found = reach(root, folder, "character.yaml", "file");
  const parsed = found.state === "missing" ? { content: {} }
    : found.state === "file" ? parsedFile(join(root, ...found.parts), YAML.parse) : { problem: found.state };
  if (parsed.problem) return { ...told, yaml_problem: parsed.problem };
  const { singer_type: type, subbanks } = parsed.content;
  return { ...told, ...(typeof type === "string" && { singer_type: type }), subbanks };
}

/** What the type of the voicebank in the folder `job.voice` of the project folder `job.root`'s Resources/ is taken from,
 * for Python to judge (bandroom/core/resources.py), or null when no voicebank is there. */
export function voice(job) {
  const root = resourcesOf(job);
  if (standing(root) !== "folder") return null;
  const { state, parts } = reach(root, [], job.voice, "folder");
  if (state !== "folder" || reach(root, parts, CHARACTER, "file").state !== "file") return null;
  const { subbanks, ...told } = typed(root, parts);
  return { ...told, dsconfig: reach(root, parts, "dsconfig.yaml", "file").state === "file" };
}

// One walk of Resources/ (`root`), in name order, links never followed, for one of two readers. For singing (`read`): each
// configuration found, as `read.config` reads it, and each folder that holds a character.txt, as `read.bank` reads it.
// For the soundfonts (`suffixes`, those Python's core/sounds.py gives): each file or link whose name ends in one of them,
// in any case ({path, state}: "file" or "link"). For both, each folder or link not looked into, with why.
function walked(root, { read, suffixes }) {
  const configs = [];
  const banks = [];
  const soundfonts = [];
  const unexamined = [];
  const isSoundfont = (name) => suffixes?.some((suffix) => name.toLowerCase().endsWith(suffix));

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
      if (isSoundfont(entry.name) && (entry.isFile() || entry.isSymbolicLink())) {
        soundfonts.push({ path: at, state: entry.isFile() ? "file" : "link" });
      }
      if (read && entry.name === CHARACTER) banks.push(read.bank(folder, entry.isSymbolicLink() ? "link" : entry.isFile() ? "file" : "not_file"));
      if (entry.isSymbolicLink()) {
        if (CONFIGS.has(entry.name)) configs.push({ path, file: entry.name, problem: "link" });
        else if (entry.name !== CHARACTER) unexamined.push([at, "link"]);
        continue;
      }
      if (read && CONFIGS.has(entry.name)) configs.push(entry.isFile() ? read.config(folder, entry.name) : { path, file: entry.name, problem: "not_file" });
      if (entry.isDirectory()) walk([...folder, entry.name]);
    }
  }

  walk([]);
  return { configs, banks, soundfonts, unexamined };
}

/** The soundfonts in the project folder `job.root`'s Resources/: how Resources/ itself stands, every file or link
 * whose name ends in one of `job.suffixes` ({path, state}) and every folder or link not looked into, for Python to judge
 * (bandroom/soundfont.py). Nothing is read of the files. */
export function soundfonts(job) {
  const root = resourcesOf(job);
  const resources = standing(root);
  if (resources !== "folder") return { resources, soundfonts: [], unexamined: [] };
  const { soundfonts: found, unexamined } = walked(root, { suffixes: job.suffixes });
  return { resources, soundfonts: found, unexamined };
}

/** What the project folder `job.root`'s Resources/ holds for singing (the header says what), for Python to judge
 * (bandroom/core/resources.py). */
export function observe(job) {
  const root = resourcesOf(job);

  function config(folder, file) {
    const out = { path: folder.join("/"), file };
    const parsed = parsedFile(join(root, ...folder, file), YAML.parse);
    if (parsed.problem) return { ...out, problem: parsed.problem };
    const { content } = parsed;
    const files = {};
    for (const key of CONFIGS.get(file)) {
      const name = key in content ? content[key] : job.defaults[file]?.[key]; // left out, the one the engine takes it to name
      if (typeof name !== "string") continue;
      const found = reach(root, folder, name, "file");
      files[key] = found.state;
      if (key !== LANGUAGES || found.state !== "file") continue;
      const languages = parsedFile(join(root, ...found.parts), JSON.parse);
      if (languages.problem) files[key] = languages.problem;
      else out.language_ids = Object.keys(languages.content);
    }
    return { ...out, content, files };
  }

  // What OpenUtau reads of a voicebank before its sounds: how its character.txt stands, what its type is taken from
  // (`typed`), and its voice colors: those of its character.yaml's subbanks (`colors`, "" for one it leaves unnamed), each
  // with the suffix of its first subbank (`suffixes`), and those of its prefix maps (`map_colors`), which it reads of a
  // Classic voice without subbanks; or why the character.yaml could not be read.
  function bank(folder, character) {
    const { subbanks, ...told } = typed(root, folder);
    const named = Array.isArray(subbanks) ? subbanks.map((bank) => [String(bank?.color ?? ""), String(bank?.suffix ?? "")]) : [];
    return {
      path: folder.join("/"), character, ...told, colors: ordered(named.map(([color]) => color)),
      suffixes: Object.fromEntries(named.reverse()), map_colors: ordered(mapped(folder)), // the first of a color stands
    };
  }

  // The colors of a voicebank's prefix maps that map a tone: "" for prefix.map, and its name for each prefix/<name>.map.
  function mapped(folder) {
    const maps = (path) => {
      const found = reach(root, folder, path, "file");
      if (found.state !== "file") return false;
      try {
        return readBytes(join(root, ...found.parts)).toString("latin1").split(/\r?\n/).some((line) => line.split("\t").length === 3);
      } catch {
        return false;
      }
    };
    const colors = maps("prefix.map") ? [""] : [];
    const inside = reach(root, folder, "prefix", "folder");
    if (inside.state !== "folder") return colors;
    let names = [];
    try {
      names = readdirSync(join(root, ...inside.parts));
    } catch {
      // not listed: OpenUtau could not list it either
    }
    return [...colors, ...names.filter((name) => name.endsWith(".map") && maps(`prefix/${name}`)).map((name) => name.slice(0, -4))];
  }

  // Each color once, in the order OpenUtau puts them: its first is the one a track sings with when it names none.
  const ordered = (colors) => [...new Set(colors)].sort((a, b) => a.localeCompare(b, "en"));

  const resources = standing(root);
  const requested = {};
  let configs = [];
  let banks = [];
  let unexamined = [];
  if (resources === "folder") {
    ({ configs, banks, unexamined } = walked(root, { read: { config, bank } }));
    for (const path of job.requested) requested[path] = reach(root, [], path, "folder").state;
  }
  return { resources, unexamined, configs, banks, requested };
}
