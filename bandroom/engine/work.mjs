// The work kept with the song beside its events, as it is now and with no history of it, each row of a track by its
// id: the render each vocal track keeps (`renders`, one whole track each), what each vocal track was rendered with
// (`rendered_with`, one row per fact of a choice's files, kept when its render is replaced), whether each track the
// person switched is off (`mutes`, one row per track) and the agents' sing requests while they are of use, with what
// became of them (`sing_requests`, `sing_steps`); a deleted track's rows go with its event (core/events.py),
// in the work file (bandroom/db/schema.sql), read and written here only, with Node's own SQLite (node:sqlite). The host
// runs one action at a time on the work file Python opened for it (src/host.ts `work`; bandroom/engine/__init__.py:
// work_look, work_read, render_samples, render_evidence, keep_render, keep_mutes, ask_sing, sing_step, sing_steps),
// holding the project's gate, with the project and the work already checked (bandroom/works.py `opened`), so nothing
// else changes the file meanwhile. The job names the `action`:
//
// - look: {revision, changes: {renders, mutes, requests, steps}}, the newest events revision and the newest row id of
//   those tables (an id is never used again, so a row put in place of another changes it; what a track was rendered
//   with changes only with its render): what a poll compares, nothing more;
// - read: in one read transaction, the newest events revision with what is kept at it: the render of each vocal track
//   ({id, track, input, identity, rate, hop, start, frames, sha256, made}: no provenance, evidence or samples, which no
//   read of the song uses); what each track was rendered with ({track, fact, value}, both JSON text, as kept); each
//   mute setting ({track, muted}); of the sing requests, the newest of each vocal track with its steps ({id, track,
//   input, agent, made, revision, steps: {step: {detail (JSON text), made}}}); and the changes as `look` gives them.
//   What the rows mean, and which mutes apply, is decided in Python from the state at that revision (core/vocals.py);
// - samples {renders: [id]}: {renders: [{id, sha256, size}]}, then each render's samples in that order; MISSING when
//   one is not kept (a render another took the place of included);
// - evidence {renders: [id]}: {renders: [{id, evidence (its JSON text)}]}; MISSING when one is not kept;
// - store, with everything in the input (a render's row and evidence grow with the song): one line of JSON
//   {revision, render: row, finished?: {request, detail, made}}, then the render's samples, as many as the row names.
//   Kept in place of the track's render, with each fact of what it was rendered with (the row's `known`: {fact: value})
//   in place of the track's fact of that name, only when the newest events revision is still the one it was decided at
//   (CONFLICT otherwise: a track deleted meanwhile never gets its render back); with `finished`, the request's finished
//   step is kept in the same write, only when it was claimed and not yet finished (TAKEN otherwise); {render: id};
// - mute {revision, mutes: [{track, muted}]}: each track's setting, kept the same way, all or none; {mutes: the newest
//   row id};
// - ask {revision, before, request: {track, input, agent, made}}: kept the same way, and with it the other requests of
//   that vocal track are let go, but those made at `before` or later (the call that asked one may still wait for how
//   it ends) and the track's newest claimed one while it is not finished (a page may still be rendering it); {request:
//   id};
// - step {request, step, detail, made, needs: [step], unless: [step]}: the step is kept only when the request has every
//   step of `needs` and none of `unless` (TAKEN otherwise; MISSING when there is no such request), decided in the same
//   write transaction as the insert, so of two steps that exclude each other one is kept; {step: id};
// - steps {request}: {request: {id, track, input, agent, made, revision}, steps: {step: {detail, made}}}; MISSING
//   when there is no such request;
// - unasked: every sing request let go, of a copy of the work made to be a backup (bandroom/works.py), so no request is
//   in a backup, or taken up again in a work put in place from one; {}.
//
// A write tells for certain that nothing was kept (CONFLICT, NOT_WRITTEN, TAKEN) only when it failed before asking for
// its commit; a failure from there on leaves whether it was kept unknown (1). Every known outcome is thrown as a
// WorkExit with its status; the cause of any other failure goes to this process's error output. Nothing here decides
// what a row means.

const CONFLICT = 5; // the events moved on since the write was decided
const MISSING = 6; // a sung line asked for is not kept
const NOT_WRITTEN = 7; // a write failed before its commit was asked for: nothing was kept (the cause on stderr)
const TAKEN = 8; // a request's step is not open: a step it needs is missing, or one it excludes was kept before
const WRITES = new Set(["store", "mute", "ask", "step", "unasked"]);
let committing = false; // from here a failed write may have been kept: any failure is then left uncertain (1)

class WorkExit extends Error {
  constructor(status) {
    super(`The work's store ended with ${status}`);
    this.name = "WorkExit";
    this.status = status;
  }
}

const revisionOf = (db) => db.prepare("SELECT COALESCE(MAX(revision), 0) AS revision FROM events").get().revision;
const changesOf = (db) => ({
  renders: db.prepare("SELECT COALESCE(MAX(id), 0) AS id FROM renders").get().id,
  mutes: db.prepare("SELECT COALESCE(MAX(id), 0) AS id FROM mutes").get().id,
  requests: db.prepare("SELECT COALESCE(MAX(id), 0) AS id FROM sing_requests").get().id,
  steps: db.prepare("SELECT COALESCE(MAX(id), 0) AS id FROM sing_steps").get().id,
});

function stepsOf(db, request) {
  const steps = {};
  for (const { step, detail, made } of db.prepare("SELECT step, detail, made FROM sing_steps WHERE request = ? ORDER BY id").all(request)) {
    steps[step] = { detail, made };
  }
  return steps;
}

// A read made in one transaction, so every part of it is of the same database state.
function reading(db, read) {
  db.exec("BEGIN");
  try {
    return read();
  } finally {
    db.exec("COMMIT");
  }
}

// A write in one immediate transaction, kept only while the events are still at `revision` (when one is given: a
// request's step is decided against the request, not the events): rolled back otherwise.
function writing(db, revision, write) {
  db.exec("BEGIN IMMEDIATE");
  try {
    if (revision !== null && revisionOf(db) !== revision) throw new WorkExit(CONFLICT);
    const out = write();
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
    const renders = db.prepare("SELECT id, track, input, identity, rate, hop, start, frames, sha256, made FROM renders ORDER BY id").all();
    const known = db.prepare("SELECT track, fact, value FROM rendered_with ORDER BY id").all();
    const mutes = db.prepare("SELECT track, muted FROM mutes ORDER BY id").all();
    const requests = db.prepare(
      "SELECT id, track, input, agent, made, revision FROM sing_requests " +
      "WHERE id IN (SELECT MAX(id) FROM sing_requests GROUP BY track) ORDER BY id",
    ).all().map((request) => ({ ...request, steps: stepsOf(db, request.id) }));
    return {
      revision, renders, known, mutes: mutes.map(({ track, muted }) => ({ track, muted: muted === 1 })), requests,
      changes: changesOf(db),
    };
  });
}

function samples(db, job) {
  return reading(db, () => {
    const query = db.prepare("SELECT sha256, samples FROM renders WHERE id = ?");
    return job.renders.map((id) => {
      const row = query.get(id);
      if (!row) throw new WorkExit(MISSING);
      return { id, sha256: row.sha256, bytes: row.samples };
    });
  });
}

function evidence(db, job) {
  return reading(db, () => {
    const query = db.prepare("SELECT evidence FROM renders WHERE id = ?");
    return {
      renders: job.renders.map((id) => {
        const row = query.get(id);
        if (!row) throw new WorkExit(MISSING);
        return { id, evidence: row.evidence };
      }),
    };
  });
}

// Whether `request` may take `step` now: it is there, has every step of `needs` and none of `unless`.
function open(db, request, needs, unless) {
  if (!db.prepare("SELECT id FROM sing_requests WHERE id = ?").get(request)) throw new WorkExit(MISSING);
  const steps = stepsOf(db, request);
  if (needs.some((step) => !(step in steps)) || unless.some((step) => step in steps)) throw new WorkExit(TAKEN);
}

const insertStep = (db, request, step, detail, made) =>
  Number(db.prepare("INSERT INTO sing_steps (request, step, detail, made) VALUES (?, ?, ?, ?)").run(request, step, detail, made).lastInsertRowid);

// The render's samples come with its row, made from them in the same call (bandroom/core/singing.py `kept`), and so do
// the facts of what it was rendered with (the row's `known`): only how many samples there are is checked here.
function store(db, job, input) {
  const bytes = input ?? new Uint8Array(0);
  const end = bytes.indexOf(0x0a);
  if (end < 0) throw new Error("The render's row is not in the input");
  const { revision, render: r, finished = null } = JSON.parse(Buffer.from(bytes.subarray(0, end)).toString("utf8"));
  const samples = bytes.subarray(end + 1);
  if (samples.length !== r.frames * r.hop * 4) throw new Error("The samples are not as many as the row names");
  return writing(db, revision, () => {
    if (finished) open(db, finished.request, ["claimed"], ["finished"]);
    const render = Number(db.prepare(
      "INSERT OR REPLACE INTO renders (track, input, identity, rate, hop, start, frames, sha256, provenance, evidence, made, revision, samples) " +
      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    ).run(
      r.track, r.input, r.identity, r.rate, r.hop, r.start, r.frames, r.sha256, r.provenance, r.evidence, r.made, revision, samples,
    ).lastInsertRowid);
    const fact = db.prepare("INSERT OR REPLACE INTO rendered_with (track, fact, value) VALUES (?, ?, ?)");
    for (const [name, value] of Object.entries(r.known)) fact.run(r.track, name, value);
    if (finished) insertStep(db, finished.request, "finished", finished.detail, finished.made);
    return { render };
  });
}

function ask(db, job) {
  const r = job.request;
  return writing(db, job.revision, () => {
    // `made` is UTC to the millisecond in one width (bandroom/core/events.py utc_now): as text, in the order of time
    const gone = db.prepare(
      "SELECT id FROM sing_requests r WHERE track = ? AND made < ? AND NOT (" +
      "r.id IS (SELECT MAX(s.request) FROM sing_steps s JOIN sing_requests c ON c.id = s.request WHERE c.track = r.track AND s.step = 'claimed') " +
      "AND NOT EXISTS (SELECT 1 FROM sing_steps WHERE request = r.id AND step = 'finished'))",
    ).all(r.track, job.before);
    const steps = db.prepare("DELETE FROM sing_steps WHERE request = ?");
    const asked = db.prepare("DELETE FROM sing_requests WHERE id = ?");
    for (const { id } of gone) {
      steps.run(id);
      asked.run(id);
    }
    return {
      request: Number(db.prepare("INSERT INTO sing_requests (track, input, agent, made, revision) VALUES (?, ?, ?, ?, ?)")
        .run(r.track, r.input, r.agent, r.made, job.revision).lastInsertRowid),
    };
  });
}

function step(db, job) {
  return writing(db, null, () => {
    open(db, job.request, job.needs, job.unless);
    return { step: insertStep(db, job.request, job.step, job.detail, job.made) };
  });
}

function steps(db, job) {
  return reading(db, () => {
    const request = db.prepare("SELECT id, track, input, agent, made, revision FROM sing_requests WHERE id = ?").get(job.request);
    if (!request) throw new WorkExit(MISSING);
    return { request, steps: stepsOf(db, job.request) };
  });
}

function mute(db, job) {
  return writing(db, job.revision, () => {
    const set = db.prepare("INSERT OR REPLACE INTO mutes (track, muted, revision) VALUES (?, ?, ?)");
    let last = 0;
    for (const { track, muted } of job.mutes) last = Number(set.run(track, muted ? 1 : 0, job.revision).lastInsertRowid);
    return { mutes: last };
  });
}

function unasked(db) {
  return writing(db, null, () => {
    db.exec("DELETE FROM sing_steps; DELETE FROM sing_requests");
    return {};
  });
}

const ACTIONS = { look, read, samples, evidence, store, mute, ask, step, steps, unasked };

/** One action of the store on `db` (an open node:sqlite database), its job and its input bytes: {json} or, for
 * samples, {json, bytes}. */
export function act(db, job, input) {
  committing = false;
  const action = ACTIONS[job.action];
  if (!action) throw new Error(`no action ${job.action}`);
  try {
    db.exec("PRAGMA busy_timeout = 5000");
    const out = action(db, job, input);
    if (job.action !== "samples") return { json: out };
    return {
      json: { renders: out.map(({ id, sha256: digest, bytes }) => ({ id, sha256: digest, size: bytes.length })) },
      bytes: Buffer.concat(out.map(({ bytes }) => bytes)),
    };
  } catch (error) {
    if (error instanceof WorkExit) throw error;
    console.error(error); // the original cause, for this process's log
    // a read that failed, or a write that may have been kept, is a failure (1); a write that never reached its commit
    // kept nothing, and says so
    throw new WorkExit(WRITES.has(job.action) && !committing ? NOT_WRITTEN : 1);
  }
}
