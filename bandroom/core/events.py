"""The event store: the only code that writes to the event log.

Appending validates the event against the current state, records it in a
``BEGIN IMMEDIATE`` transaction with ``seq = max + 1`` and applies it to the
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
    seq: int
    target: str | None
    payload: dict[str, Any]


@dataclass(frozen=True)
class EventRow:
    seq: int
    ts: str
    actor: str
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

    def state_at(self, seq: int | None = None) -> dict[str, Any]:
        with self._lock:
            if seq is None:
                self._catch_up()
                return clone(self._state)
            return replay.replay(self.conn, upto=seq)

    def latest_seq(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0]

    def events(self, *, after: int = 0, limit: int | None = None) -> list[EventRow]:
        sql = "SELECT seq, ts, actor, type, target, payload FROM events WHERE seq > ? ORDER BY seq"
        args: list[Any] = [after]
        if limit is not None:
            sql += " LIMIT ?"
            args.append(limit)
        return [
            EventRow(r["seq"], r["ts"], r["actor"], r["type"], r["target"], json.loads(r["payload"]))
            for r in self.conn.execute(sql, args)
        ]

    def outline(self) -> list[EventRow]:
        """Every event without what it wrote. Only going-back events keep their payload: it says where they went."""
        sql = "SELECT seq, ts, actor, type, target, CASE WHEN type = 'reverted' THEN payload END AS payload FROM events ORDER BY seq"
        return [
            EventRow(r["seq"], r["ts"], r["actor"], r["type"], r["target"], json.loads(r["payload"]) if r["payload"] else {})
            for r in self.conn.execute(sql)
        ]

    def state_hash(self) -> str:
        return state_hash(self.state)

    # --- writing ---

    def append(self, actor: str, type_: str, payload: dict[str, Any], *, ts: str | None = None) -> Appended:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self._catch_up()
                target, normalized = prepare(self._state, actor, type_, payload)
                seq = self.latest_seq() + 1
                self.conn.execute(
                    "INSERT INTO events (seq, ts, actor, type, target, payload, v) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (seq, ts or _now(), actor, type_, target, canonical_json(normalized), PAYLOAD_VERSION),
                )
                new_state = clone(self._state)
                apply_event(new_state, seq, actor, type_, normalized, state_at=lambda at: replay.replay(self.conn, upto=at))
                if self.checkpoint_every and seq % self.checkpoint_every == 0:
                    replay.save_checkpoint(self.conn, new_state)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            self._state = new_state
            return Appended(seq, target, normalized)

    def _catch_up(self) -> None:
        """Apply events another process recorded since our cached state."""
        if self.latest_seq() != self._state["seq"]:
            replay.apply_from(self.conn, self._state)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
