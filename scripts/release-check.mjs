// The release check (npm run release:check; .github/workflows/publish.yml runs it before anything is published, and
// ci.yml on branch pushes and pull requests): package.json's version is the one every other place names (server.json, the
// lockfile, plugins, README and Bandroom's Python), and, run for a GitHub release, that release agrees with it: its tag and
// whether it is a prerelease, as the release event itself gives them. The singing engine's archives in build/
// (scripts/engine-archives.mjs) are looked into, and what the package names of them is written. Then the built package is
// packed once into release/, with server.json beside it: what the release publishes, unchanged. Node's own modules and
// the built package's only.

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";
import { ARCHIVES, BUILD, PINNED, RELEASE, SOURCE, inputs, pin } from "../engine/vocal/release.mjs";
import { checkAnalysis } from "./analysis-archives.mjs";
import { RELEASED, programOf } from "../engine/vocal/system.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const OUT = path.join(ROOT, "release");
const PLUGIN = "plugins/bandroom";
const problems = [];

const read = (file) => fs.readFileSync(path.join(ROOT, file), "utf8");
const json = (file) => JSON.parse(read(file));
const expect = (holds, problem) => holds || problems.push(problem);

function stop() {
  if (problems.length === 0) return;
  for (const problem of problems) console.error(`release check: ${problem}`);
  process.exit(1);
}

const pkg = json("package.json");
const { name, version } = pkg;
const prerelease = version.includes("-");
expect(name === "bandroom-mcp", `package.json: the name is ${name}, not bandroom-mcp`);
expect(/^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$/.test(version), `package.json: ${version} is not a version to release`);
expect(pkg.bin?.["bandroom-mcp"] === "dist/main.mjs", "package.json: bin bandroom-mcp is not dist/main.mjs");
expect(pkg.type === "module", "package.json: type is not module");
expect(pkg.publishConfig?.access === "public", "package.json: publishConfig.access is not public");

const lock = json("package-lock.json");
expect(lock.version === version, `package-lock.json: expected version ${version} at the top level`);
expect(lock.packages?.[""]?.version === version, `package-lock.json: expected version ${version} for the root package`);

const server = json("server.json");
const [entry, ...more] = server.packages ?? [];
expect(server.name === pkg.mcpName, `server.json: the name ${server.name} is not package.json's mcpName ${pkg.mcpName}`);
expect(server.version === version, `server.json: the version ${server.version} is not ${version}`);
expect(more.length === 0 && entry?.registryType === "npm" && entry.identifier === name && entry.version === version
  && entry.transport?.type === "stdio", `server.json: its package is not npm ${name} ${version} on stdio, alone`);

// Hatch reads the Python package's version from here, and the server tells it to the AI app.
const python = read("bandroom/__init__.py").match(/^__version__ = "([^"]*)"$/m)?.[1];
expect(python === version, `bandroom/__init__.py: __version__ is ${python}, not ${version}`);

const listed = json(".claude-plugin/marketplace.json").plugins ?? [];
expect(listed.some((plugin) => plugin.name === "bandroom" && plugin.source === `./${PLUGIN}`),
  `.claude-plugin/marketplace.json: no plugin bandroom from ./${PLUGIN}`);
for (const manifest of [".claude-plugin/plugin.json", ".codex-plugin/plugin.json"]) {
  const plugin = json(`${PLUGIN}/${manifest}`);
  expect(plugin.name === "bandroom" && plugin.version === version, `${PLUGIN}/${manifest}: not the plugin bandroom ${version}`);
}
expect(json(`${PLUGIN}/.codex-plugin/plugin.json`).mcpServers === "./.mcp.json", `${PLUGIN}/.codex-plugin/plugin.json: mcpServers is not ./.mcp.json`);
// Claude Code finds the plugin's skills/ by itself; Codex takes the folder its manifest names.
expect(json(`${PLUGIN}/.codex-plugin/plugin.json`).skills === "./skills/", `${PLUGIN}/.codex-plugin/plugin.json: skills is not ./skills/`);
const started = json(`${PLUGIN}/.mcp.json`).mcpServers?.bandroom;
expect(started?.command === "npx" && JSON.stringify(started.args) === JSON.stringify(["-y", `${name}@${version}`]),
  `${PLUGIN}/.mcp.json: the bandroom server does not run npx -y ${name}@${version}`);
expect(read("README.md").includes(`npx -y ${name}@${version}`), `README.md: no npx -y ${name}@${version} to register`);
// Where a reader finds the source of the singing engine's GPL, LGPL and MPL parts: at the release the engine is from.
for (const file of ["README.md", "SOURCE-AVAILABILITY.md", "LICENSES/worldline.txt"]) {
  expect(read(file).includes(SOURCE.url), `${file}: no ${SOURCE.url}`);
}

// A GitHub release, when this runs for one: GitHub gives its event (GITHUB_EVENT_NAME, and the event at
// GITHUB_EVENT_PATH). Anywhere else, a push or a pull request included, there is no release to agree with.
const { GITHUB_EVENT_NAME, GITHUB_EVENT_PATH } = process.env;
if (GITHUB_EVENT_NAME === "release") {
  const release = JSON.parse(fs.readFileSync(GITHUB_EVENT_PATH, "utf8")).release ?? {};
  expect(release.tag_name === `v${version}`, `the release tag ${release.tag_name} is not v${version}`);
  expect(release.prerelease === prerelease, `the release is ${release.prerelease ? "" : "not "}a prerelease, and ${version} is ${prerelease ? "" : "not "}one`);
  expect(PINNED !== (release.tag_name === RELEASE.release), PINNED
    ? `engine/vocal/release.json pins archives of ${RELEASE.release}, the very release being made`
    : `engine/vocal/release.json has a new singing engine for ${RELEASE.release}, not for ${release.tag_name}`);
}

const main = path.join(ROOT, "dist", "main.mjs");
expect(fs.existsSync(main) && fs.readFileSync(main, "utf8").startsWith("#!/usr/bin/env node\n"),
  "dist/main.mjs is not built (npm run build), or does not start with its #! line");
stop();

fs.rmSync(OUT, { recursive: true, force: true });
fs.mkdirSync(OUT);

// What only a release owes refuses a release and is told anywhere else: packages held by a lock file with each one's
// license text (its own, or LICENSES/<package>.txt), and the engine's source.
const owed = (holds, problem) => holds || (GITHUB_EVENT_NAME === "release" ? problems.push(problem) : console.warn(`release check: a release will need this: ${problem}`));

// The singing engine of each system a release is for (engine/vocal/system.mjs), unpacked from its archive as Bandroom
// does it (src/engine.mts), whole: what the build wrote of it (engine/vocal/build.mjs), the same for every system, its
// program as one to run, every library .NET lists for it, the one that makes a Classic voice's sound, which it does not
// list, and the notices and license texts that go with it.
const { unpack } = await import("../dist/engine.mjs");
const [archives, abouts] = [{}, new Set()];
const opened = fs.mkdtempSync(path.join(os.tmpdir(), "bandroom-release-"));
try {
  for (const system of RELEASED) {
    const named = `build/${ARCHIVES[system].file}`;
    if (!fs.existsSync(path.join(ROOT, named))) {
      problems.push(`there is no ${named} (scripts/engine-archives.mjs makes it)`);
      continue;
    }
    archives[system] = pin(path.join(ROOT, named), ARCHIVES[system]);
    if (PINNED) expect(isDeepStrictEqual(archives[system], RELEASE.archives[system]), `${named} is not the archive engine/vocal/release.json pins`);
    const [windows, folder] = [system.startsWith("win-"), path.join(opened, system)];
    const program = programOf(system);
    await unpack(path.join(ROOT, named), folder, program);
    const there = (file) => fs.existsSync(path.join(folder, file));
    const lacks = ["engine.json", "licenses/packages.json", "Bandroom.Vocal.deps.json", program, "notices/LICENSE", "notices/THIRD_PARTY_NOTICES.txt",
      "notices/SOURCE-AVAILABILITY.md", "notices/LICENSES"].filter((file) => !there(file));
    if (lacks.length) {
      problems.push(`the singing engine for ${system} lacks ${lacks.join(", ")}`);
      continue;
    }
    const held = (file) => JSON.parse(fs.readFileSync(path.join(folder, file), "utf8"));
    expect(windows || fs.statSync(path.join(folder, program)).mode & 0o100, `the singing engine for ${system} has no program to run`);
    abouts.add(fs.readFileSync(path.join(folder, "engine.json"), "utf8"));
    const deps = held("Bandroom.Vocal.deps.json");
    const libraries = Object.values(deps.targets[deps.runtimeTarget.name])
      .flatMap(({ runtime = {}, native = {} }) => Object.keys({ ...runtime, ...native }).map((file) => path.posix.basename(file)));
    const missing = [...new Set(libraries)].filter((file) => file !== "_._" && !there(file));
    if (!fs.readdirSync(folder).some((file) => /^(lib)?worldline\./.test(file))) missing.push("worldline");
    expect(!missing.length, `the singing engine for ${system} lacks libraries: ${missing.join(", ")}`);
    const { locked, packages } = held("licenses/packages.json");
    owed(locked, `the singing engine for ${system} was built with packages no lock file held (engine/vocal/packages.${system}.lock.json)`);
    const untold = packages.filter((one) => !one.texts.length && !there(`notices/LICENSES/${one.name}.txt`));
    owed(!untold.length, `packages in the singing engine for ${system} bring no license text: ${untold.map((one) => `${one.name} ${one.version} (${one.license ?? "none declared"})`).join(", ")}`);
  }
} finally {
  fs.rmSync(opened, { recursive: true, force: true });
}
expect(abouts.size <= 1, "the singing engines do not say the same of themselves (engine.json)");
stop();
const about = JSON.parse([...abouts][0]);
expect(about.build === BUILD, `the singing engine is ${about.build}, not ${BUILD}`);
if (PINNED) expect(inputs() === RELEASE.inputs, "the singing engine's sources are not the ones of the archives engine/vocal/release.json pins");
// The engine's source goes with it: the one packed beside these archives, or the one they were released with.
const companion = path.join(ROOT, "build", SOURCE.file);
const source = fs.existsSync(companion) ? pin(companion, SOURCE) : null;
if (PINNED) expect(isDeepStrictEqual(source, RELEASE.source), `build/${SOURCE.file} is not the source engine/vocal/release.json pins`);
else owed(source, `there is no build/${SOURCE.file} (scripts/source-companion.mjs packs it)`);
stop();

// What the package names of its engine (src/engine.mts reads it) is there while the package is packed, and never stays in
// the checkout, which sings with what is built in it.
const analysis = await checkAnalysis(GITHUB_EVENT_NAME === "release" ? `v${version}` : undefined);
const shipped = path.join(ROOT, "engine", "vocal", "shipped.json");
const { openutau, revision, release: origin } = RELEASE;
let packed;
try {
  fs.writeFileSync(shipped, `${JSON.stringify({ openutau, revision, release: origin, inputs: inputs(), about, archives, source, analysis }, null, 2)}\n`);
  [packed] = JSON.parse(execFileSync("npm", ["pack", "--json", "--pack-destination", OUT], { cwd: ROOT, encoding: "utf8", stdio: ["ignore", "pipe", "inherit"] }));
} finally {
  fs.rmSync(shipped, { force: true });
}
const files = new Set(packed.files.map((file) => file.path));
expect(packed.name === name && packed.version === version, `the package packed is ${packed.name} ${packed.version}`);
for (const file of ["package.json", "dist/main.mjs", "bandroom/__init__.py", "bandroom/guide/project.md", "LICENSE", "THIRD_PARTY_NOTICES.txt", "SOURCE-AVAILABILITY.md"]) {
  expect(files.has(file), `the package lacks ${file}`);
}
for (const entry of fs.readdirSync(path.join(ROOT, "bandroom/guide/skills"), { withFileTypes: true })) {
  if (entry.isDirectory() && !entry.name.startsWith(".")) {
    const file = `bandroom/guide/skills/${entry.name}/SKILL.md`;
    expect(files.has(file), `the package lacks ${file}`);
  }
}
for (const folder of ["LICENSES/", "vendor/python/", "bandroom/studio/static/vendor/"]) {
  expect([...files].some((file) => file.startsWith(folder)), `the package holds nothing in ${folder}`);
}
for (const file of ["engine/vocal/shipped.json", "engine/vocal/system.mjs", "bandroom/engine/analysis.json", "bandroom/engine/analysis.py", "bandroom/engine/resample.mjs", "bandroom/guide/composing/transcription.md"]) expect(files.has(file), `the package lacks ${file}`);
expect(![...files].some((file) => file.startsWith("engine/vocal/dist/") || file.endsWith(".gguf") || file.includes("audiocpp_cli")), "the package contains optional downloads");
// Every license text the notices name, those of the parts compiled into a library among them (LICENSES/worldline.txt
// names the native one's).
const told = ["THIRD_PARTY_NOTICES.txt", "LICENSES/worldline.txt"].flatMap((file) => read(file).match(/LICENSES\/[\w.-]+\.txt/g) ?? []);
const absent = [...new Set(told)].filter((file) => !files.has(file));
expect(!absent.length, `the notices name license texts the package lacks: ${absent.join(", ")}`);
stop();
fs.copyFileSync(path.join(ROOT, "server.json"), path.join(OUT, "server.json"));

const tarball = path.basename(packed.filename);
const distTag = prerelease ? "next" : "latest";
console.log(`release check: ${name} ${version} (${distTag}), ${files.size} files in release/${tarball} (${packed.size} bytes, ${packed.unpackedSize} unpacked), with server.json; `
  + `${BUILD}, of ${origin}, for ${RELEASED.map((system) => `${system} (${archives[system].size} bytes)`).join(", ")}`);
if (process.env.GITHUB_OUTPUT) {
  fs.appendFileSync(process.env.GITHUB_OUTPUT, `version=${version}\ndist_tag=${distTag}\ntarball=${tarball}\n`);
}
