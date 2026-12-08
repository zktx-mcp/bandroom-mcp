-- One database per project folder.

CREATE TABLE meta (
  key    TEXT PRIMARY KEY,
  value  TEXT NOT NULL
);

-- The source of truth. Rows are only ever inserted.
CREATE TABLE events (
  revision      INTEGER PRIMARY KEY,      -- 1, 2, 3 ... without gaps
  ts       TEXT    NOT NULL,         -- UTC, ISO-8601
  author    TEXT    NOT NULL,         -- agent id, "human" or "system"
  type     TEXT    NOT NULL,
  target   TEXT,                     -- "Drums@A", "Piano", "gm.cello@1", "structure"
  payload  TEXT    NOT NULL,         -- canonical JSON
  v        INTEGER NOT NULL DEFAULT 1  -- payload schema version
);

CREATE TRIGGER events_no_update BEFORE UPDATE ON events
BEGIN
  SELECT RAISE(ABORT, 'events are append-only');
END;

CREATE TRIGGER events_no_delete BEFORE DELETE ON events
BEGIN
  SELECT RAISE(ABORT, 'events are append-only');
END;

-- Replay cache. Safe to delete at any time.
CREATE TABLE checkpoints (
  revision     INTEGER PRIMARY KEY,
  format  INTEGER NOT NULL,          -- state format version; mismatches are ignored
  state   TEXT    NOT NULL           -- canonical JSON
);
