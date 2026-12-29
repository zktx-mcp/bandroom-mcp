"""A Bandroom project is a folder the user creates and opens in their AI app. This module owns its layout.

```
<project>/
  .bandroom/
    gate.db          the project's gate: one Bandroom process at a time acts on the work and the files kept here
    cache/           the selection made in the studio, what each agent last saw, and the singing engine's folder while it sings
  Library/          the reference material the person brings in (songs, MIDI files), arranged as they like; Bandroom
                     makes the folder and changes nothing in it
  Resources/         the soundfonts, voicebanks and vocoders the songs play and sing with (bandroom-mcp init downloads
                     the default soundfont and its license; bandroom-mcp connect what is missing of them)
  Work/
    work.bandroom    the active work: the song, its history, the render of each vocal track and the mutes (bandroom/works.py)
    001.work.bak     a backup of a work, numbered; the person may rename the part between the number and .bak
  common.mid         where an export of the latest state goes, written only when one is asked for
  common.wav         where the finished song's WAV export goes, written only when one is asked for (bandroom/listening.py)
  exports/          where an export of an earlier revision goes
  AGENTS.md          project instructions for the assistant
```

Everything about a song lives in its folder. Bandroom keeps no settings or song data anywhere else on the computer: what
an installed Bandroom keeps in the person's cache folder is its singing engine alone (``src/engine.mts``). The
project is known by its ``.bandroom`` folder (``Workspace.project``: device and inode), which stays the same while the
active work is backed up, restored or replaced, and is not the project of a copy of the folder. Bandroom's own entries
there (``.bandroom``, its cache folder, ``AGENTS.md``) are taken only as they are in the folder: a link there leads to
another place and is not followed, as ``Work/`` and ``Resources/`` are not.

Bandroom acts on one folder only: the one it was started in (``project_in``). The AI app starts the MCP server in the
folder the person opened, and Bandroom's commands act on the folder they are run in. No folder is looked for above
it, and no command takes another folder's path: to work on another project, the person opens its folder in the app.
A server started where there is no project yet keeps that folder by what it is (``waiting_in``), so the project it
opens later is one made in that folder, never one another folder put at its path brings (``project_made_in``).
"""

from __future__ import annotations

import errno
import json
import logging
import posixpath
import shlex
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from bandroom import host
from bandroom.errors import BandroomError
from bandroom.jsonutil import is_whole, json_text

BANDROOM_DIR = ".bandroom"
WORK_DIR = "Work"
RESOURCES_DIR = "Resources"
LIBRARY_DIR = "Library"
MAIN_AGENT_ID = "ai.main"  # the one agent every MCP call is made as: Bandroom does not tell AI apps apart
COMMAND = "bandroom-mcp"  # Bandroom's command, as its package installs it


@dataclass(frozen=True)
class Workspace:
    """A project folder (``root``, absolute) and the project it holds (``project``: its ``.bandroom`` folder's device
    and inode as it was found or made; None when not known). ``folder``: the folder's own device and inode, for one
    that held no project when Bandroom was started in it (``waiting_in``); None otherwise."""

    root: PurePosixPath
    project: tuple[str, str] | None = None
    folder: tuple[str, str] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", PurePosixPath(str(self.root)))

    @property
    def dot(self) -> PurePosixPath:
        return self.root / BANDROOM_DIR

    @property
    def gate_path(self) -> PurePosixPath:
        return self.dot / "gate.db"

    @property
    def cache_dir(self) -> PurePosixPath:
        return self.dot / "cache"

    @property
    def resources_dir(self) -> PurePosixPath:
        return self.root / RESOURCES_DIR

    @property
    def library_dir(self) -> PurePosixPath:
        return self.root / LIBRARY_DIR

    @property
    def work_dir(self) -> PurePosixPath:
        return self.root / WORK_DIR

    @property
    def exports_dir(self) -> PurePosixPath:
        return self.root / "exports"

    @property
    def common_mid(self) -> PurePosixPath:
        return self.root / "common.mid"

    @property
    def common_wav(self) -> PurePosixPath:
        return self.root / "common.wav"

    @property
    def agent_guide(self) -> PurePosixPath:
        return self.root / "AGENTS.md"

    def exists(self) -> bool:
        """A project is a folder holding a ``.bandroom`` folder of its own (``own_dot``) and a ``Work`` folder:
        ``bandroom-mcp init`` makes them, and the work folder may hold no active work (``bandroom.works``, which
        refuses a ``Work`` that is a link)."""
        return own_dot(self) is not None and _kind(self.work_dir) == "dir"

    def found(self) -> Workspace:
        """This folder with the project its own ``.bandroom`` folder is now."""
        here = own_dot(self)
        if here is None:
            raise not_a_project(str(self.root))
        return Workspace(self.root, here.identity)

    def contains(self, path: Any) -> bool:
        """Whether ``path``, its links followed, is in the project folder."""
        found, root = PurePosixPath(resolved(path)), PurePosixPath(resolved(self.root))
        return found == root or root in found.parents


def _kind(path: Any) -> str | None:
    found = host.stat(path)
    return None if found is None else found.kind


def own_dot(ws: Workspace) -> host.Stat | None:
    """The folder's ``.bandroom`` as it is there, when it is a folder of the folder's own: None for nothing there, and
    for a link (what it leads to is another place's, its gate and cache included) or anything else."""
    here = host.lstat(ws.dot)
    return here if here is not None and here.kind == "dir" else None


def own_cache(ws: Workspace) -> PurePosixPath:
    """The project's cache folder (``.bandroom/cache``), where it is or is to be made: refused (an OSError, as the storage
    refusing it) when something else is there, a link to another place included, so nothing is read or kept through it.
    What is there is left as it is."""
    here = host.lstat(ws.cache_dir)
    if here is not None and here.kind != "dir":
        link = here.kind == "link"
        raise OSError(errno.ELOOP if link else errno.ENOTDIR, "it is a link to another place" if link else "it is not a folder",
                      str(ws.cache_dir))
    return ws.cache_dir


def resolved(path: Any) -> str:
    """``path`` made absolute (from the working directory) with its links followed as far as it exists."""
    text = str(path)
    if not text.startswith("/"):
        text = posixpath.join(host.cwd(), text)
    text = posixpath.normpath(text)
    try:
        return host.realpath(text)
    except FileNotFoundError:
        parent, name = posixpath.split(text)
        return text if parent == text else posixpath.join(resolved(parent), name)


def check_ascii_path(path: Any) -> None:
    """Reject project paths with non-ASCII characters anywhere in the absolute path."""
    text = resolved(path)
    if not text.isascii():
        raise BandroomError(
            "NON_ASCII_PATH",
            f"The project path contains non-ASCII characters: {text}",
            where=text,
            hint="Run nothing here. Ask the person to move or rename the folder so that its full path uses only ASCII "
                 "characters, then to open it in the app.",
        )


def command(*args: str) -> str:
    """The command line that runs Bandroom's command ``args`` with this installation (the Node.js and the Bandroom this
    process runs), as a shell takes it: the AI app may have started Bandroom with no ``bandroom-mcp`` on the PATH
    (``npx``, a plugin), and one that is there may be another installation, of another version."""
    return shlex.join([host.node(), f"{host.root()}/dist/main.mjs", *args])


def not_a_project(folder: str, init: str = f"{COMMAND} init") -> BandroomError:
    """NOT_A_PROJECT: ``folder`` holds no Bandroom project; ``init``: the command that makes one there."""
    return BandroomError(
        "NOT_A_PROJECT",
        f"No Bandroom project in {folder}",
        where=folder,
        hint=f"Bandroom works only in the folder it was started in. If that is the folder the person opened in the AI app and they "
             f"ask to use Bandroom there or for a new song, run `{init}` in it, tell them what it printed, and Bandroom's tools then "
             "work on that project. Otherwise run nothing: the person opens the song's folder in the app; Bandroom never looks in "
             "another folder by itself.",
    )


def project_in(folder: Any, *, init: str = f"{COMMAND} init") -> Workspace:
    """The project in ``folder`` itself (NOT_A_PROJECT otherwise, with ``init`` the command that makes one there): no
    folder above it is looked at, as no other folder is Bandroom's to act on."""
    root = PurePosixPath(resolved(folder))
    ws = Workspace(root)
    if not ws.exists():
        raise not_a_project(str(root), init)
    check_ascii_path(root)
    return ws.found()


def waiting_in(folder: Any) -> Workspace:
    """The folder ``folder``, which holds no project, kept by what it is now (``Workspace.folder``): the folder a server
    started there serves once a project is made in it (``project_made_in``)."""
    root = PurePosixPath(resolved(folder))
    here = host.stat(root)
    return Workspace(root, folder=None if here is None else here.identity)


def project_made_in(ws: Workspace) -> Workspace:
    """The project made in the folder ``ws`` was kept as (``waiting_in``) since: NOT_A_PROJECT while it holds none (with
    the command that makes one there with this installation); PROJECT_REPLACED when the folder at its path is another
    one now, moved or swapped in, whose project is not read. The folder is looked at before its project is and again
    after, so the project found is in the folder kept."""
    _same_folder(ws)
    found = project_in(ws.root, init=command("init"))
    _same_folder(ws)
    return found


def _same_folder(ws: Workspace) -> None:
    here = host.stat(ws.root)
    if here is None or here.identity != ws.folder:
        raise _replaced("The folder Bandroom was started in is no longer at this path")


PROJECT_REPLACED_HINT = ("Folders were moved or swapped while Bandroom had this one open. Nothing was read or changed in what the folder "
                         "holds now. Tell the person: restarting Bandroom (the AI app's server, or the studio) in that folder opens it.")


def _replaced(message: str = "This folder no longer holds the project that was opened here") -> BandroomError:
    return BandroomError("PROJECT_REPLACED", message, where="project", hint=PROJECT_REPLACED_HINT)


def project_here(ws: Workspace) -> None:
    """PROJECT_REPLACED unless the folder's own ``.bandroom`` (``own_dot``) is still the project ``ws`` was found with:
    what is kept in the folder (the work, settings, the selection, Resources/, exports) is then this project's. A
    lookup that fails otherwise is raised as it is."""
    if ws.project is None:
        return
    here = own_dot(ws)
    if here is None or here.identity != ws.project:
        raise _replaced()


@contextmanager
def gate(ws: Workspace) -> Iterator[None]:
    """The project's gate held while inside (``host.gate``), for the project ``ws`` was found with only
    (``project_here``, before and once held): every Bandroom process acts on the work and on what is kept in the
    project folder only inside it, so none acts on a file another is changing. Programs other than Bandroom do not take
    it."""
    project_here(ws)
    with host.gate(ws.gate_path):
        project_here(ws)
        yield


# --- files ---------------------------------------------------------------------------------------------------------


def staged_bytes(folder: Any, name: str, data: bytes | Iterable[bytes], *, mode: int | None = None) -> str:
    """``data`` (bytes, or the parts of them as they come) in a new temporary file of its own in ``folder``, beside where
    ``name`` goes, for the caller to put in place. When this fails, its own failure is raised, and no temporary file is
    left."""
    return host.stage(folder, name, data if isinstance(data, bytes) else b"".join(data), mode=mode)


def put_new(staged: Any, target: Any) -> None:
    """The staged file ``staged`` put in place at ``target`` whole, as a new file, never over another: a name already
    taken, whatever by, is left as it is (FileExistsError). The link decides: once it is made the file is there; the
    staged name, wanted no more either way, is removed after it, and one that cannot be removed changes nothing of what
    was done or why it failed (``drop``)."""
    try:
        host.link(staged, target)
    finally:
        drop(staged)


def discard(path: Any) -> None:
    """Remove a temporary file that is not wanted, if it is there."""
    if host.lstat(path) is not None:
        host.unlink(path)


def drop(path: Any) -> None:
    """``discard``, where a file that cannot be removed changes nothing of what was done or why something failed: it is
    left, and told on the error output."""
    try:
        discard(path)
    except OSError as exc:
        logging.getLogger(__name__).error("Could not remove %s", path, exc_info=exc)


def atomic_write_bytes(path: Any, data: bytes, *, mode: int | None = None) -> None:
    target = PurePosixPath(str(path))
    host.make_dir(target.parent, parents=True)
    tmp = staged_bytes(target.parent, target.name, data, mode=mode)
    try:
        host.rename(tmp, target)
    except BaseException:
        drop(tmp)
        raise


def atomic_write_text(path: Any, text: str, *, mode: int | None = None) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), mode=mode)


def read_json(path: Any) -> Any:
    return json.loads(host.read_text(path))


def write_json(path: Any, obj: Any, *, mode: int | None = None) -> None:
    atomic_write_text(path, json_text(obj, indent=2, ensure_ascii=False, end="\n"), mode=mode)


# --- what each agent has seen: machine-local, never part of the work -------


def _seen_path(ws: Workspace) -> PurePosixPath:
    return ws.cache_dir / "seen.json"


@contextmanager
def seen_revisions(ws: Workspace) -> Iterator[dict[str, Any]]:
    """What each agent has seen, as the file holds it (none when there is no file yet): the work it was last answered
    in and its revision there, the news it has been told. Read and kept inside the project's gate (``gate``), from this
    read until the caller has kept what it told (``keep_seen``). A file that cannot be read or holds no object is an
    error, and is left as it is."""
    with gate(ws):
        host.make_dir(own_cache(ws), parents=True)
        path = _seen_path(ws)
        seen = read_json(path) if host.lstat(path) is not None else {}
        if not isinstance(seen, dict):
            raise ValueError(f"{path} holds no object")
        yield seen


def seen_work(seen: dict[str, Any], agent: str) -> str | None:
    """The work ``agent`` was last answered in (its id, ``bandroom.works``), from ``seen_revisions``: what its news is
    told from; None before its first answer."""
    value = seen.get(agent)
    work = value.get("work") if isinstance(value, dict) else None
    return work if isinstance(work, str) else None


def last_seen(seen: dict[str, Any], agent: str, work: str | None) -> int | None:
    """The revision ``agent`` has seen of the work ``work``, from ``seen_revisions``; None before its first answer there."""
    value = seen.get(agent)
    if work is None or seen_work(seen, agent) != work:
        return None
    revision = value.get("revision")
    return revision if is_whole(revision) else None


def keep_seen(ws: Workspace, seen: dict[str, Any], agent: str, work: str, revision: int) -> None:
    """Keep ``revision`` of ``work`` as what ``agent`` has been told, inside ``seen_revisions``: never lower than what
    is kept of that work; every other agent's as it was read."""
    kept = last_seen(seen, agent, work)
    entry: dict[str, Any] = {"work": work, "revision": revision if kept is None else max(kept, revision)}
    if seen.get(agent) != entry:
        write_json(_seen_path(ws), {**seen, agent: entry})
