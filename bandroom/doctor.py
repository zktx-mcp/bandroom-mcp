"""`bandroom-mcp doctor`: check the environment and the project in the folder it is run in."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.state import state_hash
from bandroom.errors import BandroomError
from bandroom.soundfont import SHOWN, soundfont_folder, soundfont_sounds
from bandroom.workspace import WORKS_DIR, Workspace, project_in

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


def run_checks(folder: Any, *, file: str | None = None) -> list[Check]:
    """The checks of the environment and of the project in ``folder`` itself (``workspace.project_in``)."""
    checks = [_python()]
    checks.extend(_project(folder, file))
    return checks


def _python() -> Check:
    version = ".".join(str(v) for v in sys.version_info[:3])
    if sys.version_info >= (3, 11):
        return Check("python", OK, version)
    return Check("python", FAIL, f"{version}; Bandroom needs 3.11 or newer")


def _project(folder: Any, file: str | None) -> list[Check]:
    try:
        ws = project_in(folder)
    except BandroomError as exc:
        return [Check("project", WARN, f"{exc.message}. {exc.hint or ''}".strip())]

    checks = [Check("project", OK, str(ws.root))]
    try:
        with EventStore.open(ws, file=file) as store:
            state = store.state  # one read: the revision and the hash are of the same state
        checks.append(Check("event log", OK, f"{store.work.file}, {state['revision']} events, state {state_hash(state)[:12]}"))
    except BandroomError as exc:
        if exc.code == "WORK_AMBIGUOUS":
            checks.append(Check("event log", WARN, "Several works are present. No log checked. Run doctor --file with the intended filename."))
        else:
            checks.append(Check("event log", FAIL, f"{exc.message}. {exc.hint or ''}".strip()))
    except Exception:  # report, don't crash the doctor
        # a failure Bandroom does not recognize: its text is no diagnosis, so the check neither shows it nor guesses a
        # cause, and says what is known and what to do
        checks.append(Check(
            "event log", FAIL,
            "Bandroom could not read the song of the requested work, for a reason it does not recognize. Stop the work that "
            f"needs the song and tell the person what this check says; leave the files in {WORKS_DIR}/ as they are.",
        ))
    checks.append(_soundfonts(ws))
    return checks


def _soundfonts(ws: Workspace) -> Check:
    """Whether the default soundfont, which a new sound is taken from when no soundfont is named, is there and its
    preset list readable. Only that list is read: neither whether the soundfont plays nor whether the song does, which
    is each track's own soundfont's and mute's to decide (``engine.performance``), is checked here."""
    folder = soundfont_folder(ws)  # one look at resources/ for the default and the count
    try:
        default, sounds = soundfont_sounds(ws, None, folder)
    except BandroomError as exc:
        return Check("soundfont", WARN, f"{exc.message}. A new sound is taken from the default soundfont when none is named; whether the song "
                     f"plays is not checked here. {exc.hint}")
    count = len(folder.paths)
    return Check("soundfont", OK, f"default {default}: its preset list reads ({len(sounds)} presets; not played here)"
                 + (f"; {count} in {SHOWN}" if count > 1 else ""))
