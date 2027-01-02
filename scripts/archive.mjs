// Release inputs can be supplied by filename for an offline build. Never extract unverified bytes.
import { readFileSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";
import { zipSync } from "../bandroom/studio/static/vendor/fflate/browser.js";
import { pin } from "../engine/vocal/release.mjs";

export async function had(pinned, folder, local) {
  const name = basename(pinned.url);
  const file = join(folder, name);
  if (local) {
    writeFileSync(file, readFileSync(join(local, name)));
  } else {
    const answer = await fetch(pinned.url);
    if (!answer.ok) throw new Error(`${pinned.url}: ${answer.status} ${answer.statusText}`);
    writeFileSync(file, Buffer.from(await answer.arrayBuffer()));
  }
  const got = pin(file, pinned);
  if (got.size !== pinned.size || got.sha256 !== pinned.sha256) throw new Error(`Unexpected size or SHA-256 for ${pinned.url}`);
  return file;
}

export function packZip(file, files, program) {
  const entries = {};
  for (const [name, bytes] of Object.entries(files)) {
    const mode = name === program ? 0o100755 : 0o100644;
    entries[name] = [bytes, { os: 3, attrs: (mode << 16) >>> 0 }];
  }
  writeFileSync(file, zipSync(entries, { level: 9, mtime: new Date(2000, 0, 1) }));
}
