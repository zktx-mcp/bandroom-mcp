"""`bandroom doctor`: check the environment and the project."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from bandroom.core.events import EventStore
from bandroom.core.state import state_hash
from bandroom.errors import BandroomError
from bandroom.soundfont import soundfont_folder, soundfont_sounds
from bandroom.workspace import (
    MCP_SERVER_NAME,
    TOKEN_ENV,
    Workspace,
    find_workspace,
    load_config,
    read_json,
    agent_for_token,
)

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


def run_checks(path: Path) -> list[Check]:
    checks = [_python()]
    checks.extend(_project(path))
    return checks


def _python() -> Check:
    version = ".".join(str(v) for v in sys.version_info[:3])
    if sys.version_info >= (3, 11):
        return Check("python", OK, version)
    return Check("python", FAIL, f"{version}; Bandroom needs 3.11 or newer")


def _project(path: Path) -> list[Check]:
    try:
        ws = find_workspace(path)
    except BandroomError as exc:
        status = FAIL if exc.code == "NON_ASCII_PATH" else WARN
        return [Check("project", status, f"{exc.message}. {exc.hint or ''}".strip())]

    checks = [Check("project", OK, str(ws.root))]
    try:
        with EventStore.open(ws.db_path) as store:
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
    """Check this project's local MCP server entry."""
    fix = "run `bandroom connect` in the project folder"
    try:
        entry = read_json(ws.mcp_json).get("mcpServers", {}).get(MCP_SERVER_NAME)
    except (FileNotFoundError, ValueError, AttributeError):
        entry = None
    if not isinstance(entry, dict):
        return Check(".mcp.json", FAIL, f"no '{MCP_SERVER_NAME}' server entry; {fix}")
    if entry.get("type") != "stdio" or not entry.get("command"):
        return Check(".mcp.json", FAIL, f"the '{MCP_SERVER_NAME}' entry is not a stdio server; {fix}")
    command = Path(entry["command"])
    if not command.is_file():
        return Check(".mcp.json", FAIL, f"{command} does not exist (Python moved or reinstalled?); {fix}")
    token = (entry.get("env") or {}).get(TOKEN_ENV)
    if not token or agent_for_token(config, token) is None:
        return Check(".mcp.json", FAIL, f"its token does not belong to this project; {fix}")
    if str(ws.root) not in (entry.get("args") or []):
        return Check(".mcp.json", WARN, f"names another project folder (moved or copied?); {fix}")
    return Check(".mcp.json", OK, f"starts {command}")


def _soundfonts(ws: Workspace) -> Check:
    """The default soundfont, which tracks play from unless they name another, must be there and readable."""
    folder = soundfont_folder(ws)  # one look at soundfonts/ for the default and the count
    try:
        default, _ = soundfont_sounds(ws, None, folder)
    except BandroomError as exc:
        return Check("soundfont", WARN, f"{exc.message}; the studio needs one to play the song. {exc.hint}")
    count = len(folder.paths)
    return Check("soundfont", OK, f"plays with {default}" + (f" ({count} in soundfonts/)" if count > 1 else ""))
