// What the project's Resources/ folder holds for singing, as read from its files: each voicebank and vocoder
// configuration found there, with the files it names, for Python to judge (bandroom/core/resources.py). The server
// runs it as `node resources.mjs <job>` (bandroom/engine/__init__.py, observe_resources), the job one JSON argument:
// the project folder (`root`), its event log as the server opened it (`log`: its path and [device, inode], each a
// decimal string, so no identity is rounded) and the folders a lyrics names (`requested`). It writes one JSON object
// to stdout.
//
// Why this is outside Python: the configurations are YAML, Bandroom's Python has no YAML reader, and the reader
// adopted for them is the Node package `yaml`, vendored and used by the server only
// (bandroom/studio/static/vendor/README.md). This file only finds, reads and parses. What a configuration declares
// and what agrees with what is decided in Python.
//
// The project: the folder must hold the log the server opened, before anything in it is read and again before what
// was read is told, looked at as the server looks at it (EventStore.log_at): a log path that names another file or
// none ends it with REPLACED, and a look that fails otherwise shows neither and is thrown as it is, so the reader
// fails. Either way it tells nothing (the server says why).
//
// The boundary: only what is inside Resources/ is read, and no link is followed: not Resources/ itself, not a folder
// on the way, not a configuration, not a file a configuration names. A link is reported where it is ("link") and what
// it leads to is not examined. A folder that cannot be listed is reported the same way ("unreadable"). Neither is
// reported as missing. Every path, whether a configuration names it or a lyrics does, is taken one part at a time by
// `reach`: each part is looked at before the next, so a part that is a link, missing or not a folder is what is told,
// and ".." goes back only to a folder already looked at. A path that is absolute or leaves Resources/ is not looked at
// ("outside").

import { closeSync, constants, lstatSync, openSync, readdirSync, readFileSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

const YAML = createRequire(import.meta.url)("../studio/static/vendor/yaml/dist/index.js");

// The configurations, by the file names the format gives them (OpenUtau's DiffSinger singer has dsconfig.yaml, and a
// vocoder has vocoder.yaml), each with the keys in it that name a file to observe.
const CONFIGS = new Map([["dsconfig.yaml", ["acoustic", "languages"]], ["vocoder.yaml", ["model"]]]);
const LANGUAGES = "languages"; // the file it names is a JSON object whose keys are the language ids
const REPLACED = 3; // the exit status when the log path names another file than the one the server opened, or none

const job = JSON.parse(process.argv[2]);
const root = join(job.root, "Resources");

// Whether the project folder holds the log the server opened, as the server looks at it (EventStore.log_at): false
// when its path names another file or none; a look that fails otherwise is thrown.
function sameProject() {
  let found;
  try {
    found = statSync(job.log.path, { bigint: true });
  } catch (error) {
    if (error.code === "ENOENT") return false;
    throw error;
  }
  const [dev, ino] = job.log.file ?? []; // none known: no file is it
  return String(found.dev) === dev && String(found.ino) === ino;
}

// A failure to look at or read something: whether it is not there, a link (O_NOFOLLOW) or anything else.
function problem(error) {
  if (error.code === "ENOENT") return "missing";
  if (error.code === "ELOOP") return "link";
  return "unreadable";
}

// A file's text, read without following a link in its place.
function read(path) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    return readFileSync(fd, "utf8");
  } finally {
    closeSync(fd);
  }
}

// Where `path` leads from `folder` (the parts of a folder already looked at), and how it stands there as a `kind`
// ("file" or "folder"): {state} with the state "file" or "folder" and the `parts` reached, or why not.
function reach(folder, path, kind) {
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

function config(folder, file) {
  const out = { path: folder.join("/"), file };
  let text, content;
  try {
    text = read(join(root, ...folder, file));
  } catch (error) {
    return { ...out, problem: problem(error) };
  }
  try {
    content = YAML.parse(text);
  } catch {
    return { ...out, problem: "invalid" }; // not YAML, or more than one document, or more aliases than the reader expands
  }
  if (content === null || typeof content !== "object" || Array.isArray(content)) return { ...out, problem: "invalid" };
  const files = {};
  for (const key of CONFIGS.get(file)) {
    if (typeof content[key] !== "string") continue;
    const found = reach(folder, content[key], "file");
    files[key] = found.state;
    if (key !== LANGUAGES || found.state !== "file") continue;
    let table;
    try {
      text = read(join(root, ...found.parts));
    } catch (error) {
      files[key] = problem(error);
      continue;
    }
    try {
      table = JSON.parse(text);
    } catch {
      table = null;
    }
    if (table !== null && typeof table === "object" && !Array.isArray(table)) out.language_ids = Object.keys(table);
    else files[key] = "invalid";
  }
  return { ...out, content, files };
}

const configs = [];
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
    if (entry.isSymbolicLink()) {
      if (CONFIGS.has(entry.name)) configs.push({ path, file: entry.name, problem: "link" });
      else unexamined.push([[...folder, entry.name].join("/"), "link"]);
      continue;
    }
    if (CONFIGS.has(entry.name)) configs.push(entry.isFile() ? config(folder, entry.name) : { path, file: entry.name, problem: "not_file" });
    if (entry.isDirectory()) walk([...folder, entry.name]);
  }
}

if (!sameProject()) process.exit(REPLACED);
let resources;
try {
  const stat = lstatSync(root);
  resources = stat.isSymbolicLink() ? "link" : stat.isDirectory() ? "folder" : "not_folder";
} catch (error) {
  resources = problem(error);
}
const requested = {};
if (resources === "folder") {
  walk([]);
  for (const path of job.requested) requested[path] = reach([], path, "folder").state;
}
if (!sameProject()) process.exit(REPLACED);
process.stdout.write(JSON.stringify({ resources, unexamined, configs, requested }));
