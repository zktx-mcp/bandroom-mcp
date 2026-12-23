"""`bandroom doctor`: check the environment and the project."""

from __future__ import annotations

import errno
import sys
from dataclasses import dataclass
from typing import Any

from bandroom import host
from bandroom.core.events import EventStore
from bandroom.core.state import state_hash
from bandroom.errors import BandroomError
from bandroom.soundfont import SHOWN, soundfont_folder, soundfont_sounds
from bandroom.workspace import (
    MCP_SERVER_NAME,
    TOKEN_ENV,
    Workspace,
    agent_for_token,
    find_workspace,
    load_config,
    mcp_args,
    read_mcp_json,
)

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


def run_checks(path: Any) -> list[Check]:
    checks = [_python()]
    checks.extend(_project(path))
    return checks


def _python() -> Check:
    version = ".".join(str(v) for v in sys.version_info[:3])
    if sys.version_info >= (3, 11):
        return Check("python", OK, version)
    return Check("python", FAIL, f"{version}; Bandroom needs 3.11 or newer")


def _project(path: Any) -> list[Check]:
    try:
        ws = find_workspace(path)
    except BandroomError as exc:
        status = FAIL if exc.code == "NON_ASCII_PATH" else WARN
        return [Check("project", status, f"{exc.message}. {exc.hint or ''}".strip())]

    checks = [Check("project", OK, str(ws.root))]
    try:
        with EventStore.open(ws) as store:
            state = store.state  # one read: the revision and the hash are of the same state
        checks.append(Check("event log", OK, f"{state['revision']} events, state {state_hash(state)[:12]}"))
    except BandroomError as exc:
        checks.append(Check("event log", FAIL, f"{exc.message}. {exc.hint or ''}".strip()))
    except Exception as exc:  # report, don't crash the doctor
        checks.append(Check("event log", FAIL, str(exc)))

    try:
        config = load_config(ws)
    except BandroomError as exc:
        return [*checks, Check("config", FAIL, f"{exc.message}. {exc.hint}")]
    checks.append(_mcp_json(ws, config))
    checks.append(_soundfonts(ws))
    return checks


def _mcp_json(ws: Workspace, config: dict) -> Check:
    """Check this project's local MCP server entry: each part a client starts the server with, as the entry
    ``bandroom connect`` writes holds it (``mcp_entry``), checked to be of that shape before it is used: what can be told
    here, without starting it (a program file this computer may run, those arguments, this project's token). What
    connect writes again is told to be fixed by it; a file it leaves alone (``read_mcp_json``) is told as such. The
    token is never shown."""
    fix = "run `bandroom connect` in the project folder"
    try:
        servers = read_mcp_json(ws).get("mcpServers", {})
    except BandroomError as exc:
        return Check(".mcp.json", FAIL, f"{exc.message}. {exc.hint}")
    entry = servers.get(MCP_SERVER_NAME)
    if not isinstance(entry, dict):
        return Check(".mcp.json", FAIL, f"no '{MCP_SERVER_NAME}' server entry; {fix}")
    command, args, env = entry.get("command"), entry.get("args"), entry.get("env")
    if entry.get("type") != "stdio" or not isinstance(command, str) or not command:
        return Check(".mcp.json", FAIL, f"the '{MCP_SERVER_NAME}' entry is not a stdio server; {fix}")
    # One look at the command decides: nothing there, a look this computer refused (a folder on its path this account may
    # not search: neither there nor not), or what is there.
    try:
        found = host.stat(command)
    except OSError as exc:
        if exc.errno in (errno.ENOTDIR, errno.ELOOP):
            found = None
        else:
            return Check(".mcp.json", FAIL, f"this computer did not let Bandroom look at {command} ({exc.strerror or exc}); "
                                            f"check that this account may open the folders on its path, or {fix}")
    if found is None:
        return Check(".mcp.json", FAIL, f"{command} does not exist (Node.js moved or reinstalled?); {fix}")
    if found.kind != "file" or not found.mode & 0o111:
        return Check(".mcp.json", FAIL, f"{command} is not a program this computer may run; {fix}")
    expected = mcp_args(ws)
    # Only the project folder differs, and it is a folder's path as connect writes one: a moved or copied folder, which a
    # client started in it still finds (the working directory wins: ``server.resolve_workspace``). Anything else in its
    # place starts something other than this project's server, or nothing a client can start.
    moved = isinstance(args, list) and len(args) == len(expected) and args[:-1] == expected[:-1] and isinstance(args[-1], str) and args[-1].startswith("/")
    if args != expected and not moved:
        return Check(".mcp.json", FAIL, f"it does not start Bandroom's MCP server (its args are not the ones connect writes); {fix}")
    token = env.get(TOKEN_ENV) if isinstance(env, dict) else None
    if agent_for_token(config, token) is None:
        return Check(".mcp.json", FAIL, f"its token does not belong to this project; {fix}")
    if args != expected:
        return Check(".mcp.json", WARN, f"names another project folder (moved or copied?); {fix}")
    return Check(".mcp.json", OK, f"runs {command} with this project's server arguments and token (not started here)")


def _soundfonts(ws: Workspace) -> Check:
    """The default soundfont, which tracks play from unless they name another, must be there and its preset list
    readable. Only that list is read: whether the soundfont plays is not checked here."""
    folder = soundfont_folder(ws)  # one look at Resources/ for the default and the count
    try:
        default, sounds = soundfont_sounds(ws, None, folder)
    except BandroomError as exc:
        return Check("soundfont", WARN, f"{exc.message}; the studio needs one to play the song. {exc.hint}")
    count = len(folder.paths)
    return Check("soundfont", OK, f"default {default}: its preset list reads ({len(sounds)} presets; not played here)"
                 + (f"; {count} in {SHOWN}" if count > 1 else ""))
