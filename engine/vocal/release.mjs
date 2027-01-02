// The singing engine's own release, which is not the package's: release.json names OpenUtau's version, the revision of
// Bandroom's build of it, and the GitHub release of Bandroom that holds its archives and its source (`release`: the
// release of origin). Every name and address of them is made here, for the build, the source companion, the archives and
// the release check.
//
// While release.json has those three alone, the engine is built, and it is for the release of origin to publish. Once that
// is published, release.json can take `inputs`, `archives` and `source` from engine/vocal/shipped.json of the npm package
// that came with it: later releases then take those very files, and the build's inputs have to be the same
// (scripts/engine-archives.mjs, scripts/release-check.mjs). What the engine says of itself (`about` there) stays out: it is
// read from the archives. A changed engine gets a new revision and release, alone again.
import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { RELEASED } from "./system.mjs";

const here = dirname(fileURLToPath(import.meta.url));

export const RELEASE = JSON.parse(readFileSync(join(here, "release.json"), "utf8"));
/** Whether the archives are published already, and taken as they are. */
export const PINNED = "archives" in RELEASE;
/** What a render says it was made with (bandroom/core/singing.py): the same engine however and wherever it is packed. */
export const BUILD = `OpenUtau ${RELEASE.openutau} build ${RELEASE.revision}`;

const named = `bandroom-vocal-${RELEASE.openutau}-${RELEASE.revision}`;
export const asset = (file, release = RELEASE.release) => ({ file, url: `https://github.com/zktx-mcp/bandroom-mcp/releases/download/${release}/${file}` });

/** The source that goes with the engine: the name of its folder, of the file that holds it, and that file's address. */
export const SOURCE = { folder: `${named}-source`, ...asset(`${named}-source.tar.gz`) };
/** The archive of each system's engine. */
export const ARCHIVES = Object.fromEntries(RELEASED.map((system) => [system, asset(`${named}-${system}.zip`)]));

/** The file at `path` as the package names it: the address it is had from, its size and its SHA-256. */
export function pin(path, { url }) {
  const bytes = readFileSync(path);
  return { url, size: bytes.length, sha256: createHash("sha256").update(bytes).digest("hex") };
}

/** What decides the engine that is built: this folder's sources, settings, locked packages and build scripts, which name
 * the commits of the checkouts, as one SHA-256. Nothing of the release, the notices or the rest of Bandroom is in it. */
export function inputs() {
  const digest = createHash("sha256");
  for (const folder of [".", "pinyin"]) {
    for (const file of readdirSync(join(here, folder)).sort()) {
      if (!/\.(cs|csproj|targets|lock\.json)$|^global\.json$|^(build|sources|system)\.mjs$/.test(file)) continue;
      digest.update(`${folder}/${file}\0`).update(readFileSync(join(here, folder, file))).update("\0");
    }
  }
  return digest.digest("hex");
}
