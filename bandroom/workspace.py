"""A Bandroom project is a folder the user creates. This module owns its layout.

```
<project>/
  .bandroom/
    project.db       event log (the source of truth)
    config.json      machine-local settings: agent tokens
    cache/           the selection made in the studio, and the revision each agent last saw
    listening/       the person's listening permission, and each common audio output released for an AI (bandroom/listening.py)
  soundfonts/        the soundfont the song plays with (bandroom init downloads the default; bandroom connect downloads a missing one)
  common.mid         where an export of the latest state goes, written only when one is asked for
  exports/           where an export of an earlier revision goes
  AGENTS.md          project instructions for the assistant
  .mcp.json          tells the MCP client how to start the Bandroom MCP server
```

Everything about a song lives in its folder. Bandroom keeps no settings or
data anywhere else on the computer.
"""

from __future__ import annotations

import fcntl
import hmac
import json
import logging
import os
import secrets
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bandroom.errors import BandroomError
from bandroom.jsonutil import is_whole, json_text

BANDROOM_DIR = ".bandroom"
MAIN_AGENT_ID = "ai.main"
MCP_SERVER_NAME = "bandroom"
TOKEN_ENV = "BANDROOM_TOKEN"


@dataclass(frozen=True)
class Workspace:
    root: Path

    @property
    def dot(self) -> Path:
        return self.root / BANDROOM_DIR

    @property
    def db_path(self) -> Path:
        return self.dot / "project.db"

    @property
    def config_path(self) -> Path:
        return self.dot / "config.json"

    @property
    def cache_dir(self) -> Path:
        return self.dot / "cache"

    @property
    def soundfonts_dir(self) -> Path:
        return self.root / "soundfonts"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    @property
    def common_mid(self) -> Path:
        return self.root / "common.mid"

    @property
    def mcp_json(self) -> Path:
        return self.root / ".mcp.json"

    @property
    def agent_guide(self) -> Path:
        return self.root / "AGENTS.md"

    def exists(self) -> bool:
        """A project is a folder holding an event log. ``bandroom init`` puts the log in place last, once the song is
        created, so a folder with one is a whole project; a `.bandroom/` folder without one is not a project."""
        return self.db_path.is_file()


def check_ascii_path(path: Path) -> None:
    """Reject project paths with non-ASCII characters anywhere in the absolute path."""
    text = str(path.resolve())
    if not text.isascii():
        raise BandroomError(
            "NON_ASCII_PATH",
            f"The project path contains non-ASCII characters: {text}",
            where=text,
            hint="Move the project to a folder whose full path uses only ASCII characters, then run the command again.",
        )


def find_workspace(start: Path) -> Workspace:
    """Find the project folder at or above ``start`` (like git does)."""
    start = start.resolve()
    for candidate in (start, *start.parents):
        ws = Workspace(candidate)
        if ws.exists():
            check_ascii_path(candidate)
            return ws
    raise BandroomError(
        "NOT_A_PROJECT",
        f"No Bandroom project found at or above {start}",
        where=str(start),
        hint="Run `bandroom init` in your project folder first.",
    )


# --- files ---------------------------------------------------------------


def staged_bytes(folder: Path, name: str, data: bytes, *, mode: int | None = None) -> Path:
    """``data`` in a new temporary file in ``folder``, beside where ``name`` goes, for the caller to put in place; none
    is left when this fails."""
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=f".{name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if mode is not None:
            os.chmod(tmp, mode)
    except BaseException:
        discard(Path(tmp))
        raise
    return Path(tmp)


def discard(path: Path) -> None:
    """Remove a temporary file that is not wanted, if it is there."""
    if os.path.lexists(path):
        os.unlink(path)


def drop(path: Path) -> None:
    """``discard``, where a file that cannot be removed changes nothing of what was done or why something failed: it is
    left, and told on the error output."""
    try:
        discard(path)
    except OSError as exc:
        logging.getLogger(__name__).error("Could not remove %s", path, exc_info=exc)


def atomic_write_bytes(path: Path, data: bytes, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = staged_bytes(path.parent, path.name, data, mode=mode)
    try:
        os.replace(tmp, path)
    except BaseException:
        discard(tmp)
        raise


@contextmanager
def folder_lock(folder: Path) -> Iterator[int]:
    """An exclusive lock on ``folder`` for the short time a Bandroom process reads and changes what it holds, so two
    of them do not act on the same file at once; the folder's open descriptor, to act on its entries by. Programs
    other than Bandroom do not take it."""
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield fd
    finally:
        os.close(fd)  # which releases the lock


def atomic_write_text(path: Path, text: str, *, mode: int | None = None) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), mode=mode)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj: Any, *, mode: int | None = None) -> None:
    atomic_write_text(path, json_text(obj, indent=2, ensure_ascii=False, end="\n"), mode=mode)


# --- config: machine-local settings, never part of the event log ----------


def new_token() -> str:
    return secrets.token_urlsafe(24)


CONFIG_HINT = "Run `bandroom connect` in the project folder: it writes the settings again, then restart the MCP client there."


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


def agent_for_token(config: dict[str, Any], token: str) -> str | None:
    for agent_id, entry in sorted(config.get("agents", {}).items()):
        if hmac.compare_digest(entry.get("token", ""), token):
            return agent_id
    return None


def mcp_entry(ws: Workspace, token: str) -> dict[str, Any]:
    """How a client starts the server: this Python, this project, this agent's token."""
    if not sys.executable:
        raise BandroomError("NO_PYTHON", "Cannot tell which Python runs Bandroom", hint="Run bandroom from a normal Python installation.")
    return {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-m", "bandroom", "mcp", "--project", str(ws.root)],
        "env": {TOKEN_ENV: token},
    }


def write_mcp_json(ws: Workspace, token: str) -> None:
    """Add or update the bandroom entry in .mcp.json, keeping any other servers."""
    data: dict[str, Any] = {}
    if ws.mcp_json.exists():
        try:
            data = read_json(ws.mcp_json)
        except json.JSONDecodeError as exc:
            raise BandroomError(
                "BAD_MCP_JSON",
                f"{ws.mcp_json} is not valid JSON: {exc}",
                where=str(ws.mcp_json),
                hint="Fix or remove .mcp.json, then run the command again.",
            ) from exc
        if not isinstance(data, dict):
            raise BandroomError("BAD_MCP_JSON", f"{ws.mcp_json} must contain a JSON object", where=str(ws.mcp_json))
    servers = data.setdefault("mcpServers", {})
    servers[MCP_SERVER_NAME] = mcp_entry(ws, token)
    write_json(ws.mcp_json, data, mode=0o600)


def connect(ws: Workspace) -> dict[str, Any]:
    """Rewrite the main agent's .mcp.json entry for this folder and this Python. Settings that are missing or cannot be
    read are written again, with a new token for the main agent."""
    try:
        config = load_config(ws)
    except BandroomError:
        config = {"agents": {}}
    entry = config["agents"].get(MAIN_AGENT_ID)
    if not isinstance(entry, dict) or not isinstance(entry.get("token"), str):
        give_main_agent_token(ws, config)
    token = config["agents"][MAIN_AGENT_ID]["token"]
    write_mcp_json(ws, token)
    return mcp_entry(ws, token)


# --- what each agent has seen: machine-local, never part of the event log --


def _seen_path(ws: Workspace) -> Path:
    return ws.cache_dir / "seen.json"


@contextmanager
def seen_revisions(ws: Workspace) -> Iterator[dict[str, Any]]:
    """The revision each agent has seen, as the file holds it (none when there is no file yet), for one Bandroom
    process at a time: the cache folder stays locked (``folder_lock``) from this read until the caller has kept what it
    told (``keep_seen``). A file that cannot be read or holds no object is an error, and is left as it is."""
    ws.cache_dir.mkdir(parents=True, exist_ok=True)
    with folder_lock(ws.cache_dir):
        path = _seen_path(ws)
        seen = read_json(path) if path.exists() else {}
        if not isinstance(seen, dict):
            raise ValueError(f"{path} holds no object")
        yield seen


def last_seen(seen: dict[str, Any], agent: str) -> int | None:
    """The revision ``agent`` has seen, from ``seen_revisions``; None before its first answer."""
    value = seen.get(agent)
    return value if is_whole(value) else None


def keep_seen(ws: Workspace, seen: dict[str, Any], agent: str, revision: int) -> None:
    """Keep ``revision`` as what ``agent`` has seen, inside ``seen_revisions``: never lower than what is kept, and every
    other agent's as it was read."""
    kept = last_seen(seen, agent)
    if kept is None or kept < revision:
        write_json(_seen_path(ws), {**seen, agent: revision})
