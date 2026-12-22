"""The event store: the only code that writes to the event log.

Appending validates the event against the current state, records it in a
``BEGIN IMMEDIATE`` transaction with ``revision = max + 1`` and applies it to the
cached state. Rejected events are never recorded.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from bandroom.core import replay
from bandroom.core.replay import EventRow
from bandroom.core.rules import prepare
from bandroom.core.state import REVERTED, clone, main_agent, state_hash
from bandroom import db
from bandroom.errors import BandroomError

# The log as ``outline`` gives it keeps only these events' payloads: a revert's says which revision it went to.
OUTLINE_PAYLOADS = (REVERTED,)

@dataclass(frozen=True)
class Appended:
    revision: int
    type: str
    target: str | None
    payload: dict[str, Any]
    before: dict[str, Any]  # the state the event was applied to, and the state it made: an answer about the change
    after: dict[str, Any]  # reads these, since another process may record more right after it
    log: list[EventRow]  # the log (``outline``) the event was decided on, with the event itself last
    reached: Callable[[tuple[Any, ...]], bool] | None  # which kept things the call reached, as the rules decided it from what it gave


Decide = Callable[[list[EventRow], dict[str, Any]], dict[str, Any]]


class EventStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._lock = threading.RLock()
        # The latest state, caught up with what other processes record: replaying the whole log on every read costs a
        # deep copy per revert in it, which grows with the log. A past state is replayed from the start.
        self._state = replay.replay(conn)
        # The log file this store reads, by device and inode, as it was when opened (``open``); None when not known.
        # The connection stays on that file whatever its folder is called later.
        self.log_file: tuple[int, int] | None = None

    @classmethod
    def create(cls, db_path: Path) -> EventStore:
        """A new, empty log at ``db_path`` for a project being made (``project._first_events``): the only opener that
        makes a database."""
        store = cls(db.create(db_path))
        found = os.stat(db_path)
        store.log_file = (found.st_dev, found.st_ino)
        return store

    @classmethod
    def open(cls, db_path: Path) -> EventStore:
        """The log of the project already at ``db_path``, as it is: opening it never makes the file or gives it a schema.
        Its identity (``log_file``) is the file's as found before connecting, and the file the path names once the log
        is replayed must still be that one (``project_at``): PROJECT_REPLACED otherwise, so a song read from one file
        never takes another file's identity. A file that holds no created song (no event table, or no song and main
        agent recorded: an empty log too) is BAD_EVENT_LOG, and so is one that cannot be read, with why (``_not_read``);
        the file is left as it is. The connection is closed whenever the log is not opened."""
        conn: sqlite3.Connection | None = None
        try:
            found = os.stat(db_path)
            conn = db.open_existing(db_path)
            if not db.has_events(conn):
                raise _not_a_project_log(db_path, "it holds no event log")
            store = cls(conn)
            store.log_file = (found.st_dev, found.st_ino)
            store.project_at(db_path, where="project")
            if store._state.get("song") is None or main_agent(store._state) is None:
                raise _not_a_project_log(db_path, "it holds no song made by bandroom init")
        except BaseException as exc:
            if conn is not None:
                conn.close()
            if isinstance(exc, (OSError, sqlite3.Error)):
                raise _not_read(db_path, exc) from exc
            raise
        return store

    def log_at(self, db_path: Path) -> list[int] | None:
        """The log this store reads, as [device, inode], when ``db_path`` names that very file now; None when it names
        another file or none (its folder was moved or swapped while this store was open), so what is kept beside
        ``db_path`` is not this log's project. A lookup that fails otherwise shows neither, and is raised as it is."""
        try:
            found = os.stat(db_path)
        except FileNotFoundError:
            return None
        here = (found.st_dev, found.st_ino)
        return list(here) if self.log_file is not None and here == self.log_file else None

    def project_at(self, db_path: Path, *, where: str) -> list[int]:
        """The project this store reads, as [device, inode], which must be the log ``db_path`` names now (``log_at``):
        what is kept beside it (settings, the selection, soundfonts, exports, listening) is then this project's.
        PROJECT_REPLACED when it is not, so nothing is read from or written to another project's folder for this one.
        A lookup that fails otherwise is raised as it is: it shows neither."""
        here = self.log_at(db_path)
        if here is None:
            raise BandroomError(
                "PROJECT_REPLACED", "This folder no longer holds the project that was opened here", where=where,
                hint="Projects were moved or swapped while Bandroom had this one open. Nothing was read or changed in the folder's "
                     "project now. Tell the person: restarting Bandroom (the AI app's server, or the studio) in that folder opens it.",
            )
        return here

    @property
    def project(self) -> list[int] | None:
        """The project this store reads, as a page or a permission names it: its log, [device, inode]; None when not
        known."""
        return list(self.log_file) if self.log_file is not None else None

    def shown_here(self, shown: Any, *, hint: str) -> None:
        """A request the studio page made on the song of project ``shown`` (the project that song came with) is of this
        store's project only when ``shown`` is its log (``project``): a song of another project, served at this address
        before, holds that project's own track ids, tags and bars. PROJECT_REPLACED otherwise (``hint``: what was not
        done)."""
        if shown != self.project:
            raise BandroomError("PROJECT_REPLACED", "The studio page shows another project than the one this studio has open",
                                where="project", hint=hint)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> EventStore:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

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

    def state_of(self, revision: int) -> dict[str, Any]:
        """A copy of the state after event ``revision``, which another read (the work's, ``engine.work_read``) was made
        at: the cached latest state when it is that one, else replayed to it. A revision past what this log holds is
        not guessed at: the log is caught up first, and one it still does not hold is BAD_EVENT_LOG."""
        with self._lock:
            self._catch_up()
            if revision == self._state["revision"]:
                return clone(self._state)
            if not 0 <= revision < self._state["revision"]:
                raise BandroomError("BAD_EVENT_LOG", f"The log holds no revision {revision}", where="revision", hint="Read again.")
            return replay.replay(self.conn, upto=revision)

    def latest_revision(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(revision), 0) FROM events").fetchone()[0]

    def events(self, *, after: int = 0, until: int | None = None) -> list[EventRow]:
        """The events after revision ``after``, up to and including ``until`` when given."""
        return replay.read_rows(self.conn, after=after, until=until)

    def outline(self, *, after: int = 0, until: int | None = None) -> list[EventRow]:
        """The events after revision ``after`` (up to and including ``until`` when given) without what they wrote, but
        for ``OUTLINE_PAYLOADS``."""
        return replay.read_rows(self.conn, after=after, until=until, payload_of=OUTLINE_PAYLOADS)

    def read(self) -> tuple[list[EventRow], dict[str, Any]]:
        """The log (``outline``) and a copy of the state after it, from one read: an answer made of both reads them
        here, so another process recording in between cannot set them apart."""
        with self._lock:
            self._catch_up()
            return self.outline(until=self._state["revision"]), clone(self._state)

    def state_hash(self) -> str:
        return state_hash(self.state)

    # --- writing ---

    def append(self, author: str, type_: str, payload: dict[str, Any] | Decide, *, ts: str | None = None) -> Appended:
        """Record an event. ``payload`` may be a function that decides it from the log (``outline``) and the state as
        they are inside the transaction, for an event whose content depends on what was recorded before it (a step
        through the history): nothing recorded meanwhile by another process can make it stale. What is handed back
        (``Appended``) is of that one read: the log, the state before and the state after."""
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self._catch_up()
                log = self.outline()
                if callable(payload):
                    payload = payload(log, self._state)
                state_at = lambda at: replay.replay(self.conn, upto=at)  # noqa: E731
                prepared = prepare(self._state, author, type_, payload, state_at=state_at)
                revision = prepared.after["revision"]
                ts = ts or utc_now()
                self.conn.execute(
                    "INSERT INTO events (revision, ts, author, type, target, payload) VALUES (?, ?, ?, ?, ?, ?)",
                    (revision, ts, author, type_, prepared.target, prepared.recorded),
                )
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            # ``prepare`` made the new state from its own copy, so the one replaced belongs to no one else now
            before, self._state = self._state, prepared.after
            recorded = self.outline(after=revision - 1, until=revision)  # the event as the log gives it
            return Appended(revision, type_, prepared.target, prepared.payload, before, clone(prepared.after), [*log, *recorded], prepared.reached)

    def _catch_up(self) -> None:
        """Apply events another process recorded since our cached state."""
        if self.latest_revision() != self._state["revision"]:
            replay.apply_from(self.conn, self._state)


def _not_a_project_log(db_path: Path, why: str) -> BandroomError:
    """BAD_EVENT_LOG: the file where a project's event log is found holds none of a created song (``EventStore.open``)."""
    return BandroomError(
        "BAD_EVENT_LOG", f"{db_path} is not the event log of a Bandroom song: {why}", where=str(db_path),
        hint="Bandroom left the file as it is and opened nothing. Check that this is the song's own project folder.",
    )


def _not_read(db_path: Path, exc: OSError | sqlite3.Error) -> BandroomError:
    """Why the file where a project's event log is found could not be read (``EventStore.open``), as this computer or
    SQLite said: a file SQLite cannot read as a database holds no song's log (``_not_a_project_log``); anything else is
    the storage not letting it be read, with its cause, and is not taken for a file without a song."""
    if getattr(exc, "sqlite_errorname", None) == "SQLITE_NOTADB":
        return _not_a_project_log(db_path, "it is not an SQLite database")
    cause = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
    return BandroomError(
        "BAD_EVENT_LOG", f"{db_path} cannot be read: {cause}", where=str(db_path),
        hint="Bandroom left the file as it is and opened nothing. Check that this computer lets the person read and write the "
             "file and its folder (permissions, disk), and that this is the song's own project folder.",
    )


def utc_now() -> str:
    """The time now, as recorded: UTC to the millisecond."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
