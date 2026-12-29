// The thread that unpacks an archive of the singing engine (src/engine.mts unpack), already held to its SHA-256: every
// file it names, each in a folder inside the one given, written to the disk. A name that leads anywhere else refuses the
// whole archive before anything is written.

import fs from "node:fs";
import path from "node:path";
import { workerData } from "node:worker_threads";

const { file, folder, program } = workerData as { file: string; folder: string; program: string };
const fflate = new URL("../bandroom/studio/static/vendor/fflate/browser.js", import.meta.url).href;
const { unzipSync } = (await import(fflate)) as { unzipSync(data: Uint8Array): Record<string, Uint8Array> };

const files = Object.entries(unzipSync(fs.readFileSync(file)));
for (const [name] of files) {
  if (/[\\:\0]/.test(name) || name.split("/").some((part) => part === "" || part === "." || part === "..")) {
    throw new Error(`The archive names a file outside its folder: ${JSON.stringify(name)}`);
  }
}
for (const [name, data] of files) {
  const to = path.join(folder, ...name.split("/"));
  fs.mkdirSync(path.dirname(to), { recursive: true, mode: 0o700 });
  const fd = fs.openSync(to, "wx", name === program ? 0o700 : 0o600);
  try {
    for (let at = 0; at < data.length;) at += fs.writeSync(fd, data, at, data.length - at);
    fs.fsyncSync(fd);
  } finally {
    fs.closeSync(fd);
  }
}
