"""Creating a project in a folder (``bandroom init``)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from bandroom.core.events import EventStore
from bandroom.core.state import LIBRARY_ADDED, NEW_SONG, PROJECT_CREATED
from bandroom.errors import BandroomError
from bandroom.soundfont import Installed, install_default
from bandroom.workspace import (
    MAIN_AGENT_ID,
    Workspace,
    atomic_write_text,
    check_ascii_path,
    give_main_agent_token,
    write_mcp_json,
)

GUIDE_BEGIN = "<!-- bandroom:begin -->"
GUIDE_END = "<!-- bandroom:end -->"


@dataclass(frozen=True)
class InitResult:
    workspace: Workspace
    main_agent: str
    soundfonts: Installed = Installed()  # what the download of the default soundfont did, once the song was made

    @property
    def soundfont_error(self) -> BandroomError | None:
        """Why the default soundfont and its license were not all downloaded, when they were not: the song is made."""
        return self.soundfonts.failed


def create_project(
    root: Path,
    *,
    title: str | None = None,
    key: str = NEW_SONG["key"],
    bpm: float = NEW_SONG["bpm"],
    time_sig: str = NEW_SONG["time_sig"],
    main_app: str = "mcp-client",
) -> InitResult:
    root = root.resolve()
    check_ascii_path(root)
    ws = Workspace(root)
    if ws.exists():
        raise BandroomError(
            "PROJECT_EXISTS",
            f"{root} is already a Bandroom project",
            where=str(root),
            hint="Use this project as it is, or make a new folder for a new song.",
        )
    ws.cache_dir.mkdir(parents=True, exist_ok=True)
    token = give_main_agent_token(ws, {"agents": {}})

    # The event log is written under another name and moved into place after every other file of the project: a
    # refused or broken init leaves no project, and running it again starts over. Only the soundfont download, which
    # `bandroom connect` repeats, comes after.
    draft = ws.db_path.with_name(f".{ws.db_path.name}.new")
    drafts = (draft, draft.with_name(f"{draft.name}-wal"), draft.with_name(f"{draft.name}-shm"))
    _remove(drafts)  # from an init that was cut off
    try:
        _first_events(draft, title=title or root.name, key=key, bpm=bpm, time_sig=time_sig, main_app=main_app)
        ws.exports_dir.mkdir(exist_ok=True)
        write_mcp_json(ws, token)
        write_guide(ws)
        os.rename(draft, ws.db_path)  # closed, so SQLite has folded its write-ahead log into the file
    finally:
        _remove(drafts)
    return InitResult(ws, MAIN_AGENT_ID, install_default(ws))


def _first_events(db_path: Path, *, title: str, key: str, bpm: float, time_sig: str, main_app: str) -> None:
    """Record the song and its main agent, in the new log (``EventStore.create``)."""
    with EventStore.create(db_path) as store:
        store.append(
            "human",
            PROJECT_CREATED,
            {"title": title, "key": key, "bpm": bpm, "time_sig": time_sig, "template": None},
        )
        store.append(
            "system",
            LIBRARY_ADDED,
            {
                "item_id": MAIN_AGENT_ID,
                "kind": "agent",
                "body": {"app": main_app, "invoke": "direct", "role": "main", "aliases": ["main"]},
                "description": "The main agent: the AI app the person talks to.",
            },
        )


def _remove(paths: tuple[Path, ...]) -> None:
    """Remove the files that are there of the event log's draft and SQLite's files beside it."""
    for leftover in paths:
        leftover.unlink(missing_ok=True)


def guide_file(*parts: str) -> Traversable:
    """A file or folder of the guide Bandroom ships (bandroom/guide)."""
    found = resources.files("bandroom") / "guide"
    for part in parts:
        found = found / part
    return found


def guide_text() -> str:
    return guide_file("project.md").read_text(encoding="utf-8")


def write_guide(ws: Workspace) -> None:
    """Create AGENTS.md, add the Bandroom section at the end of one that has no marker line, or replace the section in
    one that marks it: one GUIDE_BEGIN line, then one GUIDE_END line, as the section is written (a line that is the
    marker alone, white space after it aside). A marker mentioned within other text marks nothing and stays as it is.
    Marker lines otherwise (one alone, either twice, the end first) do not show where the section is, so GUIDE_MARKERS
    refuses them and the file stays as it is: what lies between them may be the person's own text, and a section added
    at the end would be cut out with it by the next init."""
    section = f"{GUIDE_BEGIN}\n{guide_text().strip()}\n{GUIDE_END}\n"
    if not ws.agent_guide.exists():
        atomic_write_text(ws.agent_guide, section)
        return
    text = ws.agent_guide.read_text(encoding="utf-8")
    lines = text.split("\n")
    begins = [n for n, line in enumerate(lines) if line.rstrip() == GUIDE_BEGIN]
    ends = [n for n, line in enumerate(lines) if line.rstrip() == GUIDE_END]
    if not begins and not ends:
        text = text.rstrip("\n") + "\n\n" + section
    elif len(begins) == len(ends) == 1 and begins[0] < ends[0]:
        text = "\n".join([*lines[:begins[0]], section.rstrip("\n"), *lines[ends[0] + 1:]])
    else:
        raise BandroomError(
            "GUIDE_MARKERS", f"{ws.agent_guide.name} does not mark one Bandroom section: {len(begins)} {GUIDE_BEGIN} lines and "
            f"{len(ends)} {GUIDE_END} lines" + (", the end first" if len(begins) == len(ends) == 1 else ""),
            where=str(ws.agent_guide),
            hint=f"Leave one {GUIDE_BEGIN} line before one {GUIDE_END} line around the Bandroom section, or remove both to have the "
                 "section added at the end, then run bandroom init again. The file was not changed, and no song was created.",
        )
    atomic_write_text(ws.agent_guide, text)
