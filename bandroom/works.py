"""Independent works in one project. The project gate protects both the choice and file operations.

The identity used for active-work checks lasts for one opening. Reopening the current file changes nothing.
The work row travels with a file, so its ID alone cannot distinguish two filesystem copies. A switch away
and back must also retire actions still waiting on the original opening.
"""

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
from bandroom.workspace import WORKS_DIR, Workspace, drop, gate, put_new, read_json, write_json

WORK_SUFFIX = ".bandroom"
FIRST_FILE = "song" + WORK_SUFFIX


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
    require(file.endswith(WORK_SUFFIX) and file.removesuffix(WORK_SUFFIX).strip() and "/" not in file and "\\" not in file and "\0" not in file,
            "BAD_ARGUMENT", "Give a single filename ending in .bandroom", where="file", hint=f"Use a filename inside {WORKS_DIR}/, without the folder.")
    if not _folder(ws):
        raise BandroomError("NO_WORK", f"The project has no {WORKS_DIR}/ folder", where="work", hint="Ask the person to check the project folder.")
    return ws.works_dir / file


def _choice(ws: Workspace) -> tuple[str, str] | None:
    """Only absence allows an implicit first opening. Never substitute another file for a lost choice."""
    found = host.lstat(ws.active_path)
    if found is None:
        return None
    if found.kind == "file":
        try:
            value = read_json(ws.active_path)
            if isinstance(value, dict) and all(isinstance(value.get(k), str) and value[k] for k in ("file", "opening")):
                return value["file"], value["opening"]
        except (OSError, ValueError) as exc:
            logging.getLogger(__name__).error("Could not read the active work choice", exc_info=exc)
    raise BandroomError("NO_WORK", "The project's active choice cannot be read", where="work",
                        hint="Use get_works. Open a file with open_work only on the person's request. No other work was chosen.")


def _active(ws: Workspace) -> tuple[str, str | None]:
    choice = _choice(ws)
    if choice is not None:
        return choice
    files = entries(ws)
    if not files:
        raise BandroomError("NO_WORK", f"There is no work in {WORKS_DIR}/", where="work",
                            hint="The main agent can use create_work when the person asks for a new song.")
    require(len(files) == 1, "WORK_AMBIGUOUS", "Several works are present and none is open", where="work",
            hint="Use get_works and open only the requested file with open_work. Ask which one if unclear.")
    return files[0], None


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
        "WORK_REPLACED", "The work this action was for is no longer open", where="work",
        hint="Read the active work with join or the default get_state summary and decide again from that answer.",
    )


def _readable(path: Any, name: str) -> None:
    from bandroom.core.events import EventStore

    EventStore.private(path, name=name).state  # noqa: B018 (requires a replayable song and main agent)


@contextmanager
def _published(done: str) -> Iterator[None]:
    """Once the file or choice is in place, a later failure cannot be reported as a refusal."""
    try:
        yield
    except (OSError, DbError, BandroomError) as exc:
        logging.getLogger(__name__).error("Finishing work publication failed", exc_info=exc)
        raise BandroomError("WORK_UNCONFIRMED", f"{done}, but the following step failed: {_cause(exc)}", where="work",
                            hint="Use get_works and join to check the file and active work before trying again.") from exc


@contextmanager
def opened(ws: Workspace, *, expect: str | None = None, choose: str | None = None) -> Iterator[tuple[Db, WorkFile]]:
    """One active file, inside the project gate. Only an explicit open may change the choice."""
    with gate(ws):
        if choose is None:
            file, opening = _active(ws)
        else:
            file = choose
            try:
                choice = _choice(ws)
            except BandroomError:
                choice = None  # an explicit, checked choice can replace an unreadable one
        with _file(ws, file) as (conn, found, stamp):
            if choose is not None:
                # Use the directory entry's spelling even on case-insensitive volumes.
                file = PurePosixPath(host.realpath(conn.path)).name
                opening = choice[1] if choice and choice[0] == file else None
            if opening is None and expect is not None:
                raise replaced_work()
            if choose is not None or opening is None:
                _readable(conn.path, file)
            if opening is None:
                opening = secrets.token_hex(16)
                try:
                    write_json(ws.active_path, {"file": file, "opening": opening})
                except OSError as exc:
                    logging.getLogger(__name__).error("Selecting %s failed", file, exc_info=exc)
                    raise BandroomError("WORK_FAILED", f"Could not select {file}: {_cause(exc)}", where="file",
                                        hint="Check the project storage and permissions. Use get_works to check what is open.") from exc
                with _published(f"{file} was selected"):
                    host.sync(ws.dot)
            identity = sha256_hex([ws.project, opening, file, found.identity, stamp["id"]])[:32]
            if expect is not None and identity != expect:
                raise replaced_work()
            yield conn, WorkFile(identity, file, stamp["made"], stamp["origin"])


def open_work(ws: Workspace, file: str) -> dict[str, Any]:
    with opened(ws, choose=file) as (_, work):
        return {"work": work.to_dict(), "hint": "Read this song with join or get_state before editing."}


def get_works(ws: Workspace) -> dict[str, Any]:
    """Check headers only. An unavailable sibling cannot hide the other works."""
    with gate(ws):
        files = entries(ws)
        result: dict[str, Any] = {"works": [], "active": None}
        try:
            choice = _choice(ws)
            if choice:
                result["active"] = choice[0]
                if choice[0] not in files:
                    files.append(choice[0])
        except BandroomError as exc:
            result["unavailable"] = exc.to_dict()
        for file in files:
            row = {"file": file}
            try:
                with _file(ws, file, readonly=True):
                    pass
            except BandroomError as exc:
                row["unavailable"] = exc.to_dict()
            result["works"].append(row)
        return result


def holds(ws: Workspace, folder: host.Stat | None, file: host.Stat) -> bool:
    """Protect every work and any existing backups through directory aliases and case variants."""
    if folder is not None and folder.identity == ws.project:
        choice = host.lstat(ws.active_path)
        return choice is not None and choice.identity == file.identity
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


def new_work(ws: Workspace, file: str, song: dict[str, Any]) -> dict[str, Any]:
    from bandroom.core.events import EventStore

    with gate(ws):
        try:
            choice = _choice(ws)
        except BandroomError as exc:
            choice = None
            unavailable = exc.to_dict()
        else:
            unavailable = None
        first = not entries(ws) and not choice and not unavailable
        _publish(ws, file, {"kind": "new"}, lambda staged: first_events(EventStore.private(staged, song=False), **song))
        with _published(f"{file} was created"):
            if first:
                open_work(ws, file)
                return {"created": file, "active": file}
            return {"created": file, "active": choice[0] if choice else None,
                    **({"unavailable": unavailable} if unavailable else {})}


def save_point(ws: Workspace, name: str, *, expect: str | None) -> dict[str, Any]:
    """One statement captures the revision and both sets of facts that can change between song edits."""
    from bandroom.core.events import utc_now

    require(bool(name.strip()), "BAD_ARGUMENT", "Give the save point a name", where="name")
    with opened(ws, expect=expect) as (conn, work):
        point = secrets.token_hex(16)
        saving = False
        try:
            conn.script("BEGIN IMMEDIATE")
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


def get_save_points(ws: Workspace, file: str | None) -> dict[str, Any]:
    """A targeted read needs neither a switch nor a score replay."""
    with gate(ws):
        if file is None:
            file, _ = _active(ws)
        with _file(ws, file, readonly=True) as (conn, _, _):
            try:
                rows = conn.execute("SELECT id, name, saved, revision FROM save_points ORDER BY rowid")
            except DbError as exc:
                raise not_read(file, exc) from exc
            return {"file": PurePosixPath(host.realpath(conn.path)).name, "save_points": [dict(row) for row in rows]}


def copy_work(ws: Workspace, file: str, save_point: str | None, *, expect: str | None) -> dict[str, Any]:
    """Copy raw events, never write them as new edits. The source stays active throughout."""
    with opened(ws, expect=expect) as (source, work):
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
        return {"created": file, "active": work.file, "origin": origin,
                "hint": ("The new arrangement starts without save points or vocal recordings. The source is unchanged."
                         if point is not None else "The copy includes any saved recordings and save points.")}
