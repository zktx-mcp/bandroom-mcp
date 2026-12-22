-- One database per project folder.

PRAGMA user_version = 1;  -- the schema's version; it starts counting at the first release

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

-- Sung lines the person accepted in the studio, kept with the work and written only by engine/work.mjs. A row names
-- the lyrics part and the sung input it was made from; which row a part plays is decided from the events (the newest
-- row whose input is the part's current one), never from this table alone. Every row is kept, so undo finds it again.
CREATE TABLE renders (
  id         INTEGER PRIMARY KEY,
  lyrics     TEXT    NOT NULL,        -- the lyrics part's name
  track      INTEGER NOT NULL,        -- the id of the track it was fitted to
  input      TEXT    NOT NULL,        -- sha256 of the sung input (core.lyrics.sung_input): what it was made from
  identity   TEXT    NOT NULL,        -- sha256 of the whole request the page ran (core.singing.request)
  rate       INTEGER NOT NULL,        -- samples per second of the voice
  hop        INTEGER NOT NULL,        -- samples per frame
  start      INTEGER NOT NULL,        -- the frame the line starts at, from the song's start
  frames     INTEGER NOT NULL,
  sha256     TEXT    NOT NULL,        -- of the samples: the result's own identity
  provenance TEXT    NOT NULL,        -- canonical JSON: voice, vocoder, engine, the model files and files read
  made       TEXT    NOT NULL,        -- UTC, ISO-8601
  revision   INTEGER NOT NULL,        -- the events revision it was decided at
  samples    BLOB    NOT NULL         -- frames * hop mono float32, little-endian
);

-- Which tracks (by id) and lyrics parts (by name) the person switched off. Rows are only inserted; the newest row of
-- a key is its setting.
CREATE TABLE mutes (
  id       INTEGER PRIMARY KEY,
  kind     TEXT    NOT NULL CHECK (kind IN ('track', 'lyrics')),
  key      TEXT    NOT NULL,
  muted    INTEGER NOT NULL CHECK (muted IN (0, 1)),
  revision INTEGER NOT NULL         -- the events revision it was decided at
);

CREATE TRIGGER renders_no_update BEFORE UPDATE ON renders
BEGIN
  SELECT RAISE(ABORT, 'renders are kept as made');
END;

CREATE TRIGGER renders_no_delete BEFORE DELETE ON renders
BEGIN
  SELECT RAISE(ABORT, 'renders are kept as made');
END;

CREATE TRIGGER mutes_no_update BEFORE UPDATE ON mutes
BEGIN
  SELECT RAISE(ABORT, 'mutes are only inserted');
END;

CREATE TRIGGER mutes_no_delete BEFORE DELETE ON mutes
BEGIN
  SELECT RAISE(ABORT, 'mutes are only inserted');
END;
