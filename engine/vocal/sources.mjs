// The public sources the singing engine is built from, for its build (build.mjs) and for the source that goes with a
// release (scripts/source-companion.mjs), so both take the same.
import { execFileSync } from "node:child_process";
import { realpathSync } from "node:fs";
import { resolve } from "node:path";

export const OPENUTAU = "bc194b6fe4897427a73066390b286e11205fd10f"; // 0.1.576
export const PINYIN = "217de636b0223bb4c60b7f0b9d107d288303fed5";

const git = (path, ...args) => execFileSync("git", ["-C", path, ...args], { encoding: "utf8", maxBuffer: 1 << 26 }).trim();

/** The folder of an unmodified checkout at its commit. */
export function checkout(name, given, commit) {
  const path = resolve(given);
  if (!isTop(path) || git(path, "rev-parse", "HEAD") !== commit || git(path, "status", "--porcelain")) {
    throw new Error(`${path} is not an unmodified checkout of ${name} at ${commit}`);
  }
  return path;
}

/** The files Git tracks in a checkout, as paths in it. */
export function tracked(path) {
  if (!isTop(path)) throw new Error(`${path} is not the top folder of a Git checkout`);
  return git(path, "ls-files", "-z").split("\0").filter(Boolean);
}

function isTop(path) {
  return realpathSync(git(path, "rev-parse", "--show-toplevel")) === realpathSync(path);
}

/**
 * A table of one of OpenUtau's methods without its words. A table holds what its method knows of its voices (symbols,
 * replacements, timing) and then, under `entries`, its last key, a language's words. The words are a pronunciation
 * dictionary, which a project brings itself.
 */
export const withoutWords = (table) => table.split(/^entries:/m, 1)[0];

/** The source that goes with a release: the name of its folder, of the file that holds it, and that file's public address. */
export function companion(name, version) {
  const folder = `${name}-${version}-source`, file = `${folder}.tar.gz`;
  return { folder, file, url: `https://github.com/zktx-mcp/bandroom-mcp/releases/download/v${version}/${file}` };
}
