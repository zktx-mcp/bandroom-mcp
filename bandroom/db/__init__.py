"""The project database: one SQLite file per project folder (see ``schema.sql``)."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path


def connect(path: Path) -> sqlite3.Connection:
    """Open the project database, creating it if it is new.

    The connection is in autocommit mode; writers open their own
    ``BEGIN IMMEDIATE`` transactions.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'events'").fetchone() is None:
        conn.executescript((resources.files("bandroom.db") / "schema.sql").read_text(encoding="utf-8"))
    return conn
