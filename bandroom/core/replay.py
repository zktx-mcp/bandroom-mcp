"""Replay: rebuild state from the event log, starting at the nearest checkpoint."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from bandroom.core.state import REVERTED, STATE_FORMAT, apply_event, clone, empty_state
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
    rows = conn.execute(sql + " ORDER BY seq", args).fetchall()
    events = [(row["seq"], row["actor"], row["type"], json.loads(row["payload"])) for row in rows]
    # A going-back event needs the state of an earlier seq. Keep those states as the pass reaches them, so the
    # log is walked once however often it goes back (replaying it again for each one grows without bound).
    last_use = {payload["to_seq"]: seq for seq, _, type_, payload in events if type_ == REVERTED}
    kept: dict[int, dict[str, Any]] = {state["seq"]: clone(state)} if state["seq"] in last_use else {}

    def earlier(seq: int) -> dict[str, Any]:
        # A state from before this pass began (it started at a checkpoint, or is catching up) is replayed on its own.
        return clone(kept[seq]) if seq in kept else replay(conn, upto=seq)

    for seq, actor, type_, payload in events:
        apply_event(state, seq, actor, type_, payload, state_at=earlier)
        if type_ == REVERTED and last_use[payload["to_seq"]] == seq:
            kept.pop(payload["to_seq"], None)  # nothing later goes back there
        if seq in last_use:
            kept[seq] = clone(state)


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
