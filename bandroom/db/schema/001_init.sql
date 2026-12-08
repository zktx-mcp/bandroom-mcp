-- One database per project folder, so there is no project_id column.

CREATE TABLE meta (
  key    TEXT PRIMARY KEY,
  value  TEXT NOT NULL
);

-- The source of truth. Rows are only ever inserted.
CREATE TABLE events (
  seq      INTEGER PRIMARY KEY,      -- 1, 2, 3 ... without gaps
  ts       TEXT    NOT NULL,         -- UTC, ISO-8601
  actor    TEXT    NOT NULL,         -- resource id, "human" or "system"
  type     TEXT    NOT NULL,
  target   TEXT,                     -- "Drums@A", "R1", "keys.rhodes@1"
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
  seq     INTEGER PRIMARY KEY,
  format  INTEGER NOT NULL,          -- state format version; mismatches are ignored
  state   TEXT    NOT NULL           -- canonical JSON
);
