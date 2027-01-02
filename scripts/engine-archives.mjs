// The singing engine's archives, one for each system, in build/: what a Bandroom release holds beside the npm package and
// Bandroom downloads (src/engine.mts). ci.yml and publish.yml run it before the tests and the release check:
//
//   node scripts/engine-archives.mjs [<OpenUtau checkout> <csharp-pinyin checkout> [<folder of NuGet packages>]]
//
// While engine/vocal/release.json has no archives, they are made here: of the engines build.mjs builds from the checkouts
// given, or, with none given, of the ones already in engine/vocal/dist/. Once it has them, they and the engine's source
// are had from their release, held to their size and SHA-256, and unpacked into engine/vocal/dist/ by the built package's
// own code (npm run build first): what is tested then is the engine the package names.
//
// An archive holds what the build put in dist/<system>/, with the notices, license texts and source availability that go
// with it in notices/.
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { had, packZip } from "./archive.mjs";
import { ARCHIVES, BUILD, PINNED, RELEASE, inputs, pin } from "../engine/vocal/release.mjs";
import { RELEASED, programOf } from "../engine/vocal/system.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = join(ROOT, "build");
const dist = (system) => join(ROOT, "engine", "vocal", "dist", system);

mkdirSync(OUT, { recursive: true });
if (PINNED) {
  const local = process.argv[2] === "--local" ? resolve(process.argv[3]) : undefined;
  if (inputs() !== RELEASE.inputs) {
    throw new Error("The singing engine's sources are not the ones of the archives engine/vocal/release.json pins. A changed engine needs a new revision "
      + "and the release that will hold it there, without the pins.");
  }
  await had(RELEASE.source, OUT, local);
  const { unpack } = await import("../dist/engine.mjs"); // as an installed Bandroom unpacks it (src/engine.mts)
  for (const system of RELEASED) {
    const file = await had(RELEASE.archives[system], OUT, local);
    rmSync(dist(system), { recursive: true, force: true });
    await unpack(file, dist(system), programOf(system));
  }
} else {
  if (process.argv.length > 2) {
    execFileSync(process.execPath, [join(ROOT, "engine", "vocal", "build.mjs"), ...process.argv.slice(2)], { stdio: "inherit" });
  }
  for (const system of RELEASED) pack(system);
}

function pack(system) {
  const about = JSON.parse(readFileSync(join(dist(system), "engine.json"), "utf8"));
  if (about.build !== BUILD) throw new Error(`The engine in engine/vocal/dist/${system} is ${about.build}, not ${BUILD}: build it again`);
  const files = {};
  const add = (name, path) => { files[name] = readFileSync(path); };
  for (const [name, path] of under(dist(system))) add(name, path);
  for (const file of ["LICENSE", "THIRD_PARTY_NOTICES.txt", "SOURCE-AVAILABILITY.md"]) add(`notices/${file}`, join(ROOT, file));
  for (const [name, path] of under(join(ROOT, "LICENSES"))) add(`notices/LICENSES/${name}`, path);
  const { file, url } = ARCHIVES[system];
  const path = join(OUT, file);
  packZip(path, files, programOf(system));
  const { size, sha256 } = pin(path, { url });
  console.log(`engine archive: build/${file}, ${Object.keys(files).length} files, ${size} bytes, SHA-256 ${sha256}`);
}

/** Every file under a folder, in one order: its path there, with /, and its path on this computer. */
function under(folder) {
  return readdirSync(folder, { recursive: true, withFileTypes: true }).filter((entry) => entry.isFile())
    .map((entry) => join(entry.parentPath, entry.name)).map((path) => [relative(folder, path).split(sep).join("/"), path])
    .sort(([a], [b]) => (a < b ? -1 : 1));
}
