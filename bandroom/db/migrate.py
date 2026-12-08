"""SQLite connection and schema migrations (tracked with PRAGMA user_version)."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

MIGRATIONS = ["001_init.sql"]


def connect(path: Path) -> sqlite3.Connection:
    """Open the project database, creating and migrating it if needed.

    The connection is in autocommit mode; writers open their own
    ``BEGIN IMMEDIATE`` transactions.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    schema_dir = resources.files("bandroom.db") / "schema"
    for version, name in enumerate(MIGRATIONS, start=1):
        if version <= current:
            continue
        sql = (schema_dir / name).read_text(encoding="utf-8")
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in _split_sql(sql):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {version}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


def _split_sql(sql: str) -> list[str]:
    """Split a schema file into statements, keeping trigger bodies intact."""
    statements: list[str] = []
    buf: list[str] = []
    for line in sql.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        buf.append(line)
        candidate = "\n".join(buf)
        if stripped.endswith(";") and sqlite3.complete_statement(candidate):
            statements.append(candidate)
            buf = []
    if buf:
        statements.append("\n".join(buf))
    return statements
