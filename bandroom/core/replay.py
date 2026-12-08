"""Replay: rebuild state from the event log, starting at the nearest checkpoint."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from bandroom.core.fold import apply_rows
from bandroom.core.state import STATE_FORMAT, empty_state
from bandroom.jsonutil import canonical_json


def replay(conn: sqlite3.Connection, *, upto: int | None = None, use_checkpoints: bool = True) -> dict[str, Any]:
    """Return the state after event ``upto`` (latest when None)."""
    state = _load_checkpoint(conn, upto) if use_checkpoints else None
    if state is None:
        state = empty_state()
    apply_from(conn, state, upto=upto)
    return state


def apply_from(conn: sqlite3.Connection, state: dict[str, Any], *, upto: int | None = None) -> None:
    """Apply events after ``state['seq']`` (through ``upto``) to ``state`` in place."""
    sql = "SELECT seq, actor, type, payload FROM events WHERE seq > ?"
    args: list[Any] = [state["seq"]]
    if upto is not None:
        sql += " AND seq <= ?"
        args.append(upto)
    rows = [(r["seq"], r["actor"], r["type"], json.loads(r["payload"])) for r in conn.execute(sql + " ORDER BY seq", args).fetchall()]
    apply_rows(state, rows, earlier=lambda seq: replay(conn, upto=seq))


def save_checkpoint(conn: sqlite3.Connection, state: dict[str, Any]) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO checkpoints (seq, format, state) VALUES (?, ?, ?)",
        (state["seq"], STATE_FORMAT, canonical_json(state)),
    )


def _load_checkpoint(conn: sqlite3.Connection, upto: int | None) -> dict[str, Any] | None:
    sql = "SELECT state FROM checkpoints WHERE format = ?"
    args: list[Any] = [STATE_FORMAT]
    if upto is not None:
        sql += " AND seq <= ?"
        args.append(upto)
    row = conn.execute(sql + " ORDER BY seq DESC LIMIT 1", args).fetchone()
    return json.loads(row["state"]) if row else None
