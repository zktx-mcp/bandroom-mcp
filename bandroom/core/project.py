"""Creating a project in a folder (``bandroom init``)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from bandroom import host, works
from bandroom.core.state import NEW_SONG
from bandroom.errors import BandroomError
from bandroom.listening import STARTS_ON, start_allowed
from bandroom.soundfont import Installed, install_default
from bandroom.workspace import (
    BANDROOM_DIR,
    MAIN_AGENT_ID,
    WORK_DIR,
    Workspace,
    atomic_write_text,
    check_ascii_path,
    give_main_agent_token,
    read_mcp_json,
    resolved,
    write_mcp_json,
)

GUIDE_BEGIN = "<!-- bandroom:begin -->"
GUIDE_END = "<!-- bandroom:end -->"
MAIN_APP = "mcp-client"  # the app a new song's main agent is registered with (``works.first_events``)


@dataclass(frozen=True)
class InitResult:
    workspace: Workspace
    main_agent: str
    soundfonts: Installed = Installed()  # what the download of the default soundfont did, once the song was made
    listening: str = STARTS_ON  # what the project's listening permission starts as, for the person

    @property
    def soundfont_error(self) -> BandroomError | None:
        """Why the default soundfont and its license were not all downloaded, when they were not: the song is made."""
        return self.soundfonts.failed


def _exists(ws: Workspace, root: str) -> BandroomError:
    """PROJECT_EXISTS: the folder holds a project already (``Workspace.exists``, as ``find_workspace`` finds one: also
    with no active work in it, which a new draft or a restore puts there), or something of one that is not a project
    Bandroom opens (a ``.bandroom`` folder without ``Work/``, a work file without ``.bandroom``). Either is left as it
    is: no settings, no folder, no work are written over or beside it."""
    if ws.exists() and works.active_path(ws) is None:
        return BandroomError("PROJECT_EXISTS", f"{root} is already a Bandroom project, with no active work in {WORK_DIR}/", where=root,
                             hint="Nothing was written there. Open the project and have the AI start a new draft (new_draft) or restore a "
                                  "backup (restore; get_backups lists them).")
    if ws.exists():
        return BandroomError("PROJECT_EXISTS", f"{root} is already a Bandroom project", where=root,
                             hint="Use this project as it is, or make a new folder for a new song.")
    return BandroomError(
        "PROJECT_EXISTS", f"{root} holds a {BANDROOM_DIR} folder or a work file, but no Bandroom project Bandroom can open", where=root,
        hint=f"Nothing was written there. Make a new folder for a new song; or, once the person moves {BANDROOM_DIR} (and any "
             f"{WORK_DIR}/{works.ACTIVE}) out of this folder, init makes one here.",
    )


async def create_project(
    root: Any,
    *,
    title: str | None = None,
    key: str = NEW_SONG["key"],
    bpm: float = NEW_SONG["bpm"],
    time_sig: str = NEW_SONG["time_sig"],
    main_app: str = MAIN_APP,
) -> InitResult:
    """A new project in the folder ``root`` (made when it is not there): its ``.bandroom`` folder with the main
    agent's settings and the listening permission, on (``listening.start_allowed``), ``Work/``, ``Library/`` (unless
    something is there by that name already), ``exports/``, ``.mcp.json``'s
    bandroom entry, the Bandroom section of ``AGENTS.md``, and, last, the active work with a new song in ``Work/``
    (``works.new_work``); then the default soundfont is downloaded into ``Resources/`` (``InitResult.soundfonts``). A
    folder that holds a ``.bandroom`` folder or a work file already is refused (PROJECT_EXISTS, ``_exists``: saying
    whether it is a project or only holds something of one), and so are an
    ``.mcp.json`` or ``AGENTS.md`` Bandroom cannot write its part into (BAD_MCP_JSON, GUIDE_MARKERS), and a song the
    write rules refuse (``works.check_song``: a key, a tempo, a time signature), all before anything is written. A project
    whose init was cut off after its folders were made is a project: ``bandroom connect`` writes its settings again, and
    with no work there a new draft can be started."""
    text = resolved(root)
    check_ascii_path(text)
    ws = Workspace(PurePosixPath(text))
    if host.lstat(ws.dot) is not None or works.active_path(ws) is not None:
        raise _exists(ws, text)
    song = {"title": title or ws.root.name, "key": key, "bpm": bpm, "time_sig": time_sig, "main_app": main_app}
    works.check_song(song)
    servers = read_mcp_json(ws)
    guide = guide_written(ws)
    host.make_dir(ws.root, parents=True)
    try:
        host.make_dir(ws.dot)
    except FileExistsError as exc:  # made meanwhile
        raise _exists(ws, text) from exc
    host.make_dir(ws.work_dir, parents=True)
    if host.lstat(ws.library_dir) is None:  # the person's reference material: a folder there already is theirs, as it is
        host.make_dir(ws.library_dir)
    ws = ws.found()
    host.make_dir(ws.cache_dir, parents=True)
    token = give_main_agent_token(ws, {"agents": {}})
    start_allowed(ws)
    host.make_dir(ws.exports_dir, parents=True)
    write_mcp_json(ws, token, servers)
    atomic_write_text(ws.agent_guide, guide)
    works.new_work(ws, song)
    return InitResult(ws, MAIN_AGENT_ID, await install_default(ws))


def guide_path(*parts: str) -> PurePosixPath:
    """A file or folder of the guide Bandroom ships (``bandroom/guide``), on this computer's disk."""
    return PurePosixPath(host.root()).joinpath("bandroom", "guide", *parts)


def guide_text() -> str:
    return host.read_text(guide_path("project.md"))


def guide_written(ws: Workspace) -> str:
    """``AGENTS.md`` with the Bandroom section in it, as ``write_guide`` writes it: the section alone when there is no
    file, added at the end of one that has no marker line, or put in place of the section in one that marks it: one
    GUIDE_BEGIN line, then one GUIDE_END line, as the section is written (a line that is the marker alone, white space
    after it aside). A marker mentioned within other text marks nothing and stays as it is. Marker lines otherwise (one
    alone, either twice, the end first) do not show where the section is, so GUIDE_MARKERS refuses them and the file
    stays as it is: what lies between them may be the person's own text, and a section added at the end would be cut
    out with it by the next init."""
    section = f"{GUIDE_BEGIN}\n{guide_text().strip()}\n{GUIDE_END}\n"
    if host.lstat(ws.agent_guide) is None:
        return section
    text = host.read_text(ws.agent_guide)
    lines = text.split("\n")
    begins = [n for n, line in enumerate(lines) if line.rstrip() == GUIDE_BEGIN]
    ends = [n for n, line in enumerate(lines) if line.rstrip() == GUIDE_END]
    if not begins and not ends:
        return text.rstrip("\n") + "\n\n" + section
    if len(begins) == len(ends) == 1 and begins[0] < ends[0]:
        return "\n".join([*lines[:begins[0]], section.rstrip("\n"), *lines[ends[0] + 1:]])
    raise BandroomError(
        "GUIDE_MARKERS", f"{ws.agent_guide.name} does not mark one Bandroom section: {len(begins)} {GUIDE_BEGIN} lines and "
        f"{len(ends)} {GUIDE_END} lines" + (", the end first" if len(begins) == len(ends) == 1 else ""),
        where=str(ws.agent_guide),
        hint=f"Leave one {GUIDE_BEGIN} line before one {GUIDE_END} line around the Bandroom section, or remove both to have the "
             "section added at the end, then run bandroom init again. The file was not changed, and no song was created.",
    )


def write_guide(ws: Workspace) -> None:
    """Write the Bandroom section of ``AGENTS.md`` (``guide_written``)."""
    atomic_write_text(ws.agent_guide, guide_written(ws))
