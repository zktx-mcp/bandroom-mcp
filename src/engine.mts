// The singing engine on this computer: where it is, whether it is ready to sing, and what it says of itself
// (vocalEngine, for bandroom/engine/vocal.py). Studio and MCP can each start a single consented download of a missing
// engine. The initiating server owns that attempt until completion or shutdown.
//
// The package decides which engine it is. An installed one names it in engine/vocal/shipped.json (written as it is packed:
// scripts/release-check.mjs): each system's archive by its address, size and SHA-256, and what the engine says of itself,
// told whether it is ready or not. It is kept, once whole, in a folder of the user's own cache named after that archive,
// for every project and every version of Bandroom that names the same one. A source checkout has no shipped.json: it sings
// with what is built in engine/vocal/dist/, and downloads nothing.
//
// Beside that folder is a small database of the archive's own. Whoever fetches the archive holds its write lock from
// before the download until the engine is in place, so there is one download at a time, what a process that ended left is
// cleared by the next, and any process can tell that it goes on: a lock ends with its process. It also keeps why the last
// download failed, by one word: no path, address or message.

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { Worker } from "node:worker_threads";
import { NetworkError, receive } from "./download.mjs";

/** Which build is this computer's, and its program (engine/vocal/system.mjs). */
export interface System {
  SYSTEM: string;
  PROGRAM: string;
}

type Failure = "network" | "mismatch" | "storage";
/** Why nothing can be sung on this computer now (bandroom/engine/vocal.py says each in words). */
export type Unready = Failure | "downloading" | "not_downloaded" | "incomplete" | "inaccessible" | "unsupported" | "not_built";

export interface VocalEngine {
  system: string;
  folder: string | null;
  program: string | null;
  unready: Unready | null;
  about: unknown;
  archive_sha256?: string; // the installed package's pin persists while an offer comes and goes
  download_size?: number; // only when the missing engine can be offered now
}

interface Archive {
  url: string;
  size: number;
  sha256: string;
}

interface Shipped {
  about: unknown;
  archives: Partial<Record<string, Archive>>;
}

let shipped: Shipped | null | undefined;

/** What the package names of its engine; null in a source checkout. */
function shippedWith(root: string): Shipped | null {
  if (shipped === undefined) {
    try {
      shipped = JSON.parse(fs.readFileSync(path.join(root, "engine", "vocal", "shipped.json"), "utf8")) as Shipped;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
      shipped = null;
    }
  }
  return shipped;
}

/** Whether the engine in ``folder`` can sing, by the two files that decide it: engine.json, which its program reads too and
 * which is ``about`` here, and that program, which this user has to be able to run. "absent" is no folder at all. Of one
 * that is there, "incomplete" is a file it lacks or cannot be, and "inaccessible" one this user may not read or run: the
 * libraries in it can be the person's own, so nothing here takes its place or removes it. */
function look(folder: string, program: string): { unready: "absent" | "incomplete" | "inaccessible" | null; about: unknown } {
  const gone = (error: unknown) => ["ENOENT", "ENOTDIR"].includes((error as NodeJS.ErrnoException).code ?? "");
  try {
    fs.lstatSync(folder);
  } catch (error) {
    return { unready: gone(error) ? "absent" : "inaccessible", about: null };
  }
  try {
    const about: unknown = JSON.parse(fs.readFileSync(path.join(folder, "engine.json"), "utf8"));
    const file = path.join(folder, program);
    if (!fs.statSync(file).isFile()) return { unready: "incomplete", about: null };
    fs.accessSync(file, fs.constants.X_OK);
    return { unready: null, about };
  } catch (error) {
    const lacks = gone(error) || error instanceof SyntaxError || (error as NodeJS.ErrnoException).code === "EISDIR";
    return { unready: lacks ? "incomplete" : "inaccessible", about: null };
  }
}

interface Places {
  home: string;
  folder: string;
  staging: string;
  record: string;
}

/** Where the engine of ``archive`` is kept, in the cache the system gives each user. */
function placesOf(archive: Archive): Places {
  const { env, platform } = process;
  const own = platform === "darwin" ? path.join(os.homedir(), "Library", "Caches")
    : platform === "win32" ? env.LOCALAPPDATA ?? path.join(os.homedir(), "AppData", "Local")
    : env.XDG_CACHE_HOME !== undefined && path.isAbsolute(env.XDG_CACHE_HOME) ? env.XDG_CACHE_HOME // else to be ignored (XDG)
    : path.join(os.homedir(), ".cache");
  if (!path.isAbsolute(own)) throw new Error("This user has no home folder");
  const home = path.join(own, "bandroom-mcp");
  const folder = path.join(home, `${path.posix.basename(archive.url, ".zip")}-${archive.sha256.slice(0, 16)}`);
  return { home, folder, staging: `${folder}.part`, record: `${folder}.sqlite` };
}

/** The write lock of the archive's database taken, or false while another process has it. */
function hold(db: DatabaseSync): boolean {
  try {
    db.exec("PRAGMA busy_timeout = 20; BEGIN IMMEDIATE"); // allow a status check to release its brief lock
    return true;
  } catch (error) {
    const { errcode, message } = error as { errcode?: number; message: string };
    if (errcode !== undefined ? (errcode & 0xff) === 5 : /database is locked/.test(message)) return false;
    throw error;
  }
}

/** What was written with the lock held kept, and the lock let go; waiting out a process that looks at it just then. */
function commit(db: DatabaseSync): void {
  db.exec("PRAGMA busy_timeout = 1000; COMMIT");
}

/** Why the last download failed, and when; null when it did not, or none was tried. */
function failure(db: DatabaseSync): { reason: Failure; at: number } | null {
  if (db.prepare("SELECT 1 FROM sqlite_master WHERE name = 'failure'").get() === undefined) return null;
  return (db.prepare("SELECT reason, at FROM failure").get() as { reason: Failure; at: number } | undefined) ?? null;
}

/** Whether ``folder`` can be made or written in: as far as it is there. */
function writable(folder: string): boolean {
  for (let at = folder; ; at = path.dirname(at)) {
    try {
      fs.accessSync(at, fs.constants.W_OK);
      return true;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT" || path.dirname(at) === at) return false;
    }
  }
}

/** Why there is no engine at ``places``; what ``look`` says of one that came there meanwhile. */
function why({ home, folder, record }: Places, program: string, size: number): Pick<VocalEngine, "unready" | "download_size"> {
  let db: DatabaseSync | undefined;
  try {
    if (fs.existsSync(record)) {
      db = new DatabaseSync(record);
      if (!hold(db)) return { unready: "downloading" };
      const { unready } = look(folder, program);
      if (unready !== "absent") return { unready };
    }
    if (!writable(home)) return { unready: "storage" };
    return { unready: (db && failure(db)?.reason) ?? "not_downloaded", download_size: size };
  } catch {
    return { unready: "storage" };
  } finally {
    db?.close(); // and its lock with it
  }
}

/** The engine of the package in ``root`` for this computer, as it is now. */
export function vocalEngine(root: string, { SYSTEM, PROGRAM }: System): VocalEngine {
  const named = shippedWith(root);
  if (named === null) {
    const folder = path.join(root, "engine", "vocal", "dist", SYSTEM);
    const { unready, about } = look(folder, PROGRAM);
    return {
      system: SYSTEM, folder, program: path.join(folder, PROGRAM), about,
      unready: unready === "absent" || unready === "incomplete" ? "not_built" : unready, // the build makes both whole
    };
  }
  const archive = named.archives[SYSTEM];
  const nowhere = { system: SYSTEM, folder: null, program: null, about: named.about };
  if (archive === undefined) return { ...nowhere, unready: "unsupported" };
  const installed = { ...nowhere, archive_sha256: archive.sha256 };
  let places: Places;
  try {
    places = placesOf(archive);
  } catch {
    return { ...installed, unready: "storage" };
  }
  const { unready } = look(places.folder, PROGRAM);
  return {
    ...installed, folder: places.folder, program: path.join(places.folder, PROGRAM),
    ...(unready === "absent" ? why(places, PROGRAM, archive.size) : { unready }),
  };
}

/** Claim one consented attempt synchronously so a failure to start reaches the caller. Only the owner gets a promise
 * for shutdown. A second server observes the first attempt and never takes over after a failure or interruption. */
export function prepareVocalEngine(root: string, { SYSTEM, PROGRAM }: System, stop: AbortSignal): Promise<void> | undefined {
  stop.throwIfAborted();
  let db: DatabaseSync | undefined;
  try {
    const archive = shippedWith(root)?.archives[SYSTEM];
    if (archive === undefined) return;
    const began = Date.now();
    const places = placesOf(archive);
    if (look(places.folder, PROGRAM).unready !== "absent") return;
    fs.mkdirSync(places.home, { recursive: true, mode: 0o700 });
    db = new DatabaseSync(places.record);
    for (let cleared = false; ;) {
      if (!hold(db)) return;
      if (look(places.folder, PROGRAM).unready !== "absent" || (failure(db)?.at ?? -1) >= began) return;
      if (cleared) break;
      // An earlier failure goes first, for all to see, so it is not taken for how this attempt ended.
      db.exec("CREATE TABLE IF NOT EXISTS failure (reason TEXT NOT NULL, at INTEGER NOT NULL); DELETE FROM failure");
      commit(db);
      cleared = true;
    }
    const done = transfer(archive, places, PROGRAM, db, stop);
    db = undefined; // the transfer now owns the lock and closes it
    return done;
  } finally {
    db?.close();
  }
}

async function transfer(archive: Archive, places: Places, program: string, db: DatabaseSync, stop: AbortSignal): Promise<void> {
  try {
    const failed = await place(archive, places, program, stop);
    if (failed !== null) {
      db.prepare("INSERT INTO failure (reason, at) VALUES (?, ?)").run(failed, Date.now());
      commit(db);
    }
  } catch (error) {
    if (!stop.aborted) console.error("The singing engine could not be prepared:", error);
  } finally {
    db.close();
  }
}

/** ``archive`` received, held to what the package names, unpacked, and put in place whole; or why it was not. */
async function place(archive: Archive, { folder, staging }: Places, program: string, stop: AbortSignal): Promise<Failure | null> {
  try {
    await fs.promises.rm(staging, { recursive: true, force: true }); // of a process that ended before it was done
    await fs.promises.mkdir(staging, { mode: 0o700 });
    const [file, opened] = [path.join(staging, "archive.zip"), path.join(staging, "engine")];
    await fs.promises.writeFile(file, "", { mode: 0o600, flag: "wx" });
    const got = await receive(archive.url, file, archive.size, stop);
    if (got.size !== archive.size || got.sha256 !== archive.sha256) return "mismatch";
    await unpack(file, opened, program, stop);
    stop.throwIfAborted();
    if (look(opened, program).unready === "incomplete") return "mismatch";
    await fs.promises.rename(opened, folder); // where none was: one with files in it is left as it is, and this fails
    return null;
  } catch (error) {
    stop.throwIfAborted();
    console.error("The singing engine could not be downloaded:", error);
    return error instanceof NetworkError ? "network" : "storage";
  } finally {
    await fs.promises.rm(staging, { recursive: true, force: true }).catch((cleanup: unknown) => {
      console.error(`Could not remove ${staging}:`, cleanup); // the next one to fetch it does
    });
  }
}

/** The archive ``file`` unpacked into the new folder ``folder``, with ``program`` as one to run, by a thread of its own
 * (src/unpack.mts): this one goes on serving. */
export function unpack(file: string, folder: string, program: string, stop?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (stop?.aborted) {
      reject(stop.reason as Error);
      return;
    }
    const worker = new Worker(new URL("./unpack.mjs", import.meta.url), { workerData: { file, folder, program } });
    const end = () => void worker.terminate();
    stop?.addEventListener("abort", end, { once: true });
    worker.once("error", reject);
    worker.once("exit", (status) => {
      stop?.removeEventListener("abort", end);
      if (status === 0) resolve();
      else reject(new Error(`The archive was not unpacked (${status})`)); // the first failure, when there was one, is the one told
    });
  });
}
