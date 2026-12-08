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
from bandroom.core.state import apply_event, clone, state_hash
from bandroom.db import connect
from bandroom.jsonutil import canonical_json

PAYLOAD_VERSION = 1
DEFAULT_CHECKPOINT_EVERY = 200


@dataclass(frozen=True)
class Appended:
    revision: int
    target: str | None
    payload: dict[str, Any]


@dataclass(frozen=True)
class EventRow:
    revision: int
    ts: str
    author: str
    type: str
    target: str | None
    payload: dict[str, Any]


class EventStore:
    def __init__(self, conn: sqlite3.Connection, *, checkpoint_every: int = DEFAULT_CHECKPOINT_EVERY):
        self.conn = conn
        self.checkpoint_every = checkpoint_every
        self._lock = threading.RLock()
        self._state = replay.replay(conn)

    @classmethod
    def open(cls, db_path: Path, **kwargs: Any) -> EventStore:
        return cls(connect(db_path), **kwargs)

    def close(self) -> None:
        self.conn.close()

    # --- reading ---

    @property
    def state(self) -> dict[str, Any]:
        """A copy of the latest state (picks up events written by other processes)."""
        with self._lock:
            self._catch_up()
            return clone(self._state)

    def state_at(self, revision: int | None = None) -> dict[str, Any]:
        with self._lock:
            if revision is None:
                self._catch_up()
                return clone(self._state)
            return replay.replay(self.conn, upto=revision)

    def latest_revision(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(revision), 0) FROM events").fetchone()[0]

    def events(self, *, after: int = 0, limit: int | None = None) -> list[EventRow]:
        sql = "SELECT revision, ts, author, type, target, payload FROM events WHERE revision > ? ORDER BY revision"
        args: list[Any] = [after]
        if limit is not None:
            sql += " LIMIT ?"
            args.append(limit)
        return [
            EventRow(r["revision"], r["ts"], r["author"], r["type"], r["target"], json.loads(r["payload"]))
            for r in self.conn.execute(sql, args)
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
                target, normalized = prepare(self._state, author, type_, payload)
                revision = self.latest_revision() + 1
                self.conn.execute(
                    "INSERT INTO events (revision, ts, author, type, target, payload, v) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (revision, ts or _now(), author, type_, target, canonical_json(normalized), PAYLOAD_VERSION),
                )
                new_state = clone(self._state)
                apply_event(new_state, revision, author, type_, normalized, state_at=lambda at: replay.replay(self.conn, upto=at))
                if self.checkpoint_every and revision % self.checkpoint_every == 0:
                    replay.save_checkpoint(self.conn, new_state)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            self._state = new_state
            return Appended(revision, target, normalized)

    def _catch_up(self) -> None:
        """Apply events another process recorded since our cached state."""
        if self.latest_revision() != self._state["revision"]:
            replay.apply_from(self.conn, self._state)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
