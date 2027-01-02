// Verified optional components. Each archive has its own lock, failure record, staging directory and final location.
// Singing needs a program with engine.json. Local analysis needs the CLI and the weights independently.
// Installed packages supply release pins. A source checkout only uses local builds.
// Beside each cache folder is a database for that archive. Whoever fetches the archive holds its write lock from
// before the download until the engine is in place, so there is one download at a time, what a process that ended left is
// cleared by the next, and any process can tell that it goes on: a lock ends with its process. It also keeps why the last
// download failed, by one word: no path, address or message.

import { createHash } from "node:crypto";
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
/** Why a component is unavailable (bandroom/engine has the corresponding guidance). */
export type Unready = Failure | "downloading" | "not_downloaded" | "incomplete" | "inaccessible" | "unsupported" | "not_built";

export interface ComponentStatus {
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

interface Component {
  name: string;
  kind: "vocal" | "cli" | "weights";
  archive?: Archive;
  file_sha256?: string;
}

export type Analysis = "transcription" | "separation";
type Pinned = Archive & { file_sha256: string };
interface AnalysisBuild {
  version: string;
  commit: string;
  revision: number;
  weights: Record<Analysis, { model: string; commit: string; path: string; sha256: string }>;
  developer: Record<string, string>;
}

interface Shipped {
  about: unknown;
  // Separate ZIPs. file_sha256 pins the unchanged file inside each analysis archive.
  analysis?: { archives: Record<string, Pinned>; weights: Record<Analysis, Pinned> };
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

// Studio polls every second. Read an immutable component again only if its file state changes.
const verified = new Map<string, string>();

/** Each component decides which files matter. OpenUtau libraries may be replaced by the person. */
function look(folder: string, part: Component): { unready: "absent" | "incomplete" | "inaccessible" | null; about: unknown } {
  const gone = (error: unknown) => ["ENOENT", "ENOTDIR"].includes((error as NodeJS.ErrnoException).code ?? "");
  try {
    if (!fs.lstatSync(folder).isDirectory() && part.kind !== "vocal") return { unready: "incomplete", about: null };
  } catch (error) {
    return { unready: gone(error) ? "absent" : "inaccessible", about: null };
  }
  try {
    const about: unknown = part.kind === "vocal" ? JSON.parse(fs.readFileSync(path.join(folder, "engine.json"), "utf8")) : null;
    const file = path.join(folder, part.name);
    const vocal = part.kind === "vocal";
    const stat = vocal ? fs.statSync(file, { bigint: true }) : fs.lstatSync(file, { bigint: true });
    if (!stat.isFile()) return { unready: "incomplete", about: null };
    fs.accessSync(file, part.kind === "weights" ? fs.constants.R_OK : fs.constants.X_OK);
    if (!vocal) {
      const stamp = [stat.dev, stat.ino, stat.size, stat.mtimeNs, stat.ctimeNs].join("/");
      if (!part.file_sha256 || verified.get(stamp) !== part.file_sha256) {
        const digest = createHash("sha256").update(fs.readFileSync(file)).digest("hex");
        if (digest !== part.file_sha256) return { unready: "incomplete", about: null };
        verified.set(stamp, digest);
      }
    }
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
function why({ home, folder, record }: Places, part: Component, size: number): Pick<ComponentStatus, "unready" | "download_size"> {
  let db: DatabaseSync | undefined;
  try {
    if (fs.existsSync(record)) {
      db = new DatabaseSync(record);
      if (!hold(db)) return { unready: "downloading" };
      const { unready } = look(folder, part);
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

function vocalPart(root: string, { SYSTEM, PROGRAM }: System): Component {
  return { name: PROGRAM, kind: "vocal", archive: shippedWith(root)?.archives[SYSTEM] };
}

export function vocalEngine(root: string, system: System): ComponentStatus {
  return status(root, system, vocalPart(root, system));
}

function status(root: string, { SYSTEM }: System, part: Component): ComponentStatus {
  const named = shippedWith(root);
  if (named === null) {
    const folder = part.kind === "vocal" ? path.join(root, "engine", "vocal", "dist", SYSTEM)
      : path.join(root, "build", "transcription", SYSTEM);
    const { unready, about } = look(folder, part);
    return {
      system: SYSTEM, folder, program: path.join(folder, part.name), about,
      unready: unready === "absent" || unready === "incomplete" ? "not_built" : unready,
    };
  }
  const archive = part.archive;
  const nowhere = { system: SYSTEM, folder: null, program: null, about: part.kind === "vocal" ? named.about : null };
  if (archive === undefined) return { ...nowhere, unready: "unsupported" };
  const installed = { ...nowhere, archive_sha256: archive.sha256 };
  let places: Places;
  try {
    places = placesOf(archive);
  } catch {
    return { ...installed, unready: "storage" };
  }
  const { unready } = look(places.folder, part);
  return {
    ...installed, folder: places.folder, program: path.join(places.folder, part.name),
    ...(unready === "absent" ? why(places, part, archive.size) : { unready }),
  };
}

export const analysisProgram = (system: string) => system.startsWith("win-") ? "audiocpp_cli.exe" : "audiocpp_cli";

let build: AnalysisBuild | undefined;

function analysisParts(root: string, system: System, task: Analysis) {
  build ??= JSON.parse(fs.readFileSync(path.join(root, "bandroom", "engine", "analysis.json"), "utf8")) as AnalysisBuild;
  const installed = shippedWith(root);
  const cli = installed?.analysis?.archives[system.SYSTEM];
  const weights = installed?.analysis?.weights[task];
  const model = build.weights[task];
  const parts: Component[] = [
    { name: analysisProgram(system.SYSTEM), kind: "cli", archive: cli,
      file_sha256: installed ? cli?.file_sha256 : build.developer[system.SYSTEM] },
    { name: path.posix.basename(model.path), kind: "weights", archive: weights,
      file_sha256: installed ? weights?.file_sha256 : model.sha256 },
  ];
  const engine = `audio.cpp v${build.version} ${installed ? "Bandroom build " + build.revision : "upstream build"}`;
  return { parts, identity: { engine, commit: build.commit, model: model.model, weights: model.commit } };
}

export function analysis(root: string, system: System, task: Analysis) {
  const { parts, identity } = analysisParts(root, system, task);
  return { identity, ...Object.fromEntries(parts.map(part => [part.kind, status(root, system, part)])) };
}

export function* prepareAnalysis(root: string, system: System, task: Analysis, hashes: string[], stop: AbortSignal) {
  for (const part of analysisParts(root, system, task).parts) {
    if (part.archive && hashes.includes(part.archive.sha256)) yield prepare(part, stop);
  }
}

export function prepareVocalEngine(root: string, system: System, stop: AbortSignal): Promise<void> | undefined {
  return prepare(vocalPart(root, system), stop);
}

/** Claim one consented attempt synchronously so a failure to start reaches the caller. Only the owner gets a promise
 * for shutdown. A second server observes the first attempt and never takes over after a failure or interruption. */
function prepare(part: Component, stop: AbortSignal): Promise<void> | undefined {
  stop.throwIfAborted();
  let db: DatabaseSync | undefined;
  try {
    const archive = part.archive;
    if (archive === undefined) return;
    const began = Date.now();
    const places = placesOf(archive);
    if (look(places.folder, part).unready !== "absent") return;
    fs.mkdirSync(places.home, { recursive: true, mode: 0o700 });
    db = new DatabaseSync(places.record);
    for (let cleared = false; ;) {
      if (!hold(db)) return;
      if (look(places.folder, part).unready !== "absent" || (failure(db)?.at ?? -1) >= began) return;
      if (cleared) break;
      // An earlier failure goes first, for all to see, so it is not taken for how this attempt ended.
      db.exec("CREATE TABLE IF NOT EXISTS failure (reason TEXT NOT NULL, at INTEGER NOT NULL); DELETE FROM failure");
      commit(db);
      cleared = true;
    }
    const done = transfer(archive, places, part, db, stop);
    db = undefined; // the transfer now owns the lock and closes it
    return done;
  } finally {
    db?.close();
  }
}

async function transfer(archive: Archive, places: Places, part: Component, db: DatabaseSync, stop: AbortSignal): Promise<void> {
  try {
    const failed = await place(archive, places, part, stop);
    if (failed !== null) {
      db.prepare("INSERT INTO failure (reason, at) VALUES (?, ?)").run(failed, Date.now());
      commit(db);
    }
  } catch (error) {
    if (!stop.aborted) console.error("The optional component could not be prepared:", error);
  } finally {
    db.close();
  }
}

/** ``archive`` received, held to what the package names, unpacked, and put in place whole; or why it was not. */
async function place(archive: Archive, { folder, staging }: Places, part: Component, stop: AbortSignal): Promise<Failure | null> {
  try {
    await fs.promises.rm(staging, { recursive: true, force: true }); // of a process that ended before it was done
    await fs.promises.mkdir(staging, { mode: 0o700 });
    const [file, opened] = [path.join(staging, "archive.zip"), path.join(staging, "engine")];
    await fs.promises.writeFile(file, "", { mode: 0o600, flag: "wx" });
    const got = await receive(archive.url, file, archive.size, stop);
    if (got.size !== archive.size || got.sha256 !== archive.sha256) return "mismatch";
    await unpack(file, opened, part.kind === "weights" ? "" : part.name, stop);
    stop.throwIfAborted();
    if (look(opened, part).unready !== null) return "mismatch";
    await fs.promises.rename(opened, folder); // where none was: one with files in it is left as it is, and this fails
    return null;
  } catch (error) {
    stop.throwIfAborted();
    console.error("The optional component could not be downloaded:", error);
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
