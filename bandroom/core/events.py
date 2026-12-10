"""The event store: the only code that writes to the event log.

Appending validates the event against the current state, records it in a
``BEGIN IMMEDIATE`` transaction with ``revision = max + 1`` and applies it to the
cached state. Rejected events are never recorded.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bandroom.core import replay
from bandroom.core.rules import prepare
from bandroom.core.state import clone, state_hash
from bandroom.db import connect

@dataclass(frozen=True)
class Appended:
    revision: int
    target: str | None
    payload: dict[str, Any]
    before: dict[str, Any]  # the state the event was applied to, and the state it made: an answer about the change
    after: dict[str, Any]  # reads these, since another process may record more right after it


@dataclass(frozen=True)
class EventRow:
    revision: int
    ts: str
    author: str
    type: str
    target: str | None
    payload: dict[str, Any]


class EventStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._lock = threading.RLock()
        # The latest state, caught up with what other processes record: replaying the whole log on every read costs a
        # deep copy per revert in it, which grows with the log. A past state is replayed from the start.
        self._state = replay.replay(conn)

    @classmethod
    def open(cls, db_path: Path) -> EventStore:
        return cls(connect(db_path))

    def close(self) -> None:
        self.conn.close()

    # --- reading ---

    @property
    def state(self) -> dict[str, Any]:
        """A copy of the latest state (picks up events written by other processes)."""
        return self.state_at(None)

    def state_at(self, revision: int | None = None) -> dict[str, Any]:
        """A copy of the state after event ``revision``; the latest when None."""
        with self._lock:
            if revision is None:
                self._catch_up()
                return clone(self._state)
            return replay.replay(self.conn, upto=revision)

    def latest_revision(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(revision), 0) FROM events").fetchone()[0]

    def events(self, *, after: int = 0, until: int | None = None) -> list[EventRow]:
        """The events after revision ``after``, up to and including ``until`` when given."""
        sql = "SELECT revision, ts, author, type, target, payload FROM events WHERE revision > ? AND (? IS NULL OR revision <= ?) ORDER BY revision"
        return [
            EventRow(r["revision"], r["ts"], r["author"], r["type"], r["target"], json.loads(r["payload"]))
            for r in self.conn.execute(sql, (after, until, until))
        ]

    def outline(self) -> list[EventRow]:
        """Every event without what it wrote. Only revert events keep their payload: it says which revision they went to."""
        sql = "SELECT revision, ts, author, type, target, CASE WHEN type = 'reverted' THEN payload END AS payload FROM events ORDER BY revision"
        return [
            EventRow(r["revision"], r["ts"], r["author"], r["type"], r["target"], json.loads(r["payload"]) if r["payload"] else {})
            for r in self.conn.execute(sql)
        ]

    def state_hash(self) -> str:
        return state_hash(self.state)

    # --- writing ---

    def append(self, author: str, type_: str, payload: dict[str, Any], *, ts: str | None = None) -> Appended:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self._catch_up()
                state_at = lambda at: replay.replay(self.conn, upto=at)  # noqa: E731
                prepared = prepare(self._state, author, type_, payload, state_at=state_at)
                revision = prepared.after["revision"]
                self.conn.execute(
                    "INSERT INTO events (revision, ts, author, type, target, payload) VALUES (?, ?, ?, ?, ?, ?)",
                    (revision, ts or utc_now(), author, type_, prepared.target, prepared.recorded),
                )
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            # ``prepare`` made the new state from its own copy, so the one replaced belongs to no one else now
            before, self._state = self._state, prepared.after
            return Appended(revision, prepared.target, prepared.payload, before, clone(prepared.after))

    def _catch_up(self) -> None:
        """Apply events another process recorded since our cached state."""
        if self.latest_revision() != self._state["revision"]:
            replay.apply_from(self.conn, self._state)


def utc_now() -> str:
    """The time now, as recorded: UTC to the millisecond."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
