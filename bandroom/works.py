"""The project's active work and its backups, directly in its ``Work/`` folder.

The active work is the one Bandroom work file directly in ``Work/``, named ``work.bandroom``: the song, its history,
the render each vocal track keeps and what each was rendered with, the mutes, and the sing requests while they are
of use (``db/schema.sql``). Each
file put in place as the active work is stamped with a work of its own (``WorkFile``: a random id, when, and where it
came from: new, a new draft, or restored from a backup), so whatever was decided for one work is never applied to
another put at the same path. A backup is the work file frozen beside it as ``NNN.<name>.bak``, all of it but its sing
requests (a request belongs to the work it was asked in, never to a backup or a work put in place from one): numbered
one past the highest number there, named ``work``; the person may rename the part between the number and ``.bak``, and
a backup is found by its number alone.

Everything here happens inside the project's gate (``workspace.gate``), opened before the active file is looked for and
held until every connection to it is closed: no other Bandroom process reads or writes the work meanwhile, and a file
is replaced only while no one has it open. No work file is ever removed or written over in place: a backup is a copy
made with ``VACUUM INTO``, checked to read back as the song, its sing requests then let go, written to the disk, and
linked at its new name (never over another); a restore copies the backup it names (which stays as it is) to a private file, checks it, stamps it,
backs up the work there and only then renames the copy over the active path; a new draft does the same with a new work.
So a work that does not read back as a song is never replaced. When anything fails before that rename, the active work
and every backup are as they were; once a backup or a work is in place, a failure after it (``Work/`` written to the
disk, the work read back) is told with what was put there (``_published``: WORK_UNCONFIRMED), and nothing is undone. With no active work, a new work or a restored copy is put in place by a link, never
over a file put there meanwhile. A backup, a restore or a new draft an agent decided from one work is made only while
that work is the active one (``expect``). No link is followed: ``Work/`` itself as a link is refused, and a backup's
name that is not a plain file is not restored.

Folders in ``Work/`` and any file not named as a work file or a backup are left to the person. More than one work file
directly there (WORK_AMBIGUOUS), one named otherwise or not a plain file (WORK_MISNAMED), or one that cannot be read as
a work (BAD_EVENT_LOG) stops everything that needs the work, and Bandroom changes none of them: only a new draft or a
restore, with no work file there at all, makes one.

A work file of another work format than this Bandroom's (``db.open_existing``: a higher one, WORK_NEWER, or a lower one,
WORK_OLDER; what is said of WORK_NEWER below holds for both) is a song, and is told apart from all of those: once its
format is read, nothing of its song is read and nothing is written to it. Only what needs that file is refused. As
the active work it stops every read and write of the song and is not backed up, restored over or replaced by a new
draft; as a backup it is not restored, while the work there and the other backups are used as before. The work and every
backup stay as they were.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any

from bandroom import db, host
from bandroom.errors import BandroomError
from bandroom.host import Db, DbError, WorkExit
from bandroom.jsonutil import canonical_json
from bandroom.workspace import Workspace, drop, gate, put_new

ACTIVE = "work.bandroom"
WORK_SUFFIX = ".bandroom"
BACKUP_NAME = "work"
_BACKUP = re.compile(r"([0-9]+)\.(.+)\.bak")


@dataclass(frozen=True)
class WorkFile:
    """The active work as one look found it: its id, when it was put in place, where it came from (``origin``), and
    the file it is in (device, inode)."""

    id: str
    made: str
    origin: dict[str, Any]
    file: tuple[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "made": self.made, "origin": self.origin}


# --- what Work/ holds ------------------------------------------------------------------------------------------------


def _entries(ws: Workspace) -> list[tuple[str, str]]:
    """What ``Work/`` holds directly, each (name, kind), when it is a folder of the project itself: one that is a link
    to another place is not followed (WORK_MISNAMED), so no work is read or written outside the project; none there
    holds nothing."""
    found = host.lstat(ws.work_dir)
    if found is None:
        return []
    if found.kind != "dir":
        raise BandroomError(
            "WORK_MISNAMED", "Work/ is not a folder of the project: " + ("it is a link to another place" if found.kind == "link" else "it is not a folder"),
            where="work", hint="Bandroom reads and changes nothing through it. Ask the person to make Work/ a plain folder in the project folder.",
        )
    try:
        return sorted(host.list_dir(ws.work_dir))
    except FileNotFoundError:
        return []


def active_path(ws: Workspace) -> PurePosixPath | None:
    """The active work file, inside the gate; None when ``Work/`` holds no Bandroom work file. Refused when it holds
    more than one (WORK_AMBIGUOUS), or one not named ``work.bandroom`` or not a plain file (WORK_MISNAMED)."""
    found = [(name, kind) for name, kind in _entries(ws) if name.endswith(WORK_SUFFIX)]
    if len(found) > 1:
        names = ", ".join(name for name, _ in found)
        raise BandroomError(
            "WORK_AMBIGUOUS", f"Work/ holds more than one Bandroom work file: {names}", where="work",
            hint="Bandroom reads and changes none of them until the person sorts them out: the active work is the one work.bandroom "
                 "directly in Work/. Ask the person to move the others out of Work/ or to keep them as numbered backups (NNN.name.bak).",
        )
    if not found:
        return None
    name, kind = found[0]
    if name != ACTIVE or kind != "file":
        why = f"is named {name}, not {ACTIVE}" if name != ACTIVE else "is not a plain file"
        raise BandroomError(
            "WORK_MISNAMED", f"The Bandroom work file in Work/ {why}", where="work",
            hint="Bandroom does not rename it, replace it or take it for no work. Ask the person to put the work at Work/work.bandroom "
                 "as a plain file, or to move it out of Work/.",
        )
    return ws.work_dir / ACTIVE


def _no_work() -> BandroomError:
    return BandroomError(
        "NO_WORK", f"The project holds no active work: Work/ has no {ACTIVE}", where="work",
        hint="Only the person decides what comes next: ask whether to start a new draft (new_draft) or to restore a backup "
             "(restore; get_backups lists them).",
    )


def _not_a_work(path: Any, why: str) -> BandroomError:
    """BAD_EVENT_LOG: the active work file (or a backup) holds no Bandroom song."""
    return BandroomError(
        "BAD_EVENT_LOG", f"{path} is not a Bandroom work: {why}", where="work",
        hint="Bandroom left the file as it is and opened nothing. It is not taken for no work: ask the person to check it, "
             "and to move it out of Work/ if it is not this song's work.",
    )


def not_read(path: Any, exc: OSError | DbError) -> BandroomError:
    """Why a work file could not be read, as this computer or SQLite said: a file SQLite cannot read as a database, or
    one without a work in it, holds no song (``_not_a_work``); anything else is the storage not letting it be read, with
    its cause, and is not taken for a file without a song."""
    if isinstance(exc, DbError) and exc.name == "SQLITE_NOTADB":
        return _not_a_work(path, "it is not an SQLite database")
    if isinstance(exc, DbError) and "no such table" in exc.message:
        return _not_a_work(path, "it holds no Bandroom work")
    cause = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
    return BandroomError(
        "BAD_EVENT_LOG", f"{path} cannot be read: {cause}", where="work",
        hint="Bandroom left the file as it is and opened nothing. Check that this computer lets the person read and write the "
             "file and its folder (permissions, disk), and that this is the song's own project folder.",
    )


def _work_of(conn: Db, path: Any) -> WorkFile:
    found = host.lstat(path)
    rows = conn.execute("SELECT id, made, origin FROM work")
    if found is None or len(rows) != 1:
        raise _not_a_work(path, "it names no work")
    row = rows[0]
    return WorkFile(row["id"], row["made"], json.loads(row["origin"]), found.identity)


@contextmanager
def opened(ws: Workspace, *, expect: str | None = None) -> Iterator[tuple[Db, WorkFile]]:
    """The active work file, open (autocommit: the caller begins its own transactions), with the work it is, inside
    the project's gate until it is closed. NO_WORK without one; WORK_NEWER when a newer Bandroom saved the one there
    (``db.open_existing``, on every opening: a work read before is refused once its format is higher); WORK_REPLACED
    when ``expect`` is given and the work there is another; refused as ``active_path`` and ``not_read`` say."""
    with gate(ws):
        path = active_path(ws)
        if path is None:
            raise _no_work()
        try:
            conn = db.open_existing(path)
        except (OSError, DbError) as exc:
            raise not_read(path, exc) from exc
        try:
            try:
                work = _work_of(conn, path)
            except (OSError, DbError) as exc:
                raise not_read(path, exc) from exc
            if expect is not None and work.id != expect:
                raise replaced_work()
            yield conn, work
        finally:
            conn.close()


def replaced_work() -> BandroomError:
    return BandroomError(
        "WORK_REPLACED", "The active work is no longer the one this was made for", where="work",
        hint="Another work was put in place since (a restore or a new draft). Nothing was read from or changed in it for this. "
             "Read the song again (join, or get_state's default summary) and decide from it.",
    )


def current(ws: Workspace) -> WorkFile | None:
    """The active work now, or None when there is none."""
    with gate(ws):
        if active_path(ws) is None:
            return None
        with opened(ws) as (_, work):
            return work


# --- backups ---------------------------------------------------------------------------------------------------------


def _numbered(ws: Workspace) -> list[tuple[int, str]]:
    """Every name in ``Work/`` numbered as a backup, whatever it is (a link or a folder holds its number too, so no new
    backup takes it; ``_backup_numbered`` restores only a plain file)."""
    return [(int(match.group(1)), name) for name, _ in _entries(ws) if (match := _BACKUP.fullmatch(name))]


def backups(ws: Workspace, *, saved: bool = False) -> list[dict[str, Any]]:
    """Every backup directly in ``Work/``, by number then name: its number and file name, from one listing of the
    folder; with ``saved``, also when each file was written (one look at each, so only when asked: ``get_backups``)."""
    with gate(ws):
        listed = []
        for number, name in sorted(_numbered(ws)):
            if not saved:
                listed.append({"number": number, "file": name})
                continue
            found = host.lstat(ws.work_dir / name)
            if found is not None:
                when = datetime.fromtimestamp(int(found.mtime_ns) / 1e9, timezone.utc)
                listed.append({"number": number, "file": name, "saved": when.isoformat(timespec="seconds").replace("+00:00", "Z")})
        return listed


def holds(ws: Workspace, folder: host.Stat | None, file: host.Stat) -> bool:
    """Whether ``file``, found in ``folder``, is the active work or a numbered backup: known by the file itself, not by
    the path it was found at, which can spell its name another way (the case of a letter on a Mac)."""
    work_dir = host.stat(ws.work_dir)
    if folder is None or work_dir is None or folder.identity != work_dir.identity:
        return False
    with gate(ws):
        kept = [name for name, kind in _entries(ws) if kind == "file" and (name == ACTIVE or _BACKUP.fullmatch(name))]
        return any((found := host.lstat(ws.work_dir / name)) is not None and found.identity == file.identity for name in kept)


def _not_backed_up(why: str) -> BandroomError:
    return BandroomError(
        "BACKUP_FAILED", f"The work could not be backed up: {why}", where="work",
        hint="Nothing was replaced: the work and every backup are as they were. Check that Work/ can be written to (permissions, "
             "disk space), then ask again.",
    )


def _backup(ws: Workspace, path: Any) -> str:
    """The work file at ``path`` frozen as the next numbered backup (``NNN.work.bak``), inside the gate: copied with
    ``VACUUM INTO`` to a file of its own, checked to read as the song (``_readable``) before anything of it is changed,
    its sing requests let go there (``engine/work.mjs`` unasked), written to the disk, then linked at its name, never
    over a file there. Its file name; BACKUP_FAILED when it was not made, BAD_EVENT_LOG when the work there does not
    read as a song, or WORK_NEWER when a newer Bandroom saved it (refused as it is opened, before anything is staged):
    then nothing is left of it, and nothing that waits for the backup (a restore, a new draft) replaces that work. Once
    it is linked it is made (``_published``)."""
    number = max((n for n, _ in _numbered(ws)), default=0) + 1
    name = f"{number:03d}.{BACKUP_NAME}.bak"
    try:
        with db.open_existing(path) as conn:
            staged = host.stage(ws.work_dir, name)
            try:
                conn.run("VACUUM INTO ?", [staged])
            except BaseException:
                drop(staged)
                raise
    except (OSError, DbError) as exc:
        raise _not_backed_up(getattr(exc, "strerror", None) or str(exc)) from exc
    try:
        _readable(staged, f"Work/{ACTIVE}")
    except BaseException:
        drop(staged)
        raise
    try:
        with db.open_existing(staged) as conn:
            conn.work({"action": "unasked"})
        host.sync(staged)
    except (OSError, DbError, WorkExit) as exc:
        drop(staged)
        raise _not_backed_up(getattr(exc, "strerror", None) or str(exc)) from exc
    try:
        put_new(staged, ws.work_dir / name)
    except FileExistsError as exc:
        raise _not_backed_up(f"a file named {name} was put in Work/ meanwhile") from exc
    except OSError as exc:
        raise _not_backed_up(exc.strerror or str(exc)) from exc
    with _published(f"Work/{name} was made"):
        host.sync(ws.work_dir)
    return name


def _outgoing(ws: Workspace, expect: str | None) -> PurePosixPath | None:
    """The active work file a backup, a restore or a new draft acts on, inside the gate, and only while it is the work
    ``expect`` (its id) when one is expected (WORK_REPLACED otherwise: the call was decided from another work); None
    when there is none."""
    path = active_path(ws)
    if path is not None and expect is not None:
        with opened(ws, expect=expect):
            pass
    return path


def backup(ws: Workspace, *, expect: str | None = None) -> dict[str, Any]:
    """Back up the active work (``_backup``), only while it is the work ``expect`` when given (``_outgoing``): {backup:
    its file name, work: the work it is of}."""
    with gate(ws):
        path = _outgoing(ws, expect)
        if path is None:
            raise _no_work()
        with opened(ws) as (_, work):
            pass
        return {"backup": _backup(ws, path), "work": work.to_dict()}


def _backup_numbered(ws: Workspace, number: int) -> PurePosixPath:
    found = [name for n, name in sorted(_numbered(ws)) if n == number]
    if not found:
        listed = ", ".join(name for _, name in sorted(_numbered(ws))) or "none"
        raise BandroomError("NO_SUCH_BACKUP", f"Work/ holds no backup numbered {number}", where="backup",
                            hint=f"Backups: {listed}. Ask the person which one they mean.")
    if len(found) > 1:
        raise BandroomError(
            "BACKUP_AMBIGUOUS", f"Work/ holds more than one backup numbered {number}: {', '.join(found)}", where="backup",
            hint="Bandroom does not choose between them. Ask the person which one to restore, and to give the others numbers of their own.",
        )
    path = ws.work_dir / found[0]
    there = host.lstat(path)
    if there is None or there.kind != "file":  # a link is not followed, to another place or to another file of the project
        raise _not_restored(found[0], "it is not a plain file in Work/" + (" (it is a link)" if there is not None and there.kind == "link" else ""))
    return path


# --- putting a work in place -------------------------------------------------------------------------------------------


def _stamp(path: Any, origin: dict[str, Any]) -> None:
    """The work file at ``path`` (private to the caller) stamped as a work of its own."""
    from bandroom.core.events import utc_now

    made = utc_now()
    with db.open_existing(path) as conn:
        conn.script("BEGIN IMMEDIATE")
        try:
            conn.run("DELETE FROM work")
            conn.run("INSERT INTO work (one, id, made, origin) VALUES (1, ?, ?, ?)", [secrets.token_hex(16), made, canonical_json(origin)])
            conn.script("COMMIT")
        except BaseException:
            try:
                conn.script("ROLLBACK")
            except DbError:
                pass  # the first failure is the one told
            raise


def _readable(path: Any, name: str) -> None:
    """BAD_EVENT_LOG unless the work file at ``path`` (a copy private to the caller, told as the file ``name`` it is a
    copy of) holds a song made by ``bandroom-mcp init``: its events read and applied, with the song and its main agent."""
    from bandroom.core.events import EventStore

    EventStore.private(path, name=name).state  # noqa: B018 (read for what it refuses)


@contextmanager
def _published(done: str) -> Iterator[None]:
    """What follows putting a file in place in ``Work/`` (``done``: a backup made, a work put in place as the active
    one): from then on that is the outcome. A failure after it (``Work/`` written to the disk, the work read back) is
    told with it (WORK_UNCONFIRMED), never as nothing done, and nothing is undone: what is there is what the next read
    finds."""
    try:
        yield
    except (OSError, DbError, BandroomError) as exc:
        why = exc.message if isinstance(exc, (BandroomError, DbError)) else exc.strerror or str(exc)
        raise BandroomError(
            "WORK_UNCONFIRMED", f"{done}, but what came after it failed: {why}", where="work",
            hint="It stays as it is: Bandroom does not undo it. Read the song (get_state) and the backups (get_backups) to see "
                 "what is there now, and tell the person what the message says.",
        ) from exc


def _install(ws: Workspace, staged: Any, *, replacing: bool) -> None:
    """The private work file ``staged`` put in place as the active work: renamed over the one there (``replacing``:
    backed up already), or linked at the active path where there is none, never over a file put there meanwhile. A
    journal SQLite left beside the active file (a write cut off) stops it: the file it belongs to stays. Once it is in
    place, what follows is the caller's (``_published``)."""
    target = ws.work_dir / ACTIVE
    if replacing:
        if host.lstat(ws.work_dir / f"{ACTIVE}-journal") is not None:
            raise BandroomError(
                "WORK_BUSY", f"Work/{ACTIVE}-journal is there: a write to the work was cut off", where="work",
                hint="Nothing was replaced. Opening the song again (get_state, or the studio) finishes or undoes that write; then ask again.",
            )
        host.rename(staged, target)
    else:
        try:
            put_new(staged, target)
        except FileExistsError as exc:
            raise BandroomError("WORK_MISNAMED", f"A file was put at Work/{ACTIVE} meanwhile", where="work",
                                hint="It was left as it is and nothing was put in its place. Read the song again.") from exc


def _in_place(ws: Workspace, done: str) -> WorkFile:
    """The work ``_install`` just put in place (``done`` says what it is), with ``Work/`` written to the disk and the
    work read back as Bandroom opens it (``_published``)."""
    with _published(done):
        host.sync(ws.work_dir)
        with opened(ws) as (_, work):
            return work


def _first(*, title: str, key: str, bpm: float, time_sig: str, main_app: str) -> list[tuple[str, str, dict[str, Any]]]:
    """A new song's first events, each (author, type, payload): the song, then its main agent."""
    from bandroom.core.state import LIBRARY_ADDED, PROJECT_CREATED
    from bandroom.workspace import MAIN_AGENT_ID

    return [
        ("human", PROJECT_CREATED, {"title": title, "key": key, "bpm": bpm, "time_sig": time_sig, "template": None}),
        ("system", LIBRARY_ADDED, {
            "item_id": MAIN_AGENT_ID,
            "kind": "agent",
            "body": {"app": main_app, "invoke": "direct", "role": "main", "aliases": ["main"]},
            "description": "The main agent: the AI app the person talks to.",
        }),
    ]


def first_events(store: Any, **song: Any) -> None:
    """Record a new song and its main agent (``bandroom-mcp init``, a new draft; ``song``: its title, key, bpm, time
    signature and main agent's app)."""
    for author, type_, payload in _first(**song):
        store.append(author, type_, payload)


def check_song(song: dict[str, Any]) -> None:
    """The first events of a new song (``song``, as ``first_events`` takes it) checked by the write rules as they would
    be recorded, before anything is made for it: what the rules refuse (a key, a tempo, a time signature) is refused
    with nothing written."""
    from bandroom.core.rules import prepare
    from bandroom.core.state import empty_state

    state = empty_state()
    for author, type_, payload in _first(**song):
        state = prepare(state, author, type_, payload).after


def _fresh(ws: Workspace, origin: dict[str, Any], song: dict[str, Any]) -> str:
    """A new work file of its own in ``Work/``, private to the caller: the schema, the song and its main agent
    (``first_events`` with ``song``), stamped with ``origin``."""
    from bandroom.core.events import EventStore

    staged = host.stage(ws.work_dir, ACTIVE)
    try:
        db.create(staged).close()
        first_events(EventStore.private(staged, song=False), **song)
        _stamp(staged, origin)
        host.sync(staged)
    except BaseException:
        drop(staged)
        raise
    return staged


def new_work(ws: Workspace, song: dict[str, Any], *, expect: str | None = None) -> dict[str, Any]:
    """A new draft (``song``: its title, key, bpm, time signature and main agent's app, as ``first_events`` takes them):
    the work there backed up first (``_backup``), when there is one, and only while it is the work ``expect`` when given
    (``_outgoing``), then the new work put in its place (``_in_place``). {work, backup: the backup made, or None}."""
    with gate(ws):
        current_path = _outgoing(ws, expect)
        staged = _fresh(ws, {"kind": "draft" if current_path is not None else "new"}, song)
        try:
            made = None if current_path is None else _backup(ws, current_path)
            _install(ws, staged, replacing=current_path is not None)
        except BaseException:
            drop(staged)
            raise
        put = ("A new draft was put in place as the active work after the work there was backed up as Work/" + made if made
               else "A new work was put in place as the active work")
        return {"work": _in_place(ws, put).to_dict(), "backup": made}


def _not_restored(source: Any, why: str) -> BandroomError:
    return BandroomError(
        "RESTORE_FAILED", f"{source} could not be restored: {why}", where="backup",
        hint="Nothing was replaced: the work and every backup are as they were.",
    )


def restore(ws: Workspace, number: int, *, expect: str | None = None) -> dict[str, Any]:
    """Restore the backup numbered ``number`` (``_backup_numbered``: found before anything is made): a copy of it,
    checked (``_readable``) and stamped as a work of its own (``_stamp``), put in place of the work there after that work
    is backed up (``_backup``), or where there is none; only while the work there is the work ``expect`` when given
    (``_outgoing``). The backup stays as it is, and holds no sing request to take up again. A backup a newer Bandroom
    saved is refused as it is opened (WORK_NEWER, not RESTORE_FAILED: the file is a song), and so is such a work there
    (``_backup``); either way nothing is replaced. {work, restored: the backup's file name, backup: the backup made of
    the work replaced, or None}."""
    with gate(ws):
        source = _backup_numbered(ws, number)
        current_path = _outgoing(ws, expect)
        try:
            staged = host.stage(ws.work_dir, ACTIVE)
        except OSError as exc:
            raise _not_restored(source.name, exc.strerror or str(exc)) from exc
        try:
            try:
                with db.open_existing(source, readonly=True) as conn:
                    conn.run("VACUUM INTO ?", [staged])
                _readable(staged, source.name)
                _stamp(staged, {"kind": "restored", "backup": source.name})
                host.sync(staged)
            except BandroomError as exc:
                if exc.code == "BAD_EVENT_LOG":
                    raise _not_restored(source.name, exc.message) from exc
                raise
            except (OSError, DbError) as exc:
                raise _not_restored(source.name, getattr(exc, "strerror", None) or str(exc)) from exc
            made = None if current_path is None else _backup(ws, current_path)
            _install(ws, staged, replacing=current_path is not None)
        except BaseException:
            drop(staged)
            raise
        put = f"A copy of {source.name} was put in place as the active work" + (f" after the work there was backed up as Work/{made}" if made else "")
        return {"work": _in_place(ws, put).to_dict(), "restored": source.name, "backup": made}
