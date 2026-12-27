// The release check (npm run release:check; .github/workflows/publish.yml runs it before anything is published, and
// ci.yml on branch pushes and pull requests): package.json's version is the one every other place names (server.json, the
// plugins, the README, Bandroom's Python), and, run for a GitHub release, that release agrees with it: its tag and
// whether it is a prerelease, as the release event itself gives them. Then the built package is packed once into
// release/, with server.json beside it: what the release publishes, unchanged. Node's own modules only.

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { companion } from "../engine/vocal/sources.mjs";
import { RELEASED } from "../engine/vocal/system.mjs";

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
const started = json(`${PLUGIN}/.mcp.json`).mcpServers?.bandroom;
expect(started?.command === "npx" && JSON.stringify(started.args) === JSON.stringify(["-y", `${name}@${version}`]),
  `${PLUGIN}/.mcp.json: the bandroom server does not run npx -y ${name}@${version}`);
expect(read("README.md").includes(`npx -y ${name}@${version}`), `README.md: no npx -y ${name}@${version} to register`);
// Where a reader finds the source of this very version's GPL, LGPL and MPL parts, which publish.yml puts there.
const { url } = companion(name, version);
for (const file of ["README.md", "SOURCE-AVAILABILITY.md", "LICENSES/worldline.txt"]) {
  expect(read(file).includes(url), `${file}: no ${url}`);
}

// A GitHub release, when this runs for one: GitHub gives its event (GITHUB_EVENT_NAME, and the event at
// GITHUB_EVENT_PATH). Anywhere else, a push or a pull request included, there is no release to agree with.
const { GITHUB_EVENT_NAME, GITHUB_EVENT_PATH } = process.env;
if (GITHUB_EVENT_NAME === "release") {
  const release = JSON.parse(fs.readFileSync(GITHUB_EVENT_PATH, "utf8")).release ?? {};
  expect(release.tag_name === `v${version}`, `the release tag ${release.tag_name} is not v${version}`);
  expect(release.prerelease === prerelease, `the release is ${release.prerelease ? "" : "not "}a prerelease, and ${version} is ${prerelease ? "" : "not "}one`);
}

const main = path.join(ROOT, "dist", "main.mjs");
expect(fs.existsSync(main) && fs.readFileSync(main, "utf8").startsWith("#!/usr/bin/env node\n"),
  "dist/main.mjs is not built (npm run build), or does not start with its #! line");
stop();

fs.rmSync(OUT, { recursive: true, force: true });
fs.mkdirSync(OUT);
const [packed] = JSON.parse(execFileSync("npm", ["pack", "--json", "--pack-destination", OUT], { cwd: ROOT, encoding: "utf8", stdio: ["ignore", "pipe", "inherit"] }));
const files = new Set(packed.files.map((file) => file.path));
expect(packed.name === name && packed.version === version, `the package packed is ${packed.name} ${packed.version}`);
for (const file of ["package.json", "dist/main.mjs", "bandroom/__init__.py", "bandroom/guide/project.md", "LICENSE", "THIRD_PARTY_NOTICES.txt", "SOURCE-AVAILABILITY.md"]) {
  expect(files.has(file), `the package lacks ${file}`);
}
for (const folder of ["LICENSES/", "vendor/python/", "bandroom/studio/static/vendor/"]) {
  expect([...files].some((file) => file.startsWith(folder)), `the package holds nothing in ${folder}`);
}
// The singing engine of each system a release is for (engine/vocal/system.mjs), whole: what the build wrote of it
// (engine/vocal/build.mjs), its program as one to run, every library .NET lists for it, and the one that makes a Classic
// voice's sound, which it does not list. What only a release owes, the packages held by a lock file and each one's
// license text (its own, or LICENSES/<package>.txt), refuses a release and is told anywhere else.
expect(files.has("engine/vocal/system.mjs"), "the package lacks engine/vocal/system.mjs");
const owed = (holds, problem) => holds || (GITHUB_EVENT_NAME === "release" ? problems.push(problem) : console.warn(`release check: a release will need this: ${problem}`));
for (const system of RELEASED) {
  const folder = `engine/vocal/dist/${system}`;
  const [windows, there] = [system.startsWith("win-"), (file) => files.has(`${folder}/${file}`)];
  const lacks = ["engine.json", "licenses/packages.json", "Bandroom.Vocal.deps.json"].filter((file) => !there(file));
  if (lacks.length) {
    problems.push(`the singing engine for ${system} lacks ${lacks.join(", ")} (engine/vocal/build.mjs builds it)`);
    continue;
  }
  const program = packed.files.find((file) => file.path === `${folder}/Bandroom.Vocal${windows ? ".exe" : ""}`);
  expect(program && (windows || program.mode & 0o111), `the singing engine for ${system} has no program to run`);
  const deps = json(`${folder}/Bandroom.Vocal.deps.json`);
  const libraries = Object.values(deps.targets[deps.runtimeTarget.name])
    .flatMap(({ runtime = {}, native = {} }) => Object.keys({ ...runtime, ...native }).map((file) => path.posix.basename(file)));
  const missing = [...new Set(libraries)].filter((file) => file !== "_._" && !there(file));
  if (![...files].some((file) => file.startsWith(`${folder}/`) && /^(lib)?worldline\./.test(path.posix.basename(file)))) missing.push("worldline");
  expect(!missing.length, `the singing engine for ${system} lacks libraries: ${missing.join(", ")}`);
  const { locked, packages } = json(`${folder}/licenses/packages.json`);
  owed(locked, `the singing engine for ${system} was built with packages no lock file held (engine/vocal/packages.${system}.lock.json)`);
  const untold = packages.filter((one) => !one.texts.length && !files.has(`LICENSES/${one.name}.txt`));
  owed(!untold.length, `packages in the singing engine for ${system} bring no license text: ${untold.map((one) => `${one.name} ${one.version} (${one.license ?? "none declared"})`).join(", ")}`);
}
// Every license text the notices name, those of the parts compiled into a library among them (LICENSES/worldline.txt
// names the native one's).
const told = ["THIRD_PARTY_NOTICES.txt", "LICENSES/worldline.txt"].flatMap((file) => read(file).match(/LICENSES\/[\w.-]+\.txt/g) ?? []);
const absent = [...new Set(told)].filter((file) => !files.has(file));
expect(!absent.length, `the notices name license texts the package lacks: ${absent.join(", ")}`);
stop();
fs.copyFileSync(path.join(ROOT, "server.json"), path.join(OUT, "server.json"));

const tarball = path.basename(packed.filename);
const distTag = prerelease ? "next" : "latest";
console.log(`release check: ${name} ${version} (${distTag}), ${files.size} files in release/${tarball}, with server.json; the singing engine for ${RELEASED.join(", ")}`);
if (process.env.GITHUB_OUTPUT) {
  fs.appendFileSync(process.env.GITHUB_OUTPUT, `version=${version}\ndist_tag=${distTag}\ntarball=${tarball}\n`);
}
