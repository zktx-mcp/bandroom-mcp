"""The event store: the only code that writes to the event log.

The log is the active work's (``bandroom.works``): every read and write opens the active work file inside the
project's gate and closes it before the gate is left, so a work put in place by another process is the one read next.
Each opening checks the file's work format (``db.open_existing``): once a newer Bandroom has saved the work, every read
and write here is refused (WORK_NEWER), the state cached before included.
Appending validates the event against the current state, records it in a ``BEGIN IMMEDIATE`` transaction with
``revision = max + 1`` and applies it to the cached state. Rejected events are never recorded. A track's deletion takes
the work's rows of that track with it, in the same transaction (``_TRACK_ROWS``).

The cached state is of one work (``WorkFile``: its active identity): another work found there is read from its start. An
action decided for one work is kept to it (``expecting``), and a call's reads to the first work they open (``reads``):
when another work is there, it is refused (WORK_REPLACED), never applied to or read from that one.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from bandroom import db, works
from bandroom.core import replay
from bandroom.core.replay import EventRow
from bandroom.core.rules import prepare
from bandroom.core.state import TRACK_DELETED, clone, main_agent, state_hash
from bandroom.errors import BandroomError
from bandroom.host import Db, DbError
from bandroom.workspace import WORKS_DIR, Workspace, project_here


@dataclass(frozen=True)
class Appended:
    revision: int
    type: str
    target: str | None
    payload: dict[str, Any]
    before: dict[str, Any]  # the state the event was applied to, and the state it made: an answer about the change
    after: dict[str, Any]  # reads these, since another process may record more right after it
    reached: Callable[[tuple[Any, ...]], bool] | None  # which kept things the call reached, as the rules decided it from what it gave


Decide = Callable[[dict[str, Any]], dict[str, Any]]


class EventStore:
    """The event log of the project ``ws``'s active work; or, with ``path``, of one work file private to its caller
    (one being made or checked before it is put in place: ``works``), read without the gate."""

    def __init__(self, ws: Workspace | None = None, *, path: Any = None, song: bool = True, name: str | None = None) -> None:
        self.ws = ws
        self._path = path
        self._name = name or str(path)  # how a refusal names a private work file: the file it is a copy of, when it is one
        self._song = song  # whether the log must hold a song made by bandroom-mcp init (not one being made)
        # The latest state of the work last read, caught up with what other processes record, so a read does not
        # replay the whole log. A past state is replayed.
        self._state: dict[str, Any] | None = None
        self._work: works.WorkFile | None = None
        self._expect: str | None = None
        self._reads: list[works.WorkFile] | None = None  # where ``reads`` keeps the work opened

    @classmethod
    def open(cls, ws: Workspace) -> EventStore:
        """The log of the project's active work, read when first needed: a project with no active work, or one that
        cannot be read, is told by the read that needs it."""
        return cls(ws)

    @classmethod
    def private(cls, path: Any, *, song: bool = True, name: str | None = None) -> EventStore:
        """The log of the work file at ``path``, private to the caller; ``song``: refused (BAD_EVENT_LOG) unless it holds
        a song made by bandroom-mcp init (False for one whose song is being recorded now); ``name``: how a refusal names the
        file (the one it is a copy of), its path when not given."""
        return cls(path=path, song=song, name=name)

    def close(self) -> None:
        """Nothing stays open between reads."""

    def __enter__(self) -> EventStore:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    # --- which work ---

    @contextmanager
    def expecting(self, work: str | None) -> Iterator[None]:
        """Every read and write inside is of the work ``work`` (its id) or refused (WORK_REPLACED); None leaves what is
        expected as it is (without any expectation, whichever work is there is read)."""
        before, self._expect = self._expect, work if work is not None else self._expect
        try:
            yield
        finally:
            self._expect = before

    @contextmanager
    def reads(self) -> Iterator[list[works.WorkFile]]:
        """Every read and write inside is of one work: the first one opened inside (or the one expected,
        ``expecting``), and a later one finds another work there refused (WORK_REPLACED), so what is made of several
        reads (a state and the rows or evidence read after it) is never of two works. The list holds that work once one
        is opened, and stays empty when none was (what was made inside, such as an answer, is then of no work)."""
        found: list[works.WorkFile] = []
        before, self._reads = self._reads, found
        try:
            yield found
        finally:
            self._reads = before

    @property
    def project(self) -> list[str] | None:
        """The project this store reads, as a page names it: its ``.bandroom`` folder, [device, inode];
        None when not known."""
        return list(self.ws.project) if self.ws is not None and self.ws.project is not None else None

    @property
    def work(self) -> works.WorkFile | None:
        """The work last read; None before the first read."""
        return self._work

    @property
    def shown(self) -> dict[str, Any]:
        """What a studio page names the song it shows by: the project and the work it came with."""
        return {"project": self.project, "work": None if self._work is None else self._work.id}

    def project_here(self) -> None:
        """PROJECT_REPLACED unless the folder still holds the project this store reads (``workspace.project_here``)."""
        if self.ws is not None:
            project_here(self.ws)

    def shown_here(self, shown: Any, *, hint: str) -> str:
        """A request the studio page made on the song it shows (``shown``: the project and work that song came with,
        ``shown``) is of this store's song only when it names this project and the project's active work now: a song of
        another project or work, served at this address before, holds its own track ids, tags and bars. PROJECT_REPLACED
        for another project, WORK_REPLACED for another work (``hint``: what was not done); the work it names, for the
        request to be done with (``expecting``)."""
        if not isinstance(shown, dict) or shown.get("project") != self.project:
            raise BandroomError("PROJECT_REPLACED", "The studio page shows another project than the one this studio has open",
                                where="project", hint=hint)
        work = shown.get("work")
        work = work if isinstance(work, str) else ""  # a page that names no work names none that is there
        try:
            self.require_work(work)
        except BandroomError as exc:
            if exc.code != "WORK_REPLACED":
                raise
            raise BandroomError("WORK_REPLACED", "The studio page shows another work than the project's active work",
                                where="work", hint=hint) from exc
        return work

    def require_work(self, work: str) -> None:
        """WORK_REPLACED unless the project's active work is the work ``work`` (its id) now: what was made of one work
        (a page's request, an export's file) is done only while that work is the one in place. Its song may have moved
        on meanwhile: that is the same work."""
        with self.expecting(work):
            self.latest_revision()

    @contextmanager
    def _opened(self) -> Iterator[Db]:
        """The log's file, open, with the cached state of its work."""
        if self._path is not None:
            try:
                conn = db.open_existing(self._path)
            except (OSError, DbError) as exc:
                raise works.not_read(self._name, exc) from exc
            try:
                if self._state is None:
                    self._load(conn, self._name)
                yield conn
            finally:
                conn.close()
            return
        assert self.ws is not None
        pinned = self._reads[0].id if self._reads else None  # the work this call's reads are of (``reads``)
        with works.opened(self.ws, expect=self._expect if self._expect is not None else pinned) as (conn, work):
            if self._work is None or self._work.id != work.id:
                self._load(conn, f"{WORKS_DIR}/{work.file}")
                self._work = work
            if self._reads is not None and not self._reads:
                self._reads.append(work)
            yield conn

    def _load(self, conn: Db, path: Any) -> None:
        """The state of a work read from its start: BAD_EVENT_LOG for a file with no created song in it (no event
        table, or no song and main agent recorded), or one that cannot be read (``works.not_read``)."""
        try:
            if not db.has_events(conn):
                raise works.not_read(path, DbError(None, "no such table: events"))
            state = replay.replay(conn)
        except (OSError, DbError) as exc:
            raise works.not_read(path, exc) from exc
        if self._song and (state.get("song") is None or main_agent(state) is None):
            raise BandroomError(
                "BAD_EVENT_LOG", f"{path} is not a Bandroom work: it holds no song made by bandroom-mcp init", where="work",
                hint="Bandroom left the file as it is and opened nothing. It is not taken for no work: ask the person to check it.",
            )
        self._state = state

    def _cached(self) -> dict[str, Any]:
        assert self._state is not None
        return self._state

    # --- reading ---

    @property
    def state(self) -> dict[str, Any]:
        """A copy of the latest state (picks up events written by other processes)."""
        return self.state_at(None)

    def state_at(self, revision: int | None = None) -> dict[str, Any]:
        """A copy of the state after event ``revision``; the latest when None."""
        with self._opened() as conn:
            if revision is None:
                self._catch_up(conn)
                return clone(self._cached())
            return replay.replay(conn, upto=revision)

    def state_of(self, revision: int, *, work: str | None = None) -> dict[str, Any]:
        """A copy of the state after event ``revision`` of the work ``work`` (its id; refused when another work is
        there now, WORK_REPLACED), which another read of it (the work's, ``engine.work_read``) was made at: the cached
        latest state when it is that one, else replayed to it. A revision past what this log holds is not guessed at:
        the log is caught up first, and one it still does not hold is BAD_EVENT_LOG."""
        with self.expecting(work), self._opened() as conn:
            self._catch_up(conn)
            if revision == self._cached()["revision"]:
                return clone(self._cached())
            if not 0 <= revision < self._cached()["revision"]:
                raise BandroomError("BAD_EVENT_LOG", f"The log holds no revision {revision}", where="revision", hint="Read again.")
            return replay.replay(conn, upto=revision)

    def work_job(self, job: dict[str, Any], data: bytes | None = None) -> Any:
        """One action of the work's own store (``engine/work.mjs``, ``host.Db.work``) on the file this log is read
        from, in the same look as its reads: the work it acted on is ``work`` after it."""
        with self._opened() as conn:
            assert self._work is not None
            return conn.work({**job, "opening": self._work.id}, data)

    def latest_revision(self) -> int:
        with self._opened() as conn:
            return _latest(conn)

    def events(self, *, after: int = 0, until: int | None = None) -> list[EventRow]:
        """The events after revision ``after``, up to and including ``until`` when given."""
        with self._opened() as conn:
            return replay.read_rows(conn, after=after, until=until)

    def read(self, *, before: int | None = None, limit: int = 0) -> tuple[list[EventRow], dict[str, Any]]:
        """A copy of the latest state and its last ``limit`` events (all when 0) before revision ``before`` (through
        the latest when None), from one read: an answer made of both reads them here, so another process recording in
        between cannot set them apart. Revisions run 1, 2, 3 ... without gaps, so the state's revision gives the range
        and only those events are read."""
        with self._opened() as conn:
            self._catch_up(conn)
            state = clone(self._cached())
            until = state["revision"] if before is None else min(before - 1, state["revision"])
            after = max(until - limit, 0) if limit > 0 else 0
            return replay.read_rows(conn, after=after, until=until), state

    def state_hash(self) -> str:
        return state_hash(self.state)

    # --- writing ---

    def append(self, author: str, type_: str, payload: dict[str, Any] | Decide, *, ts: str | None = None,
               publish: Callable[[], None] | None = None) -> Appended:
        """Record an event. ``payload`` may be a function that decides it from the state as it is inside the
        transaction, for an event whose content depends on what is there (a track or tag named by its id): nothing
        recorded meanwhile by another process can make it stale. What is handed back (``Appended``) is of that one read:
        the state before and the state after."""
        with self._opened() as conn:
            conn.script("BEGIN IMMEDIATE")
            try:
                self._catch_up(conn)
                current = self._cached()
                if callable(payload):
                    payload = payload(current)
                prepared = prepare(current, author, type_, payload)
                revision = prepared.after["revision"]
                conn.run(
                    "INSERT INTO events (revision, ts, author, type, target, payload) VALUES (?, ?, ?, ?, ?, ?)",
                    (revision, ts or utc_now(), author, type_, prepared.target, prepared.recorded),
                )
                if type_ == TRACK_DELETED:  # what the work keeps of the track goes with it, in this transaction
                    gone = current["tracks"][prepared.payload["track"]]["id"]
                    for statement in _TRACK_ROWS:
                        conn.run(statement, (gone,))
                # A file import installs its new, non-replacing files only after the entire change validated.
                if publish is not None:
                    publish()
                conn.script("COMMIT")
            except BaseException:
                try:
                    conn.script("ROLLBACK")
                except DbError:
                    pass  # no transaction left to roll back: the first failure is the one told
                raise
            # ``prepare`` made the new state from its own copy, so the one replaced belongs to no one else now
            before, self._state = current, prepared.after
            return Appended(revision, type_, prepared.target, prepared.payload, before, clone(prepared.after), prepared.reached)

    def _catch_up(self, conn: Db) -> None:
        """Apply events another process recorded since our cached state."""
        state = self._cached()
        if _latest(conn) != state["revision"]:
            replay.apply_from(conn, state)


# The rows the work keeps beside the events of one track, by its id (``db/schema.sql``): deleted in the transaction that
# records the track's deletion, so no render, mute or sing request outlives its track. A render the studio keeps later
# for it is refused there (``engine/work.mjs`` store: decided at a revision before the deletion).
_TRACK_ROWS = (
    "DELETE FROM sing_steps WHERE request IN (SELECT id FROM sing_requests WHERE track = ?)",
    "DELETE FROM sing_requests WHERE track = ?",
    "DELETE FROM renders WHERE track = ?",
    "DELETE FROM rendered_with WHERE track = ?",
    "DELETE FROM mutes WHERE track = ?",
)


def _latest(conn: Db) -> int:
    return conn.execute("SELECT COALESCE(MAX(revision), 0) FROM events").fetchone()[0]


def utc_now(*, before: float = 0) -> str:
    """The time now, or ``before`` seconds before now, as recorded: UTC to the millisecond, in one width, so two compare
    as text in the order of time."""
    return (datetime.now(timezone.utc) - timedelta(seconds=before)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
