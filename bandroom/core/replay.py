"""Replay: rebuild state from the event log."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from bandroom.core.fold import apply_rows
from bandroom.core.state import empty_state

if TYPE_CHECKING:
    from bandroom.host import Db


@dataclass(frozen=True)
class EventRow:
    revision: int
    ts: str
    author: str
    type: str
    target: str | None
    payload: dict[str, Any]


def read_rows(conn: Db, *, after: int = 0, until: int | None = None, payload_of: tuple[str, ...] | None = None) -> list[EventRow]:
    """The recorded events after revision ``after``, up to and including ``until`` when given, in revision order, each
    with its payload decoded. With ``payload_of``, only events of those types are read with their payload; the rest
    carry an empty one."""
    payload = "payload" if payload_of is None else f"CASE WHEN type IN ({', '.join('?' * len(payload_of))}) THEN payload END AS payload"
    sql = f"SELECT revision, ts, author, type, target, {payload} FROM events WHERE revision > ? AND (? IS NULL OR revision <= ?) ORDER BY revision"
    return [
        EventRow(r["revision"], r["ts"], r["author"], r["type"], r["target"], json.loads(r["payload"]) if r["payload"] else {})
        for r in conn.execute(sql, (*(payload_of or ()), after, until, until))
    ]


def replay(conn: Db, *, upto: int | None = None) -> dict[str, Any]:
    """Return the state after event ``upto`` (latest when None)."""
    state = empty_state()
    apply_from(conn, state, upto=upto)
    return state


def apply_from(conn: Db, state: dict[str, Any], *, upto: int | None = None) -> None:
    """Apply events after ``state['revision']`` (through ``upto``) to ``state`` in place."""
    rows = [(row.revision, row.author, row.type, row.payload) for row in read_rows(conn, after=state["revision"], until=upto)]
    apply_rows(state, rows, earlier=lambda revision: replay(conn, upto=revision))
