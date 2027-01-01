"""Independent works in one project. Only the caller chooses a file. The project gate protects file operations."""

from __future__ import annotations

import json
import logging
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from bandroom import db, host
from bandroom.errors import BandroomError, require
from bandroom.host import Db, DbError
from bandroom.jsonutil import canonical_json, sha256_hex
from bandroom.workspace import WORKS_DIR, Workspace, drop, gate, put_new

WORK_SUFFIX = ".bandroom"
FIRST_FILE = "song" + WORK_SUFFIX
CONFIRM_TARGET = "Read the target with join or the default get_state summary without a file argument before editing."


@dataclass(frozen=True)
class WorkFile:
    id: str
    file: str
    made: str
    origin: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "file": self.file, "made": self.made, "origin": self.origin}


def _folder(ws: Workspace) -> bool:
    found = host.lstat(ws.works_dir)
    if found is None:
        return False
    require(found.kind == "dir", "WORK_MISNAMED", f"{WORKS_DIR}/ is not a plain folder of the project", where="work",
            hint="Bandroom follows no links here. Ask the person to check the work folder.")
    return True


def entries(ws: Workspace) -> list[str]:
    """Direct work filenames, including unreadable entries. Subfolders are the person's."""
    if not _folder(ws):
        return []
    return sorted(name for name, kind in host.list_dir(ws.works_dir) if name.endswith(WORK_SUFFIX) and kind != "dir")


def _path(ws: Workspace, file: str) -> PurePosixPath:
    require(isinstance(file, str) and file.endswith(WORK_SUFFIX) and file.removesuffix(WORK_SUFFIX).strip() and "/" not in file and "\\" not in file and "\0" not in file,
            "BAD_ARGUMENT", "Give a single filename ending in .bandroom", where="file", hint=f"Use a filename inside {WORKS_DIR}/, without the folder.")
    if not _folder(ws):
        raise BandroomError("NO_WORK", f"The project has no {WORKS_DIR}/ folder", where="work", hint="Ask the person to check the project folder.")
    return ws.works_dir / file


def sole_file(ws: Workspace) -> str:
    files = entries(ws)
    if not files:
        raise BandroomError("NO_WORK", f"There is no work in {WORKS_DIR}/", where="work",
                            hint="The main agent can use create_work when the person asks for a new song.")
    require(len(files) == 1, "WORK_AMBIGUOUS", "Several works are present. Choose a filename", where="work",
            hint="Use get_works and open_work for the requested file, or --file for export or doctor. Ask if unclear.")
    return files[0]


def _not_a_work(path: Any, why: str) -> BandroomError:
    """BAD_EVENT_LOG: the work file holds no Bandroom song."""
    return BandroomError(
        "BAD_EVENT_LOG", f"{path} is not a Bandroom work: {why}", where="work",
        hint="Bandroom left the file as it is and opened nothing. Check the file with the person, "
             "or use get_works to find another work.",
    )


def _cause(exc: OSError | DbError | BandroomError) -> str:
    """Only the system description, SQLite result name or an already public Bandroom message may reach the caller."""
    if isinstance(exc, OSError):
        return exc.strerror or "file system error"
    if isinstance(exc, DbError):
        return exc.name or "database error"
    return exc.message


def not_read(path: Any, exc: OSError | DbError) -> BandroomError:
    """Why a work file could not be read, as this computer or SQLite said: a file SQLite cannot read as a database, or
    one without a work in it, holds no song (``_not_a_work``); anything else is the storage not letting it be read, with
    its cause, and is not taken for a file without a song."""
    if isinstance(exc, DbError) and exc.name == "SQLITE_NOTADB":
        return _not_a_work(path, "it is not an SQLite database")
    if isinstance(exc, DbError) and "no such table" in exc.message:
        return _not_a_work(path, "it holds no Bandroom work")
    logging.getLogger(__name__).error("Reading %s failed", path, exc_info=exc)
    return BandroomError(
        "BAD_EVENT_LOG", f"{path} cannot be read: {_cause(exc)}", where="work",
        hint="Bandroom left the file as it is and opened nothing. Check that this computer lets the person read and write the "
             "file and its folder (permissions, disk), and that this is the song's own project folder.",
    )


@contextmanager
def _file(ws: Workspace, file: str, *, readonly: bool = False) -> Iterator[tuple[Db, host.Stat, dict[str, Any]]]:
    path = _path(ws, file)
    try:
        found = host.lstat(path)
        if found is None:
            raise BandroomError("NO_WORK", f"{file} is missing from {WORKS_DIR}/", where="file",
                                hint="Use get_works. Only on request, open another file with open_work or start a song with create_work.")
        require(found.kind == "file", "WORK_MISNAMED", f"{file} is not a plain work file", where="file",
                hint="Leave it untouched. Use get_works to find the intended file.")
        require(found.links == 1, "WORK_MISNAMED", f"{file} has another name pointing to the same file", where="file",
                hint=f"Ask the person to check for a hard link, possibly a hidden temporary file left in {WORKS_DIR}/. "
                     "Only the person should remove a verified extra link. If unsure, leave all names in place.")
        conn = db.open_existing(path, readonly=readonly)
    except (OSError, DbError) as exc:
        raise not_read(file, exc) from exc
    with conn:
        try:
            rows = conn.execute("SELECT id, made, origin FROM work")
            if len(rows) != 1:
                raise _not_a_work(path, "it names no work")
            stamp = dict(rows[0])
            stamp["origin"] = json.loads(stamp["origin"])
        except (DbError, OSError) as exc:
            raise not_read(file, exc) from exc
        except (TypeError, ValueError) as exc:
            raise _not_a_work(path, "its origin cannot be read") from exc
        yield conn, found, stamp


def replaced_work() -> BandroomError:
    return BandroomError(
        "WORK_REPLACED", "The work this action was for has changed or is no longer here", where="work",
        hint=f"Check get_works. Open only the intended file with open_work. {CONFIRM_TARGET}",
    )


def _readable(path: Any, name: str) -> None:
    from bandroom.core.events import EventStore

    EventStore.private(path, name=name).state  # noqa: B018 (requires a replayable song and main agent)


@contextmanager
def _published(done: str) -> Iterator[None]:
    """Once the file is in place, a later failure cannot be reported as a refusal."""
    try:
        yield
    except (OSError, DbError, BandroomError) as exc:
        logging.getLogger(__name__).error("Finishing work publication failed", exc_info=exc)
        raise BandroomError("WORK_UNCONFIRMED", f"{done}, but the following step failed: {_cause(exc)}", where="work",
                            hint="Use get_works and join to check the file and target work before trying again.") from exc


@contextmanager
def opened(ws: Workspace, *, file: str | None = None, expect: str | None = None, readonly: bool = False) -> Iterator[tuple[Db, WorkFile]]:
    """Resolve a direct filename inside the gate. The stamp alone travels with filesystem copies."""
    with gate(ws):
        if file is None:
            file = sole_file(ws)
        with _file(ws, file, readonly=readonly) as (conn, found, stamp):
            file = PurePosixPath(host.realpath(conn.path)).name
            identity = sha256_hex([ws.project, file, found.identity, stamp["id"]])[:32]
            if expect is not None and identity != expect:
                raise replaced_work()
            yield conn, WorkFile(identity, file, stamp["made"], stamp["origin"])


def open_work(ws: Workspace, file: str) -> WorkFile:
    with opened(ws, file=file) as (conn, work):
        _readable(conn.path, work.file)
        return work


def get_works(ws: Workspace, target: WorkFile | None = None) -> dict[str, Any]:
    """Check headers only. An unavailable sibling cannot hide the other works."""
    with gate(ws):
        files = entries(ws)
        result: dict[str, Any] = {"works": [], "target": target.file if target else None}
        if target and target.file not in files:
            files.append(target.file)
        for file in files:
            row = {"file": file}
            try:
                with opened(ws, file=file, readonly=True) as (_, work):
                    row["id"] = work.id
                    if target and file == target.file and work.id != target.id:
                        result["target_changed"] = True
            except BandroomError as exc:
                row["unavailable"] = exc.to_dict()
            result["works"].append(row)
        return result


def holds(ws: Workspace, folder: host.Stat | None, file: host.Stat) -> bool:
    """Protect every work and any existing backups through directory aliases and case variants."""
    works_dir = host.lstat(ws.works_dir)
    if folder is None or works_dir is None or folder.identity != works_dir.identity:
        return False
    with gate(ws):
        return any((found := host.lstat(ws.works_dir / name)) is not None and found.identity == file.identity
                   for name, kind in host.list_dir(ws.works_dir) if kind == "file" and name.endswith((WORK_SUFFIX, ".bak")))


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
    """Record a new song and its main agent (``bandroom-mcp init``, create_work; ``song``: its title, key, bpm, time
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


def _publish(ws: Workspace, file: str, origin: dict[str, Any], populate: Callable[[str], None]) -> None:
    """Create or copy into a private file, validate it and link it exclusively at a new name."""
    from bandroom.core.events import utc_now

    path = _path(ws, file)
    try:
        staged = host.stage(ws.works_dir, "work")
        try:
            with db.create(staged) as conn:
                conn.run("INSERT INTO work (one, id, made, origin) VALUES (1, ?, ?, ?)",
                         [secrets.token_hex(16), utc_now(), canonical_json(origin)])
            populate(staged)
            _readable(staged, file)
            host.sync(staged)
        except BaseException:
            drop(staged)
            raise
        put_new(staged, path)
    except FileExistsError as exc:
        raise BandroomError("WORK_EXISTS", f"{file} is already taken in {WORKS_DIR}/", where="file",
                            hint="Choose a new filename. Nothing was replaced.") from exc
    except (OSError, DbError) as exc:
        logging.getLogger(__name__).error("Creating %s failed", file, exc_info=exc)
        raise BandroomError("WORK_FAILED", f"Could not create {file}: {_cause(exc)}", where="file",
                            hint="Check the filename, disk space and permissions. Nothing was replaced.") from exc
    with _published(f"{file} was created"):
        host.sync(ws.works_dir)


def new_work(ws: Workspace, file: str, song: dict[str, Any], *, target: WorkFile | None = None) -> WorkFile | None:
    """Creating a file selects it only when the caller has no target and this is the first work."""
    from bandroom.core.events import EventStore

    with gate(ws):
        first = target is None and not entries(ws)
        _publish(ws, file, {"kind": "new"}, lambda staged: first_events(EventStore.private(staged, song=False), **song))
        if first:
            with _published(f"{file} was created"):
                return open_work(ws, file)
        return target


def save_point(ws: Workspace, name: str, *, target: WorkFile) -> dict[str, Any]:
    """One statement captures the revision and both sets of facts that can change between song edits."""
    from bandroom.core.events import utc_now
    from bandroom.core.replay import replay
    from bandroom.core.rules import require_unlocked

    require(bool(name.strip()), "BAD_ARGUMENT", "Give the save point a name", where="name")
    with opened(ws, file=target.file, expect=target.id) as (conn, work):
        point = secrets.token_hex(16)
        saving = False
        try:
            conn.script("BEGIN IMMEDIATE")
            require_unlocked(replay(conn))
            saved = utc_now()
            conn.run("""
                INSERT INTO save_points (id, name, saved, revision, mutes, rendered_with)
                SELECT ?, ?, ?, MAX(revision),
                    (SELECT json_group_array(json_array(track, muted, revision)) FROM mutes),
                    (SELECT json_group_array(json_array(track, fact, value)) FROM rendered_with)
                FROM events
            """, (point, name, saved))
            row = conn.execute("SELECT id, name, saved, revision FROM save_points WHERE id = ?", (point,))[0]
            saving = True
            conn.script("COMMIT")
        except (OSError, DbError) as exc:
            logging.getLogger(__name__).error("Saving a point failed", exc_info=exc)
            if saving:
                raise BandroomError("WORK_UNCONFIRMED", f"Could not confirm save point {point} in {work.file}: {_cause(exc)}", where="work",
                                    hint="Check get_save_points before trying again.") from exc
            raise BandroomError("WORK_FAILED", f"No save point was kept in {work.file}: {_cause(exc)}", where="work",
                                hint="Check the project storage and permissions.") from exc
        return {"work": work.to_dict(), "save_point": dict(row),
                "hint": "This point is inside the work. It keeps no vocal recordings and provides no external backup."}


def get_save_points(ws: Workspace, file: str | None, *, expect: str | None = None) -> dict[str, Any]:
    """A targeted read needs neither a switch nor a score replay."""
    with opened(ws, file=file, expect=expect, readonly=True) as (conn, work):
        try:
            rows = conn.execute("SELECT id, name, saved, revision FROM save_points ORDER BY rowid")
        except DbError as exc:
            raise not_read(work.file, exc) from exc
        return {"file": work.file, "save_points": [dict(row) for row in rows]}


def copy_work(ws: Workspace, file: str, save_point: str | None, *, target: WorkFile | None) -> dict[str, Any]:
    """Copy raw events, never write them as new edits. The source stays intact."""
    with opened(ws, file=target.file if target else None, expect=target.id if target else None) as (source, work):
        origin = {"kind": "copy", "file": work.file}
        point = None
        if save_point is not None:
            point = source.execute("SELECT id, name, saved, revision FROM save_points WHERE id = ?", (save_point,)).fetchone()
            if point is None:
                raise BandroomError("NO_SUCH_SAVE_POINT", f"No such save point in {work.file}", where="save_point",
                                    hint="Check the source with join and use an id from get_save_points for that work.")
            origin["save_point"] = dict(point)

        def populate(staged: str) -> None:
            # SQLite copies the rows directly, including the whole render BLOBs only for a current copy.
            with db.open_existing(staged) as conn:
                conn.run("ATTACH DATABASE ? AS original", (source.path,))
                conn.script("BEGIN")
                if point is None:
                    for table in ("events", "mutes", "rendered_with", "renders", "save_points"):
                        conn.run(f"INSERT INTO main.{table} SELECT * FROM original.{table}")
                else:
                    conn.run("INSERT INTO main.events SELECT * FROM original.events WHERE revision <= ?", (point["revision"],))
                    for table, fields in (("mutes", "track, muted, revision"), ("rendered_with", "track, fact, value")):
                        conn.run(f"""
                            INSERT INTO main.{table} ({fields})
                            SELECT item.value ->> 0, item.value ->> 1, item.value ->> 2
                            FROM original.save_points AS p, json_each(p.{table}) AS item WHERE p.id = ?
                        """, (save_point,))
                conn.script("COMMIT")

        _publish(ws, file, origin, populate)
        return {"created": file, "target": work.file, "origin": origin,
                "hint": ("The new arrangement starts without save points or vocal recordings. The source is unchanged."
                         if point is not None else "The copy includes the work lock, any saved recordings and save points.")}
