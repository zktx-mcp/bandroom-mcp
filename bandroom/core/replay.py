"""Replay: rebuild state from the event log, starting at the nearest checkpoint."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from bandroom.core.fold import apply_rows
from bandroom.core.state import PAYLOAD_VERSION, STATE_FORMAT, empty_state
from bandroom.errors import BandroomError
from bandroom.jsonutil import canonical_json


def replay(conn: sqlite3.Connection, *, upto: int | None = None, use_checkpoints: bool = True) -> dict[str, Any]:
    """Return the state after event ``upto`` (latest when None)."""
    # A checkpoint may stand in for the early events, so the whole log is checked here, not only the rows read.
    _refuse_newer(conn.execute("SELECT revision, v FROM events WHERE v > ? ORDER BY revision LIMIT 1", (PAYLOAD_VERSION,)).fetchone())
    state = _load_checkpoint(conn, upto) if use_checkpoints else None
    if state is None:
        state = empty_state()
    apply_from(conn, state, upto=upto)
    return state


def apply_from(conn: sqlite3.Connection, state: dict[str, Any], *, upto: int | None = None) -> None:
    """Apply events after ``state['revision']`` (through ``upto``) to ``state`` in place."""
    sql = "SELECT revision, author, type, payload, v FROM events WHERE revision > ?"
    args: list[Any] = [state["revision"]]
    if upto is not None:
        sql += " AND revision <= ?"
        args.append(upto)
    found = conn.execute(sql + " ORDER BY revision", args).fetchall()
    _refuse_newer(next((r for r in found if r["v"] > PAYLOAD_VERSION), None))
    rows = [(r["revision"], r["author"], r["type"], json.loads(r["payload"])) for r in found]
    apply_rows(state, rows, earlier=lambda revision: replay(conn, upto=revision))


def save_checkpoint(conn: sqlite3.Connection, state: dict[str, Any]) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO checkpoints (revision, format, state) VALUES (?, ?, ?)",
        (state["revision"], STATE_FORMAT, canonical_json(state)),
    )


def _load_checkpoint(conn: sqlite3.Connection, upto: int | None) -> dict[str, Any] | None:
    sql = "SELECT state FROM checkpoints WHERE format = ?"
    args: list[Any] = [STATE_FORMAT]
    if upto is not None:
        sql += " AND revision <= ?"
        args.append(upto)
    row = conn.execute(sql + " ORDER BY revision DESC LIMIT 1", args).fetchone()
    return json.loads(row["state"]) if row else None


def _refuse_newer(row: Any) -> None:
    if row is None:
        return
    raise BandroomError(
        "NEWER_PROJECT",
        f"Revision {row['revision']} was recorded by a newer Bandroom (payload version {row['v']}; this one reads up to {PAYLOAD_VERSION})",
        where=f"revision {row['revision']}",
        hint="Update Bandroom, then restart the AI app and the studio so they run the new version.",
    )
