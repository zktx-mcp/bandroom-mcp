"""Replay: rebuild state from the event log."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from bandroom.core.fold import apply_rows
from bandroom.core.state import empty_state


def replay(conn: sqlite3.Connection, *, upto: int | None = None) -> dict[str, Any]:
    """Return the state after event ``upto`` (latest when None)."""
    state = empty_state()
    apply_from(conn, state, upto=upto)
    return state


def apply_from(conn: sqlite3.Connection, state: dict[str, Any], *, upto: int | None = None) -> None:
    """Apply events after ``state['revision']`` (through ``upto``) to ``state`` in place."""
    sql = "SELECT revision, author, type, payload FROM events WHERE revision > ?"
    args: list[Any] = [state["revision"]]
    if upto is not None:
        sql += " AND revision <= ?"
        args.append(upto)
    rows = [(r["revision"], r["author"], r["type"], json.loads(r["payload"])) for r in conn.execute(sql + " ORDER BY revision", args)]
    apply_rows(state, rows, earlier=lambda revision: replay(conn, upto=revision))
