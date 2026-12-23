-- One database per work file: the project's active work (Work/work.bandroom) and each of its backups.

PRAGMA user_version = 1;  -- the schema's version; it starts counting at the first release

-- Which work this file is: one row, stamped when the file is put in place as the active work (bandroom/works.py).
-- A backup keeps the row of the work it was made of; a copy put in place again gets a new one.
CREATE TABLE work (
  one    INTEGER PRIMARY KEY CHECK (one = 1),
  id     TEXT    NOT NULL,         -- random, new each time a file is put in place
  made   TEXT    NOT NULL,         -- UTC, ISO-8601: when it was put in place
  origin TEXT    NOT NULL          -- canonical JSON: {"kind": "new"}, {"kind": "draft"} or {"kind": "restored", "backup": file name}
);

-- The source of truth. Rows are only ever inserted.
CREATE TABLE events (
  revision INTEGER PRIMARY KEY,      -- 1, 2, 3 ... without gaps
  ts       TEXT    NOT NULL,         -- UTC, ISO-8601
  author   TEXT    NOT NULL,         -- agent id, "human" or "system"
  type     TEXT    NOT NULL,
  target   TEXT,                     -- "Drums@A", "Piano", "gm.cello@1", "structure"
  payload  TEXT    NOT NULL,         -- canonical JSON
  v        INTEGER NOT NULL DEFAULT 1  -- the payload's version; it starts counting at the first release
);

CREATE TRIGGER events_no_update BEFORE UPDATE ON events
BEGIN
  SELECT RAISE(ABORT, 'events are append-only');
END;

CREATE TRIGGER events_no_delete BEFORE DELETE ON events
BEGIN
  SELECT RAISE(ABORT, 'events are append-only');
END;

-- What the work keeps beside its events is its current value only, written only by engine/work.mjs: no history of it.
-- Every row id is new (AUTOINCREMENT, never used again), so a row put in place of another changes the newest id a poll
-- compares, and an id names one row as it was kept.

-- The render each lyrics part keeps: the waveform of the whole part, rests included, the last one kept for it, named
-- by the input it was rendered from (core.phrases.line_input) and the track it was fitted to. A new render of the part
-- takes its place (its row is replaced); whether the part plays it is decided from the events (the part's input as it
-- is now, on its track), never from this table alone.
CREATE TABLE renders (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  lyrics     TEXT    NOT NULL UNIQUE, -- the lyrics part's name
  track      INTEGER NOT NULL,        -- the id of the track it was fitted to
  input      TEXT    NOT NULL,        -- sha256 of what the part was rendered from (core.phrases.line_input)
  identity   TEXT    NOT NULL,        -- sha256 of the render request before any prediction (core.singing.plan)
  rate       INTEGER NOT NULL,        -- samples per second of the voice
  hop        INTEGER NOT NULL,        -- samples per frame
  start      INTEGER NOT NULL,        -- the frame its first sound starts at, from the song's start
  frames     INTEGER NOT NULL,
  sha256     TEXT    NOT NULL,        -- of the samples: the result's own identity
  provenance TEXT    NOT NULL,        -- canonical JSON: voice, vocoder, lexicons, engine, the model files and files read
  evidence   TEXT    NOT NULL,        -- canonical JSON: each phrase's phonemes, frames, pitch and crop
  made       TEXT    NOT NULL,        -- UTC, ISO-8601
  revision   INTEGER NOT NULL,        -- the events revision it was decided at
  samples    BLOB    NOT NULL         -- frames * hop mono float32, little-endian
);

-- What each lyrics part was rendered with, apart from its render: for each voice, vocoder and lexicon a render of the
-- part was made with, each fact of their files as the newest render made with that choice found it (core/singing.py
-- `known`: a model or file by SHA-256, the engine, whether a predictor was there). Kept in the write that keeps a
-- render, and kept when another render takes that render's place, so a change to the files of a choice the part was
-- rendered with is told whenever the lyrics name that choice again (core/singing.py `changed_from`). One row per fact.
CREATE TABLE rendered_with (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  lyrics TEXT    NOT NULL,          -- the lyrics part's name
  fact   TEXT    NOT NULL,          -- canonical JSON: [the choice, what the lyrics named for it, where the fact is]
  value  TEXT    NOT NULL,          -- canonical JSON: the fact as that render found it
  UNIQUE (lyrics, fact)
);

-- An agent's request that the studio sing a lyrics part (the MCP tool sing), while it is of use: the part's input at the
-- revision it was asked at, and who asked. A studio page claims it, or the asking call withdraws it; once only
-- (sing_steps). The newest of each lyrics part is kept; an older one only while the call that asked it may still wait
-- for it, or while it is the part's newest claimed one and not finished (a page may be rendering it): the next request
-- for the part lets go of the others (engine/work.mjs `ask`). None is in a backup (bandroom/works.py): no request
-- outlives its work or is taken up in another.
CREATE TABLE sing_requests (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  lyrics   TEXT    NOT NULL,          -- the lyrics part's name
  input    TEXT    NOT NULL,          -- what the part was to be rendered from when asked (core.phrases.line_input)
  agent    TEXT    NOT NULL,          -- the asking agent's id
  made     TEXT    NOT NULL,          -- UTC, ISO-8601
  revision INTEGER NOT NULL           -- the events revision it was asked at
);

-- What happened to a request: claimed by a page, or withdrawn (exclusive), then finished with its outcome. Gone with
-- its request.
CREATE TABLE sing_steps (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  request INTEGER NOT NULL REFERENCES sing_requests (id),
  step    TEXT    NOT NULL CHECK (step IN ('claimed', 'withdrawn', 'finished')),
  detail  TEXT    NOT NULL,           -- canonical JSON: the outcome told with it
  made    TEXT    NOT NULL,           -- UTC, ISO-8601
  UNIQUE (request, step)
);

-- Which tracks (by id) and lyrics parts (by name) are switched off: one row per key, its setting now.
CREATE TABLE mutes (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  kind     TEXT    NOT NULL CHECK (kind IN ('track', 'lyrics')),
  key      TEXT    NOT NULL,
  muted    INTEGER NOT NULL CHECK (muted IN (0, 1)),
  revision INTEGER NOT NULL,        -- the events revision it was decided at
  UNIQUE (kind, key)
);
