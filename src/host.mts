// The host: every input and output of Bandroom's Python goes through here, through the module the loader registers as
// `bandroom_host` (src/python.mts); its one caller is bandroom/host.py. What to read, write, keep or refuse is decided in
// Python. A failure is told back as it happened ({kind, ...}), and never judged here.
//
// One rule decides how a call is made. What this computer completes in place (a look at or a change of a file or a
// folder, an SQLite statement, the project's gate, one action of the work's own store or one job of an engine reader) is
// answered at once (`call`). What waits on anything outside this process (the network, a child process) is a promise
// Python awaits (`callAsync`): Node's event loop keeps serving meanwhile, and the wait ends when Node's own I/O does.
// Python runs one request at a time (src/python.mts), and no awaited call is made while the project's gate is held, so
// the gate is only ever held for what completes in place.

import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath, pathToFileURL } from "node:url";
import { receive } from "./download.mjs";
import { prepareVocalEngine, vocalEngine, prepareAnalysis, analysis, type Analysis, type System } from "./engine.mjs";

/** The package's own folder (dist/..): Bandroom's Python, its engine files and the studio's page are found from it. */
export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

type Args = Record<string, unknown>;
type Op = (args: Args, data: Uint8Array | undefined) => unknown;
type AsyncOp = (args: Args, data: Uint8Array | undefined) => Promise<unknown>;

/** A call's answer: JSON text, bytes, both (JSON text, then bytes), or how it failed (JSON text). */
export type Reply = ["json", string] | ["bytes", Uint8Array] | ["both", string, Uint8Array] | ["error", string];

class Both {
  constructor(readonly json: unknown, readonly bytes: Uint8Array) {}
}

// SQLite's primary result codes, by number, as Python names them (sqlite3's sqlite_errorname); and the messages SQLite
// gives them, for an error that comes without its code.
const SQLITE_NAMES: Record<number, string> = {
  1: "SQLITE_ERROR", 5: "SQLITE_BUSY", 6: "SQLITE_LOCKED", 8: "SQLITE_READONLY", 10: "SQLITE_IOERR", 11: "SQLITE_CORRUPT",
  13: "SQLITE_FULL", 14: "SQLITE_CANTOPEN", 19: "SQLITE_CONSTRAINT", 26: "SQLITE_NOTADB",
};
const SQLITE_MESSAGES: Array<[RegExp, number]> = [
  [/file is not a database/, 26], [/database is locked/, 5], [/unable to open database file/, 14], [/readonly database/, 8],
  [/database disk image is malformed/, 11], [/disk I\/O error/, 10],
];

interface Failure {
  name?: unknown;
  code?: unknown;
  errcode?: unknown;
  message?: unknown;
  path?: unknown;
  status?: unknown;
}

/** How a call failed, as Python takes it (bandroom/host.py): a file system or process error with its code, an SQLite
 * error with its result code's name, a known outcome of the work's store (its status), what the network did not give,
 * or anything else with its message. */
function failure(error: unknown): string {
  const e = (error ?? {}) as Failure;
  const message = typeof e.message === "string" ? e.message : String(error);
  if (e.name === "WorkExit" && typeof e.status === "number") return JSON.stringify({ kind: "work", status: e.status, message });
  if (e.name === "NetworkError") return JSON.stringify({ kind: "network", message });
  if (e.code === "ERR_SQLITE_ERROR") {
    const errcode = typeof e.errcode === "number" ? e.errcode : SQLITE_MESSAGES.find(([pattern]) => pattern.test(message))?.[1];
    const primary = errcode === undefined ? undefined : errcode & 0xff;
    const name = primary === undefined ? null : SQLITE_NAMES[primary] ?? `SQLITE_${primary}`;
    return JSON.stringify({ kind: "sqlite", name, message }); // SQLite's own message ("no such table: work"), not errstr's generic one
  }
  if (typeof e.code === "string" && /^E[A-Z0-9]+$/.test(e.code)) {
    return JSON.stringify({ kind: "os", code: e.code, message, path: typeof e.path === "string" ? e.path : null });
  }
  return JSON.stringify({ kind: "host", message });
}

type Kind = "file" | "dir" | "link" | "other";

function kindOf(entry: { isFile(): boolean; isDirectory(): boolean; isSymbolicLink(): boolean }): Kind {
  return entry.isFile() ? "file" : entry.isDirectory() ? "dir" : entry.isSymbolicLink() ? "link" : "other";
}

/** A file's identity, size, times and kind, the large numbers as decimal text (nothing rounded). */
function statOf(found: fs.BigIntStats) {
  return {
    dev: String(found.dev), ino: String(found.ino), links: Number(found.nlink), size: Number(found.size), mtime_ns: String(found.mtimeNs),
    ctime_ns: String(found.ctimeNs), mode: Number(found.mode), kind: kindOf(found),
  };
}

function writeAll(fd: number, data: Uint8Array): void {
  for (let at = 0; at < data.length;) at += fs.writeSync(fd, data, at, data.length - at);
}

interface Statement {
  all(...values: unknown[]): Array<Record<string, unknown>>;
  run(...values: unknown[]): { changes: number | bigint; lastInsertRowid: number | bigint };
}

const databases = new Map<number, DatabaseSync>();
let nextDatabase = 1;

function database(handle: unknown): DatabaseSync {
  const db = databases.get(handle as number);
  if (db === undefined) throw new Error(`No database is open as ${String(handle)}`);
  return db;
}

function statement(handle: unknown, sql: unknown): Statement {
  return database(handle).prepare(sql as string) as unknown as Statement;
}

/** Statement values as SQLite takes them: a whole number as an integer, whatever its size in JavaScript. */
function bound(params: unknown): unknown[] {
  return ((params ?? []) as unknown[]).map((value) => (typeof value === "number" && Number.isInteger(value) ? BigInt(value) : value));
}

/** The project's gate: one lock this process holds on the project's gate database while it acts on the work, entered
 * again by the same process without waiting (a count). */
let gate: { file: string; db: DatabaseSync; depth: number } | null = null;

/** The engine files the host runs in its own process, loaded with it: the work's own store (bandroom/engine/work.mjs)
 * and the reader of resources/ (resources.mjs); and which build of the singing engine is this computer's
 * (engine/vocal/system.mjs). */
interface Engine {
  vocal: System;
  core: {
    unpack(bytes: Uint8Array): { size: number; offset: number; bytes: Uint8Array };
    presets(bytes: Uint8Array, offset?: number): unknown;
  };
  work: { act(db: DatabaseSync, job: unknown, input: Uint8Array | undefined): { json: unknown; bytes?: Uint8Array } };
  resources: { observe(job: unknown): unknown; soundfonts(job: unknown): unknown; voice(job: unknown): unknown };
}
let engine: Engine | null = null;

function loaded(): Engine {
  if (engine === null) throw new Error("The engine files are not loaded");
  return engine;
}

/** A child process talked to in turns (bandroom/host.py Exchange): what it wrote not yet taken, in the pieces it came
 * in, what it said on its error output, whether its output closed, how it ended, and why it could not be started or
 * written to. */
interface Session {
  child: ChildProcessWithoutNullStreams;
  out: Buffer[];
  err: Buffer[];
  ended: boolean;
  exit: { status: number | null; signal: string | null } | null;
  failed: Error | null;
  waiting: (() => void) | null;
  /** For a child no request waits on (session_start's `quiet`): starts its silence over. */
  heard: (() => void) | null;
}

const sessions = new Map<number, Session>();
let nextSession = 1;

/** Studio takes streaming messages. MCP gets one completed run, including a failure to launch. */
type ChildNews = (completion?: Reply) => void | Promise<void>;
let onNews: ChildNews = () => {};

export function onSessionNews(listener: ChildNews): void {
  onNews = listener;
}

function sessionOf(id: unknown): Session {
  const session = sessions.get(id as number);
  if (session === undefined) throw new Error(`No child process is open as ${String(id)}`);
  return session;
}

function woken(session: Session): void {
  const wake = session.waiting;
  session.waiting = null;
  wake?.();
  if (session.heard !== null) {
    session.heard();
    onNews();
  }
}

/** How many bytes the session's child wrote that are not yet taken. */
function written(session: Session): number {
  return session.out.reduce((sum, piece) => sum + piece.length, 0);
}

/** How many of them its next line takes, the newline included; null while no newline came. */
function lineSize(session: Session): number | null {
  let before = 0;
  for (const piece of session.out) {
    const at = piece.indexOf(0x0a);
    if (at >= 0) return before + at + 1;
    before += piece.length;
  }
  return null;
}

/** The next ``size`` of them, or all there are when fewer. The pieces are joined here, as they are taken, and not as
 * they come: that would copy all that came of a large file again for each of its pieces. */
function taken(session: Session, size: number): Uint8Array {
  if (session.failed !== null && written(session) === 0) throw session.failed;
  const out = Buffer.concat(session.out);
  session.out = [out.subarray(size)];
  return out.subarray(0, size);
}

/** Until ``ready`` holds for the session, or its output closed. */
function until(session: Session, ready: () => boolean): Promise<void> {
  return new Promise((resolve) => {
    const look = () => {
      if (ready() || session.ended) resolve();
      else session.waiting = look;
    };
    look();
  });
}

/** ``work``, given up after ``seconds`` (ETIMEDOUT, as Python's TimeoutError); without seconds, as long as it takes. */
function within<T>(seconds: unknown, work: Promise<T>): Promise<T> {
  if (typeof seconds !== "number") return work;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(Object.assign(new Error("The child process did not answer in time"), { code: "ETIMEDOUT" })), Math.max(0, seconds * 1000));
    work.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (error: unknown) => {
        clearTimeout(timer);
        reject(error);
      },
    );
  });
}

/** Remove a staged file a failed call leaves; a failure to remove it is told on the error output, after the first. */
function dropStaged(staged: string): void {
  try {
    fs.unlinkSync(staged);
  } catch (cleanup) {
    console.error(`Could not remove ${staged}:`, cleanup); // the first failure is still the one told
  }
}

const OPS: Record<string, Op> = {
  // --- files and folders ---
  lstat: ({ path: p }) => {
    const found = fs.lstatSync(p as string, { bigint: true, throwIfNoEntry: false });
    return found === undefined ? null : statOf(found);
  },
  stat: ({ path: p }) => {
    const found = fs.statSync(p as string, { bigint: true, throwIfNoEntry: false });
    return found === undefined ? null : statOf(found);
  },
  list: ({ path: p }) => fs.readdirSync(p as string, { withFileTypes: true }).map((entry) => [entry.name, kindOf(entry)]),
  read: ({ path: p, offset, size, nofollow }) => {
    const fd = fs.openSync(p as string, fs.constants.O_RDONLY | (nofollow === true ? fs.constants.O_NOFOLLOW : 0));
    try {
      if (typeof offset !== "number") return fs.readFileSync(fd);
      const want = size as number;
      const buffer = Buffer.alloc(want);
      let got = 0;
      while (got < want) {
        const n = fs.readSync(fd, buffer, got, want - got, offset + got);
        if (n === 0) break;
        got += n;
      }
      return buffer.subarray(0, got);
    } finally {
      fs.closeSync(fd);
    }
  },
  stage: ({ folder, name, mode }, data) => {
    for (let tries = 0; ; tries += 1) {
      const staged = path.join(folder as string, `.${name as string}.${randomBytes(6).toString("hex")}.tmp`);
      let fd: number;
      try {
        fd = fs.openSync(staged, fs.constants.O_WRONLY | fs.constants.O_CREAT | fs.constants.O_EXCL, 0o600);
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code === "EEXIST" && tries < 8) continue;
        throw error;
      }
      let open = true;
      try {
        if (data !== undefined) writeAll(fd, data);
        if (typeof mode === "number") fs.fchmodSync(fd, mode);
        fs.fsyncSync(fd);
        open = false;
        fs.closeSync(fd);
      } catch (error) {
        if (open) {
          try {
            fs.closeSync(fd);
          } catch (cleanup) {
            console.error(`Could not close ${staged}:`, cleanup);
          }
        }
        dropStaged(staged);
        throw error;
      }
      return staged;
    }
  },
  link: ({ from, to }) => {
    fs.linkSync(from as string, to as string);
    return null;
  },
  rename: ({ from, to }) => {
    fs.renameSync(from as string, to as string);
    return null;
  },
  unlink: ({ path: p }) => {
    fs.unlinkSync(p as string);
    return null;
  },
  rmtree: ({ path: p }) => {
    fs.rmSync(p as string, { recursive: true, force: true, maxRetries: 5 }); // a child just killed may still be writing in it
    return null;
  },
  mkdir: ({ path: p, parents }) => {
    fs.mkdirSync(p as string, { recursive: parents === true });
    return null;
  },
  realpath: ({ path: p }) => fs.realpathSync.native(p as string),
  sync: ({ path: p }) => {
    const fd = fs.openSync(p as string, fs.constants.O_RDONLY);
    try {
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    return null;
  },

  // --- this process ---
  env: ({ name }) => process.env[name as string] ?? null,
  cwd: () => process.cwd(),
  node: () => process.execPath,
  root: () => ROOT,
  /** The singing engine of this computer as it is now: where it is, why it is not ready, and what it says of itself. */
  vocal_engine: () => vocalEngine(ROOT, loaded().vocal),
  analysis: ({ task }) => analysis(ROOT, loaded().vocal, task as Analysis),
  start_analysis: (args) => {
    stopping.throwIfAborted();
    // Keep termination handling through the queued completion, including Python's scratch cleanup.
    const shutdown = () => {
      void stopEngineDownload();
      process.stdin.destroy();
    };
    process.once("SIGTERM", shutdown);
    process.once("SIGINT", shutdown);
    void callAsync("run", JSON.stringify({ ...args, stopOnClose: true }))
      .then(onNews)
      .catch((error: unknown) => console.error("Could not finish analysis:", error))
      .finally(() => {
        process.off("SIGTERM", shutdown);
        process.off("SIGINT", shutdown);
      });
    return null;
  },
  // Python checks consent for the offered pins. Claim the transfers here and release its queue.
  download_singing_engine: () => background(prepareVocalEngine(ROOT, loaded().vocal, closing.signal)),
  download_analysis: ({ task, hashes }) => {
    for (const done of prepareAnalysis(ROOT, loaded().vocal, task as Analysis, hashes as string[], closing.signal)) background(done);
    return null;
  },

  // --- SQLite ---
  db_open: ({ path: p, readonly }) => {
    const db = new DatabaseSync(p as string, { readOnly: readonly === true });
    const handle = nextDatabase++;
    databases.set(handle, db);
    return handle;
  },
  db_script: ({ handle, sql }) => {
    database(handle).exec(sql as string);
    return null;
  },
  db_rows: ({ handle, sql, params }) => {
    const rows = statement(handle, sql).all(...bound(params));
    for (const row of rows) {
      for (const value of Object.values(row)) {
        if (value instanceof Uint8Array) throw new Error("A BLOB is read by the work's store only");
      }
    }
    return rows;
  },
  db_run: ({ handle, sql, params }) => {
    const done = statement(handle, sql).run(...bound(params));
    return { changes: Number(done.changes), last: Number(done.lastInsertRowid) };
  },
  db_close: ({ handle }) => {
    const db = database(handle);
    databases.delete(handle as number);
    db.close();
    return null;
  },

  // --- the project's gate ---
  gate_enter: ({ path: p, timeout }) => {
    if (gate !== null) {
      if (gate.file !== p) throw new Error(`The gate of ${gate.file} is held, not that of ${String(p)}`);
      gate.depth += 1;
      return gate.depth;
    }
    const db = new DatabaseSync(p as string);
    try {
      db.exec(`PRAGMA busy_timeout = ${Math.max(0, Math.round((timeout as number) * 1000))}`);
      db.exec("BEGIN IMMEDIATE");
    } catch (error) {
      db.close();
      throw error;
    }
    gate = { file: p as string, db, depth: 1 };
    return 1;
  },
  gate_exit: () => {
    if (gate === null) throw new Error("No gate is held");
    gate.depth -= 1;
    if (gate.depth > 0) return gate.depth;
    const held = gate;
    gate = null;
    try {
      held.db.exec("ROLLBACK"); // nothing is written in it: the lock is all it is for
    } finally {
      held.db.close();
    }
    return 0;
  },

  // --- the engine files run here ---
  work: ({ handle, job }, data) => {
    const out = loaded().work.act(database(handle), job, data);
    return out.bytes === undefined ? out.json : new Both(out.json, out.bytes);
  },
  rmidi: (_, data) => {
    const { size, offset, bytes } = loaded().core.unpack(data!);
    return new Both({ size, offset }, bytes);
  },
  presets: ({ job }, data) => loaded().core.presets(data!, (job as { offset?: number }).offset),
  resources: ({ job }) => loaded().resources.observe(job),
  soundfonts: ({ job }) => loaded().resources.soundfonts(job),
  voice: ({ job }) => loaded().resources.voice(job),

  // --- a child process talked to in turns: started and stopped at once, each turn awaited (ASYNC_OPS) ---
  /** With ``quiet``, a child no request waits on: Python is told when it has news (onSessionNews) and takes it with
   * session_take, and one that writes nothing for that many seconds is stopped. */
  session_start: ({ argv, env, cwd, quiet }) => {
    const [command, ...rest] = argv as string[];
    const child = spawn(command, rest, {
      stdio: ["pipe", "pipe", "pipe"],
      env: env === undefined || env === null ? process.env : (env as NodeJS.ProcessEnv),
      cwd: typeof cwd === "string" ? cwd : undefined,
    });
    const id = nextSession++;
    const session: Session = { child, out: [], err: [], ended: false, exit: null, failed: null, waiting: null, heard: null };
    sessions.set(id, session);
    if (typeof quiet === "number") {
      let silence: NodeJS.Timeout | undefined;
      session.heard = () => {
        clearTimeout(silence);
        if (session.ended || session.exit !== null) return;
        silence = setTimeout(() => {
          session.failed ??= Object.assign(new Error(`It wrote nothing for ${quiet} seconds`), { code: "ETIMEDOUT" });
          child.kill("SIGKILL");
        }, quiet * 1000);
      };
      session.heard();
    }
    child.on("error", (error) => {
      session.failed ??= error; // it could not be started: told by the turn that waits on it
      session.ended = true;
      woken(session);
    });
    child.stdout.on("data", (chunk: Buffer) => {
      session.out.push(chunk);
      woken(session);
    });
    child.stdout.on("close", () => {
      session.ended = true;
      woken(session);
    });
    // What a quiet child says of itself goes to this process's own error output as it says it, however it ends.
    child.stderr.on("data", (chunk: Buffer) => (typeof quiet === "number" ? process.stderr.write(chunk) : session.err.push(chunk)));
    child.stdin.on("error", () => {}); // a child that stopped reading: told by the write that failed, or by how it ended
    child.on("exit", (status, sig) => {
      session.exit = { status, signal: sig };
      woken(session);
    });
    return id;
  },
  /** Every whole line the child wrote that is not yet taken, and, once it ended, how. */
  session_take: ({ id }) => {
    const session = sessionOf(id);
    const lines: string[] = [];
    for (let size = lineSize(session); size !== null; size = lineSize(session)) lines.push(Buffer.from(taken(session, size)).toString("utf8"));
    const ended = session.ended && (session.exit !== null || session.failed !== null);
    return { lines, ended, status: session.exit?.status ?? null, failed: session.failed?.message ?? null };
  },
  session_kill: ({ id }) => {
    const session = sessions.get(id as number);
    if (session !== undefined) {
      sessions.delete(id as number);
      if (session.exit === null && session.failed === null) session.child.kill("SIGKILL");
    }
    return null;
  },

  // --- what a command leaves running (src/main.mts) ---
  serve: ({ kind, settings }) => {
    serving = { kind: kind as string, settings: (settings ?? {}) as Record<string, unknown> };
    return null;
  },
};

const ASYNC_OPS: Record<string, AsyncOp> = {
  /** ``argv`` run with ``data`` on its input, to its end, or killed when ``timeout`` seconds pass: {status, signal,
   * timed_out, stderr}, then its output. */
  run: ({ argv, timeout, env, cwd, stopOnClose }, data) =>
    new Promise((resolve, reject) => {
      const stop = stopOnClose ? closing.signal : undefined;
      stop?.throwIfAborted();
      const [command, ...rest] = argv as string[];
      const child = spawn(command, rest, {
        stdio: ["pipe", "pipe", "pipe"],
        env: env === undefined || env === null ? process.env : (env as NodeJS.ProcessEnv),
        cwd: typeof cwd === "string" ? cwd : undefined,
      });
      const out: Buffer[] = [];
      const err: Buffer[] = [];
      const halt = () => { child.kill("SIGKILL"); };
      stop?.addEventListener("abort", halt, { once: true });
      let timedOut = false;
      const timer = typeof timeout === "number" ? setTimeout(() => {
        timedOut = true;
        halt();
      }, Math.max(1, Math.ceil(timeout * 1000))) : undefined;
      child.stdout.on("data", (chunk: Buffer) => out.push(chunk));
      child.stderr.on("data", (chunk: Buffer) => err.push(chunk));
      child.stdin.on("error", () => {}); // a child that stopped reading: told by how it ended
      child.once("error", (error) => {
        clearTimeout(timer);
        reject(error);
      });
      child.once("close", (status, sig) => {
        stop?.removeEventListener("abort", halt);
        clearTimeout(timer);
        resolve(new Both({ status, signal: sig, timed_out: timedOut, stderr: Buffer.concat(err).toString("utf8") }, Buffer.concat(out)));
      });
      child.stdin.end(data ?? new Uint8Array(0));
    }),

  /** ``url`` received into a new temporary file of its own in ``folder``: {staged, size, sha256}, or {staged, size,
   * over}; no temporary file is left when it fails. */
  download: async ({ url, folder, name, limit }) => {
    const staged = OPS.stage({ folder, name, mode: null }, undefined) as string;
    try {
      return { staged, ...(await receive(url as string, staged, limit as number)) };
    } catch (error) {
      dropStaged(staged);
      throw error;
    }
  },

  session_write: async ({ id, timeout }, data) => {
    const session = sessionOf(id);
    await within(timeout, new Promise<void>((resolve, reject) => {
      if (session.failed !== null) {
        reject(session.failed);
        return;
      }
      session.child.stdin.write(data ?? new Uint8Array(0), (error) => (error ? reject(session.failed ?? error) : resolve()));
    }));
    return null;
  },
  /** Its next line (the newline included), or what it wrote after the last one when its output closed: empty when
   * nothing is left. */
  session_line: async ({ id, timeout }) => {
    const session = sessionOf(id);
    await within(timeout, until(session, () => lineSize(session) !== null));
    return taken(session, lineSize(session) ?? written(session));
  },
  /** Its next ``size`` bytes, fewer only when its output closed first. */
  session_read: async ({ id, size, timeout }) => {
    const session = sessionOf(id);
    await within(timeout, until(session, () => written(session) >= (size as number)));
    return taken(session, size as number);
  },
  /** Its input closed, and how it ended once it did: {status, signal, stderr}. */
  session_close: async ({ id, timeout }) => {
    const session = sessionOf(id);
    session.child.stdin.end();
    await within(timeout, new Promise<void>((resolve) => {
      if (session.exit !== null || session.failed !== null) resolve();
      else session.child.once("exit", () => resolve());
    }));
    if (session.exit === null) throw session.failed ?? new Error("The child process did not end");
    sessions.delete(id as number);
    return { status: session.exit.status, signal: session.exit.signal, stderr: Buffer.concat(session.err).toString("utf8") };
  },
};

/** What the command Python ran left for this process to serve once it returned (bandroom/host.py serve), if anything. */
export interface Serving {
  kind: string;
  settings: Record<string, unknown>;
}
let serving: Serving | null = null;

export function served(): Serving | null {
  return serving;
}

/** Load what the host runs in this process beside its own calls (the engine files). */
export async function initHost(): Promise<void> {
  const file = (name: string) => pathToFileURL(path.join(ROOT, "bandroom", "engine", name)).href;
  engine = {
    core: (await import(file("core.mjs"))) as Engine["core"],
    work: (await import(file("work.mjs"))) as Engine["work"],
    resources: (await import(file("resources.mjs"))) as Engine["resources"],
    vocal: (await import(pathToFileURL(path.join(ROOT, "engine", "vocal", "system.mjs")).href)) as Engine["vocal"],
  };
}

// Only the server which claimed the download has cleanup to wait for. Stop accepting starts even during shutdown.
const closing = new AbortController();
export const stopping = closing.signal;
const downloading = new Set<Promise<void>>();

function background(done: Promise<void> | undefined): null {
  if (done) {
    downloading.add(done);
    void done.catch((err: unknown) => console.error("Could not prepare optional components:", err))
      .finally(() => downloading.delete(done));
  }
  return null;
}

export async function stopEngineDownload(): Promise<void> {
  closing.abort();
  if (!downloading.size) return;
  // Allow the worker, staging files and lock to be released without stranding a closing app on stalled I/O.
  const limit = setTimeout(() => {
    console.error("Timed out cleaning up optional downloads");
    process.exit(1);
  }, 5000);
  try {
    await Promise.allSettled(downloading);
  } finally {
    clearTimeout(limit);
  }
}

/** Bytes as Python takes them: a plain Uint8Array over the same memory. Pyodide converts a typed array by the name of
 * its constructor and knows no subclass of one, so Node's Buffer, which file reads, child processes and the work's
 * store give, is refused ("Unknown typed array type 'Buffer'"). */
function plain(bytes: Uint8Array): Uint8Array {
  return new Uint8Array(bytes.buffer, bytes.byteOffset, bytes.byteLength);
}

/** What a call gave, as Python takes it: every reply with bytes, alone or after JSON, gives them as ``plain`` makes
 * them. */
function reply(out: unknown): Reply {
  if (out instanceof Both) return ["both", JSON.stringify(out.json), plain(out.bytes)];
  if (out instanceof Uint8Array) return ["bytes", plain(out)];
  return ["json", JSON.stringify(out ?? null)];
}

/** One host call from Python that this computer completes in place: ``args`` as JSON text, ``data`` the bytes it
 * writes or sends, when any. */
export function call(name: string, args: string, data?: Uint8Array): Reply {
  try {
    const op = OPS[name];
    if (op === undefined) throw new Error(`There is no host call ${name}`);
    return reply(op(JSON.parse(args) as Args, data ?? undefined));
  } catch (error) {
    return ["error", failure(error)];
  }
}

/** One host call from Python that waits on something outside this process, for Python to await: as ``call`` takes and
 * answers it. None is made while the project's gate is held. */
export async function callAsync(name: string, args: string, data?: Uint8Array): Promise<Reply> {
  try {
    const op = ASYNC_OPS[name];
    if (op === undefined) throw new Error(`There is no awaited host call ${name}`);
    if (gate !== null) throw new Error(`${name} waits outside this process, and is not made while the project's gate is held`);
    return reply(await op(JSON.parse(args) as Args, data ?? undefined));
  } catch (error) {
    return ["error", failure(error)];
  }
}
