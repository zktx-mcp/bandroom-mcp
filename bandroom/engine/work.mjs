// The work kept with the song beside its events: the sung lines the person accepted (`renders`) and the mutes they set
// (`mutes`), in the project database (bandroom/db/schema.sql), read and written here only, with Node's own SQLite
// (node:sqlite). The server runs it as `node work.mjs <job>` (bandroom/engine/__init__.py: work_look, work_read,
// render_samples, keep_render, keep_mutes), the job one JSON argument with the project folder (`root`), its log as the
// server opened it (`log`: its path and [device, inode], as resources.mjs takes them) and the `action`:
//
// - look: {revision, changes: {renders, mutes}}, the newest events revision and the newest row id of each table: what
//   a poll compares, nothing more;
// - read: in one read transaction, the newest events revision with what is kept at it: of the sung lines, the newest
//   row of each lyrics part, track and input, the whole key a line is chosen by ({id, lyrics, track, input, rate, hop,
//   start, frames, sha256, provenance (its JSON text, as kept), made}, no samples);
//   of the mutes, the newest setting of each key ({kind, key, muted}); and the changes as `look` gives them. Which line
//   a part plays, and which mutes apply, is decided in Python from the state at that revision (core/vocals.py);
// - samples {renders: [id]}: one line of JSON {renders: [{id, sha256, size}]}, then each line's samples in that order;
//   MISSING when one is not kept;
// - store {revision, render} with the samples on stdin: the line is kept only when the newest events revision is still
//   the one it was decided at (CONFLICT otherwise) and its samples are the ones the row names; {render: id};
// - mute {revision, mutes: [{kind, key, muted}]}: kept the same way, all or none; {mutes: the newest row id}.
//
// The project: the folder must hold the log the server opened before the database is opened, once it is open, and
// again before a write is committed or what was read is told (REPLACED otherwise; a write is rolled back). The tables
// are the schema's (bandroom/db/schema.sql); a database without them fails as any other read or write does. A write
// tells for certain that nothing was kept (CONFLICT, REPLACED, NOT_WRITTEN) only when it failed before asking for its
// commit; a failure from there on, its answer included, leaves whether it was kept unknown (1). Nothing here decides
// what a row means.

import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { REPLACED, sameProject } from "./resources.mjs";

const CONFLICT = 5; // the events moved on since the write was decided
const MISSING = 6; // a sung line asked for is not kept
const NOT_WRITTEN = 7; // a write failed before its commit was asked for: nothing was kept (the cause on stderr)
let committing = false; // from here a failed write may have been kept: any failure is then left uncertain (exit 1)

const job = JSON.parse(process.argv[2]);
const sha256 = (bytes) => createHash("sha256").update(bytes).digest("hex");

class Exit extends Error {
  constructor(status) {
    super(`exit ${status}`);
    this.status = status;
  }
}

function same() {
  if (!sameProject(job.log)) throw new Exit(REPLACED);
}

const revisionOf = (db) => db.prepare("SELECT COALESCE(MAX(revision), 0) AS revision FROM events").get().revision;
const changesOf = (db) => ({
  renders: db.prepare("SELECT COALESCE(MAX(id), 0) AS id FROM renders").get().id,
  mutes: db.prepare("SELECT COALESCE(MAX(id), 0) AS id FROM mutes").get().id,
});

// A read made in one transaction, so every part of it is of the same database state.
function reading(db, read) {
  db.exec("BEGIN");
  try {
    return read();
  } finally {
    db.exec("COMMIT");
  }
}

// A write in one immediate transaction, kept only while the events are still at `revision` and the folder still holds
// the project: rolled back otherwise.
function writing(db, revision, write) {
  db.exec("BEGIN IMMEDIATE");
  try {
    if (revisionOf(db) !== revision) throw new Exit(CONFLICT);
    const out = write();
    same();
    committing = true;
    db.exec("COMMIT");
    return out;
  } catch (error) {
    try {
      db.exec("ROLLBACK");
    } catch (cleanup) {
      console.error("Rolling the write back failed too:", cleanup); // the first failure is still the one told
    }
    throw error;
  }
}

function look(db) {
  return reading(db, () => ({ revision: revisionOf(db), changes: changesOf(db) }));
}

function read(db) {
  return reading(db, () => {
    const revision = revisionOf(db);
    const renders = db.prepare(
      "SELECT id, lyrics, track, input, rate, hop, start, frames, sha256, provenance, made FROM renders " +
      "WHERE id IN (SELECT MAX(id) FROM renders GROUP BY lyrics, track, input) ORDER BY id",
    ).all();
    const mutes = db.prepare("SELECT kind, key, muted FROM mutes WHERE id IN (SELECT MAX(id) FROM mutes GROUP BY kind, key) ORDER BY id").all();
    return { revision, renders, mutes: mutes.map(({ kind, key, muted }) => ({ kind, key, muted: muted === 1 })), changes: changesOf(db) };
  });
}

function samples(db) {
  return reading(db, () => {
    const query = db.prepare("SELECT sha256, samples FROM renders WHERE id = ?");
    return job.renders.map((id) => {
      const row = query.get(id);
      if (!row) throw new Exit(MISSING);
      return { id, sha256: row.sha256, bytes: row.samples };
    });
  });
}

function store(db) {
  const bytes = readFileSync(0);
  const r = job.render;
  if (bytes.length !== r.frames * r.hop * 4 || sha256(bytes) !== r.sha256) throw new Error("The samples are not the ones the row names");
  return writing(db, job.revision, () => {
    const done = db.prepare(
      "INSERT INTO renders (lyrics, track, input, identity, rate, hop, start, frames, sha256, provenance, made, revision, samples) " +
      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    ).run(r.lyrics, r.track, r.input, r.identity, r.rate, r.hop, r.start, r.frames, r.sha256, r.provenance, r.made, job.revision, bytes);
    return { render: Number(done.lastInsertRowid) };
  });
}

function mute(db) {
  return writing(db, job.revision, () => {
    const insert = db.prepare("INSERT INTO mutes (kind, key, muted, revision) VALUES (?, ?, ?, ?)");
    let last = 0;
    for (const { kind, key, muted } of job.mutes) last = Number(insert.run(kind, key, muted ? 1 : 0, job.revision).lastInsertRowid);
    return { mutes: last };
  });
}

const ACTIONS = { look, read, samples, store, mute };

let db;
try {
  const action = ACTIONS[job.action];
  if (!action) throw new Error(`no action ${job.action}`);
  same(); // the file is there and is the project's before it is opened, so opening it makes none
  db = new DatabaseSync(job.log.path);
  db.exec("PRAGMA busy_timeout = 5000");
  same();
  const out = action(db);
  if (action !== store && action !== mute) same(); // a write looked last before its commit
  if (job.action === "samples") {
    process.stdout.write(JSON.stringify({ renders: out.map(({ id, sha256, bytes }) => ({ id, sha256, size: bytes.length })) }) + "\n");
    for (const { bytes } of out) process.stdout.write(bytes);
  } else process.stdout.write(JSON.stringify(out));
} catch (error) {
  if (error instanceof Exit) process.exitCode = error.status;
  else {
    console.error(error); // the original cause, for the server's log
    // a read that failed, or a write that may have been kept, is a failure (1); a write that never reached its commit
    // kept nothing, and says so
    process.exitCode = (job.action === "store" || job.action === "mute") && !committing ? NOT_WRITTEN : 1;
  }
} finally {
  try {
    db?.close();
  } catch (cleanup) {
    console.error("Closing the database failed:", cleanup); // told with, not instead of, what happened before
    process.exitCode ||= 1;
  }
}
