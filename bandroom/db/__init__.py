"""The project database: one SQLite file per project folder (see ``schema.sql``). Only ``create`` makes one, for a
project being made; every other reader opens the file that is there as it is (``open_existing``)."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path


def create(path: Path) -> sqlite3.Connection:
    """A new project database at ``path``, where none is yet (the draft log ``bandroom init`` fills, then puts in place):
    the schema, in write-ahead-log mode, which the file keeps from then on.

    The connection is in autocommit mode; writers open their own
    ``BEGIN IMMEDIATE`` transactions.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = _connection(sqlite3.connect(path, isolation_level=None, check_same_thread=False))
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript((resources.files("bandroom.db") / "schema.sql").read_text(encoding="utf-8"))
    return conn


def open_existing(path: Path) -> sqlite3.Connection:
    """The project database already at ``path``, opened as it is: a file that is not there is not made, and opening it
    gives it no schema and no change of journal mode (a project's database is in write-ahead-log mode from ``create``
    on; SQLite keeps its own side files beside it while it is open). Whether it holds a project, and why it cannot be
    read, is the opener's to judge (``EventStore.open``)."""
    uri = f"{path.absolute().as_uri()}?mode=rw"  # percent-escaped, so a '?', '#' or '%' in the path is part of it
    return _connection(sqlite3.connect(uri, uri=True, isolation_level=None, check_same_thread=False))


def has_events(conn: sqlite3.Connection) -> bool:
    """Whether the database holds the event log's table (``schema.sql``), as its schema says."""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'events'").fetchone() is not None


def _connection(conn: sqlite3.Connection) -> sqlite3.Connection:
    """The connection's own settings, none of them kept in the file: rows read by column name, foreign keys, and a
    wait for a writer in another process."""
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn
