// An installed Bandroom for the tests: what the npm package holds, copied from the built checkout into a folder of the
// test's own (npm run build first), with an engine/vocal/shipped.json as scripts/release-check.mjs writes one. Its singing
// engine is a stand-in: a program that takes a render's job and refuses its voice as the real one refuses a folder with no
// character.txt, and what such an engine says of itself.
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { zipSync } from "../bandroom/studio/static/vendor/fflate/browser.js";
import { PROGRAM, SYSTEM } from "../engine/vocal/system.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const PROCESS = path.join(HERE, "engine-process.mjs");

export const ABOUT = {
  build: "OpenUtau 0.0.0 build 1",
  methods: [{ name: "A method", voice: "utau", language: "KO", author: "someone", pack: null, dictionary: null }],
  dsconfig: {}, vocoder: { model: "model.onnx" }, expressions: {},
};

const REFUSES = `#!/bin/sh
read -r job
printf '%s\\n' '{"refused":{"message":"The voice has no character.txt","syllables":[],"notes":[],"words":[]}}'
`;

/** The files of an engine that says ``about`` of itself, by their names in its archive. */
export const engineFiles = (about = ABOUT) => ({ [PROGRAM]: REFUSES, "engine.json": JSON.stringify(about), "notices/LICENSE": "Terms\n" });

/** The archive of an engine named ``name``, as a release has it: its bytes, and what the package names of it. */
export function archiveOf(name, files) {
  const bytes = Buffer.from(zipSync(Object.fromEntries(Object.entries(files).map(([file, text]) => [file, new TextEncoder().encode(text)]))));
  const sha256 = createHash("sha256").update(bytes).digest("hex");
  return { bytes, named: { url: `https://github.com/zktx-mcp/bandroom-mcp/releases/download/v0.0.0/${name}.zip`, size: bytes.length, sha256 } };
}

/** The package in ``folder``: its own folder. */
export async function installedIn(folder) {
  const root = path.join(folder, "bandroom-mcp");
  for (const part of ["dist", "bandroom", "vendor/python", "engine/vocal/system.mjs", "package.json"]) {
    await fs.cp(path.join(ROOT, part), path.join(root, part), { recursive: true, filter: (from) => path.basename(from) !== "__pycache__" });
  }
  await fs.symlink(await fs.realpath(path.join(ROOT, "node_modules")), path.join(root, "node_modules")); // npm puts them beside it
  return root;
}

/** The package names ``archives`` as its engines, by their systems, and what they say of themselves. */
export async function ship(root, archives, about = ABOUT) {
  await fs.writeFile(path.join(root, "engine", "vocal", "shipped.json"), JSON.stringify({ about, archives }));
}

/** A process of the package's own engine code (engine-process.mjs), with no Python: ``prepare`` fetches the engine as a
 * starting MCP server does, else it only looks. ``began`` once it is about to, ``ended`` with what it then sees; null for
 * one that was killed. */
export function engineProcess(root, env, prepare = false) {
  const child = spawn(process.execPath, [PROCESS, root, ...(prepare ? ["prepare"] : [])], { env, stdio: ["ignore", "pipe", "pipe"] });
  let out = "";
  let said = "";
  child.stderr.on("data", (data) => (said += data));
  const began = new Promise((resolve) => child.stdout.on("data", (data) => {
    out += data;
    resolve();
  }));
  const ended = new Promise((resolve, reject) => {
    child.once("error", reject);
    child.once("close", (status, signal) => (status === 0 ? resolve(JSON.parse(out)) : signal === null ? reject(new Error(said)) : resolve(null)));
  });
  return { child, began, ended };
}

/** A package in ``folder`` whose engine is in the cache of ``env``'s user already: its command. */
export async function installedAndReady(folder, env) {
  const root = await installedIn(folder);
  const files = engineFiles();
  await ship(root, { [SYSTEM]: archiveOf("bandroom-vocal-0.0.0-1", files).named });
  const { folder: engine } = await engineProcess(root, env).ended;
  for (const [name, text] of Object.entries(files)) {
    await fs.mkdir(path.dirname(path.join(engine, name)), { recursive: true });
    await fs.writeFile(path.join(engine, name), text, { mode: name === PROGRAM ? 0o755 : 0o644 });
  }
  return path.join(root, "dist", "main.mjs");
}
