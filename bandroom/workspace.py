"""A Bandroom project is a folder the user creates. This module owns its layout.

```
<project>/
  .bandroom/
    config.json      machine-local settings: agent tokens
    gate.db          the project's gate: one Bandroom process at a time acts on the work and the files kept here
    cache/           the selection made in the studio, and what each agent last saw
  Library/          the reference material the person brings in (songs, MIDI files), arranged as they like; Bandroom
                     makes the folder and changes nothing in it
  Resources/         the soundfonts, voicebanks and vocoders the songs play and sing with (bandroom init downloads the
                     default soundfont and its license; bandroom connect what is missing of them)
  Work/
    work.bandroom    the active work: the song, its history, the render of each vocal track and the mutes (bandroom/works.py)
    001.work.bak     a backup of a work, numbered; the person may rename the part between the number and .bak
  common.mid         where an export of the latest state goes, written only when one is asked for
  common.wav         where the finished song's WAV export goes, written only when one is asked for (bandroom/listening.py)
  exports/          where an export of an earlier revision goes
  AGENTS.md          project instructions for the assistant
  .mcp.json          tells the MCP client how to start the Bandroom MCP server
```

Everything about a song lives in its folder. Bandroom keeps no settings or data anywhere else on the computer. The
project is known by its ``.bandroom`` folder (``Workspace.project``: device and inode), which stays the same while the
active work is backed up, restored or replaced, and is not the project of a copy of the folder.
"""

from __future__ import annotations

import hmac
import json
import logging
import posixpath
import secrets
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
MAIN_AGENT_ID = "ai.main"
MCP_SERVER_NAME = "bandroom"
TOKEN_ENV = "BANDROOM_TOKEN"


@dataclass(frozen=True)
class Workspace:
    """A project folder (``root``, absolute) and the project it holds (``project``: its ``.bandroom`` folder's device
    and inode as it was found or made; None when not known)."""

    root: PurePosixPath
    project: tuple[str, str] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", PurePosixPath(str(self.root)))

    @property
    def dot(self) -> PurePosixPath:
        return self.root / BANDROOM_DIR

    @property
    def gate_path(self) -> PurePosixPath:
        return self.dot / "gate.db"

    @property
    def config_path(self) -> PurePosixPath:
        return self.dot / "config.json"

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
    def mcp_json(self) -> PurePosixPath:
        return self.root / ".mcp.json"

    @property
    def agent_guide(self) -> PurePosixPath:
        return self.root / "AGENTS.md"

    def exists(self) -> bool:
        """A project is a folder holding a ``.bandroom`` folder and a ``Work`` folder: ``bandroom init`` makes them,
        and the work folder may hold no active work (``bandroom.works``)."""
        return all(_kind(path) == "dir" for path in (self.dot, self.work_dir))

    def found(self) -> Workspace:
        """This folder with the project its ``.bandroom`` folder is now."""
        here = host.stat(self.dot)
        if here is None or here.kind != "dir":
            raise _not_a_project(str(self.root))
        return Workspace(self.root, here.identity)

    def contains(self, path: Any) -> bool:
        """Whether ``path``, its links followed, is in the project folder."""
        found, root = PurePosixPath(resolved(path)), PurePosixPath(resolved(self.root))
        return found == root or root in found.parents


def _kind(path: Any) -> str | None:
    found = host.stat(path)
    return None if found is None else found.kind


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
            hint="Move the project to a folder whose full path uses only ASCII characters, then run the command again.",
        )


def _not_a_project(start: str) -> BandroomError:
    return BandroomError(
        "NOT_A_PROJECT",
        f"No Bandroom project found at or above {start}",
        where=start,
        hint="Run `bandroom init` in your project folder first.",
    )


def find_workspace(start: Any) -> Workspace:
    """Find the project folder at or above ``start`` (like git does)."""
    begin = PurePosixPath(resolved(start))
    for candidate in (begin, *begin.parents):
        ws = Workspace(candidate)
        if ws.exists():
            check_ascii_path(candidate)
            return ws.found()
    raise _not_a_project(str(begin))


PROJECT_REPLACED_HINT = ("Projects were moved or swapped while Bandroom had this one open. Nothing was read or changed in the folder's "
                         "project now. Tell the person: restarting Bandroom (the AI app's server, or the studio) in that folder opens it.")


def _replaced() -> BandroomError:
    return BandroomError("PROJECT_REPLACED", "This folder no longer holds the project that was opened here", where="project",
                         hint=PROJECT_REPLACED_HINT)


def project_here(ws: Workspace) -> None:
    """PROJECT_REPLACED unless the folder's ``.bandroom`` is still the project ``ws`` was found with: what is kept in
    the folder (the work, settings, the selection, Resources/, exports) is then this project's. A lookup that
    fails otherwise is raised as it is."""
    if ws.project is None:
        return
    here = host.stat(ws.dot)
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


# --- config: machine-local settings, never part of the work ----------------


def new_token() -> str:
    return secrets.token_urlsafe(24)


CONFIG_HINT = ("The main agent runs `bandroom connect` in the project folder: it writes the settings again. Then ask the person to "
               "restart the MCP client there.")


def usable_token(value: Any) -> bool:
    """A token of the shape Bandroom gives (``new_token``): text, not empty, ASCII only (``hmac.compare_digest`` compares
    no other text). Any other value is no agent's token."""
    return isinstance(value, str) and value != "" and value.isascii()


def load_config(ws: Workspace) -> dict[str, Any]:
    """The machine-local settings: ``{"agents": {agent_id: {"token": ...}}}``."""
    try:
        config = read_json(ws.config_path)
    except FileNotFoundError as exc:
        raise BandroomError("CONFIG_MISSING", f"{ws.config_path} is missing", hint=CONFIG_HINT) from exc
    except (OSError, ValueError) as exc:
        raise BandroomError("BAD_CONFIG", f"{ws.config_path} cannot be read", hint=CONFIG_HINT) from exc
    if not isinstance(config, dict) or not isinstance(config.get("agents"), dict):
        raise BandroomError("BAD_CONFIG", f"{ws.config_path} holds no agents", hint=CONFIG_HINT)
    return config


def save_config(ws: Workspace, config: dict[str, Any]) -> None:
    write_json(ws.config_path, config, mode=0o600)


def give_main_agent_token(ws: Workspace, config: dict[str, Any]) -> str:
    """Give the main agent a new token in the settings ``config`` (any other agent kept as it is) and save them."""
    token = new_token()
    config["agents"][MAIN_AGENT_ID] = {"token": token}
    save_config(ws, config)
    return token


def agent_for_token(config: dict[str, Any], token: Any) -> str | None:
    """The agent the settings ``config`` give ``token`` to, compared in constant time and only between tokens of the shape
    Bandroom gives (``usable_token``): a value of another shape, given or kept, names no agent, and an entry of another
    shape is left as it is."""
    agents = config.get("agents")
    if not usable_token(token) or not isinstance(agents, dict):
        return None
    for agent_id, entry in sorted(agents.items()):
        kept = entry.get("token") if isinstance(entry, dict) else None
        if usable_token(kept) and hmac.compare_digest(kept, token):
            return agent_id
    return None


def mcp_args(ws: Workspace) -> list[str]:
    """What a client starts this project's MCP server with, after the Node.js that runs Bandroom: the one place the
    entry ``bandroom connect`` writes (``mcp_entry``) and the check of it (``doctor``) both take them from."""
    return [f"{host.root()}/dist/main.mjs", "mcp", "--project", str(ws.root)]


def mcp_entry(ws: Workspace, token: str) -> dict[str, Any]:
    """How a client starts the server: this Node.js, this Bandroom, this project, this agent's token."""
    return {
        "type": "stdio",
        "command": host.node(),
        "args": mcp_args(ws),
        "env": {TOKEN_ENV: token},
    }


MCP_JSON_HINT = ("Bandroom changes only its own 'bandroom' entry and keeps the rest of .mcp.json as it is, so it leaves this file "
                 "alone. Ask the person to correct .mcp.json or remove it, then run the command again.")


def read_mcp_json(ws: Workspace) -> dict[str, Any]:
    """What .mcp.json holds, for its servers (``mcpServers``) to be read or the bandroom entry put among them: none when
    there is no file. A file that is not a JSON object, or whose ``mcpServers`` is not an object, is BAD_MCP_JSON: what
    else it holds is the person's, so only they can put it right; ``bandroom connect`` writes the bandroom entry only
    into an object of servers. A file this computer does not let Bandroom read is BAD_MCP_JSON with why: neither absent
    nor invalid, and left as it is."""
    try:
        data = read_json(ws.mcp_json)
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise BandroomError(
            "BAD_MCP_JSON", f"{ws.mcp_json} cannot be read: {exc.strerror or exc}", where=str(ws.mcp_json),
            hint="Bandroom left it as it is. Ask the person to check that they can read and write .mcp.json (its permissions), "
                 "then run the command again.",
        ) from exc
    except ValueError as exc:
        raise BandroomError("BAD_MCP_JSON", f"{ws.mcp_json} is not valid JSON: {exc}", where=str(ws.mcp_json), hint=MCP_JSON_HINT) from exc
    if not isinstance(data, dict):
        raise BandroomError("BAD_MCP_JSON", f"{ws.mcp_json} must contain a JSON object", where=str(ws.mcp_json), hint=MCP_JSON_HINT)
    if not isinstance(data.get("mcpServers", {}), dict):
        raise BandroomError("BAD_MCP_JSON", f"{ws.mcp_json}: mcpServers must be an object of servers", where=str(ws.mcp_json), hint=MCP_JSON_HINT)
    return data


def write_mcp_json(ws: Workspace, token: str, data: dict[str, Any] | None = None) -> None:
    """Add or update the bandroom entry in .mcp.json, keeping everything else in it: ``data``, what the file holds as
    ``read_mcp_json`` read it (read now when not given)."""
    data = read_mcp_json(ws) if data is None else data
    data.setdefault("mcpServers", {})[MCP_SERVER_NAME] = mcp_entry(ws, token)
    write_json(ws.mcp_json, data, mode=0o600)


def connect(ws: Workspace) -> dict[str, Any]:
    """Rewrite the main agent's .mcp.json entry for this folder and this Node.js. A .mcp.json Bandroom cannot write its
    entry into (``read_mcp_json``) is refused before anything is written. Settings that are missing or cannot be read are
    written again, with a new token for the main agent; so is the main agent's entry when it holds no token of the shape
    Bandroom gives (``usable_token``). Any other agent's entry is kept as it is."""
    data = read_mcp_json(ws)
    try:
        config = load_config(ws)
    except BandroomError:
        config = {"agents": {}}
    entry = config["agents"].get(MAIN_AGENT_ID)
    if not isinstance(entry, dict) or not usable_token(entry.get("token")):
        give_main_agent_token(ws, config)
    token = config["agents"][MAIN_AGENT_ID]["token"]
    write_mcp_json(ws, token, data)
    return mcp_entry(ws, token)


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
        host.make_dir(ws.cache_dir, parents=True)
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
