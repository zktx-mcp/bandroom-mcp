"""`bandroom-mcp doctor`: check the environment and the project in the folder it is run in."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.state import state_hash
from bandroom.errors import BandroomError
from bandroom.soundfont import SHOWN, soundfont_folder, soundfont_sounds
from bandroom.workspace import Workspace, project_in

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


def run_checks(folder: Any) -> list[Check]:
    """The checks of the environment and of the project in ``folder`` itself (``workspace.project_in``)."""
    checks = [_python()]
    checks.extend(_project(folder))
    return checks


def _python() -> Check:
    version = ".".join(str(v) for v in sys.version_info[:3])
    if sys.version_info >= (3, 11):
        return Check("python", OK, version)
    return Check("python", FAIL, f"{version}; Bandroom needs 3.11 or newer")


def _project(folder: Any) -> list[Check]:
    try:
        ws = project_in(folder)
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
    except Exception:  # report, don't crash the doctor
        # a failure Bandroom does not recognize: its text is no diagnosis, so the check neither shows it nor guesses a
        # cause, and says what is known and what to do
        checks.append(Check(
            "event log", FAIL,
            "Bandroom could not read the song of the active work, for a reason it does not recognize. Stop the work that "
            "needs the song and tell the person what this check says; leave the files in Work/ as they are.",
        ))
    checks.append(_soundfonts(ws))
    return checks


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
