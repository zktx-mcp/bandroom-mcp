"""Creating a project in a folder (``bandroom-mcp init``)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from bandroom import host, manuals, works
from bandroom.core.state import NEW_SONG
from bandroom.errors import BandroomError
from bandroom.listening import NOTICE
from bandroom.soundfont import Installed, install_default
from bandroom.workspace import (
    BANDROOM_DIR,
    WORKS_DIR,
    Workspace,
    COMMAND,
    gate,
    resolved,
)

MAIN_APP = "mcp-client"  # the app a new song's main agent is registered with (``works.first_events``)


@dataclass(frozen=True)
class InitResult:
    workspace: Workspace
    soundfonts: Installed = Installed()  # what the download of the default soundfont did, once the song was made
    manual_warnings: tuple[str, ...] = ()
    listening: str = NOTICE  # where the audio an AI asks for goes, for the person


def _exists(ws: Workspace, root: str) -> BandroomError:
    """A complete or partial project already occupies this folder."""
    if ws.exists():
        return BandroomError("PROJECT_EXISTS", f"{root} is already a Bandroom project", where=root,
                             hint="Use get_works to see the works and create_work if the person asks for a new one.")
    return BandroomError(
        "PROJECT_EXISTS", f"{root} holds a {BANDROOM_DIR} folder or a work file, but no Bandroom project Bandroom can open", where=root,
        hint=f"Nothing was written. If copying a project, include the whole folder with {BANDROOM_DIR}/ and {WORKS_DIR}/. "
             "Ask the person to check the folder before continuing.",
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
    """A new project in the folder ``root`` (made when it is not there): its ``.bandroom`` folder, ``works/``,
    ``references/`` (unless something is there by that name already), ``exports/``, the Bandroom section of ``AGENTS.md``,
    the system skills and the active work with a new song in ``works/`` (``works.new_work``); then the default soundfont is
    downloaded into ``resources/`` (``InitResult.soundfonts``). Nothing else in the folder is written: a ``.mcp.json``
    there is the person's, left as it is. A folder that holds a ``.bandroom`` folder or a work file already is refused
    (PROJECT_EXISTS, ``_exists``: saying whether it is a project or only holds something of one), and so are an
    ``AGENTS.md`` Bandroom cannot write its part into (GUIDE_MARKERS, GUIDE_NOT_A_FILE), an ``exports`` that is not a
    folder (EXPORTS_NOT_A_FOLDER) and a song the write rules refuse (``works.check_song``: a key, a tempo, a time
    signature), all before anything is written. A project whose init was cut off after its folders were made is a
    project: with no work there a work can be created."""
    text = resolved(root)
    ws = Workspace(PurePosixPath(text))
    if host.lstat(ws.dot) is not None or works.entries(ws):
        raise _exists(ws, text)
    song = {"title": title or ws.root.name, "key": key, "bpm": bpm, "time_sig": time_sig, "main_app": main_app}
    works.check_song(song)
    guide = manuals.project_guide(ws)
    _check_exports(ws)
    host.make_dir(ws.root, parents=True)
    try:
        host.make_dir(ws.dot)
    except FileExistsError as exc:  # made meanwhile
        raise _exists(ws, text) from exc
    host.make_dir(ws.works_dir, parents=True)
    if host.lstat(ws.references_dir) is None:  # the person's reference material: a folder there already is theirs, as it is
        host.make_dir(ws.references_dir)
    ws = ws.found()
    host.make_dir(ws.cache_dir, parents=True)
    host.make_dir(ws.exports_dir, parents=True)
    with gate(ws):
        guide.install()
        warnings = manuals.supply(ws, guide)
        works.new_work(ws, works.FIRST_FILE, song)
    return InitResult(ws, await install_default(ws), tuple(warnings))


def _check_exports(ws: Workspace) -> None:
    """EXPORTS_NOT_A_FOLDER when something other than a folder is at ``exports/``, where Bandroom puts its exports: a
    file, or a link that leads to no folder. A folder there already is used as it is."""
    found = host.lstat(ws.exports_dir)
    if found is None:
        return
    leads_to = host.stat(ws.exports_dir) if found.kind == "link" else found
    if leads_to is None or leads_to.kind != "dir":
        name = ws.exports_dir.name
        raise BandroomError(
            "EXPORTS_NOT_A_FOLDER", f"{name} here is " + ("a link that leads to no folder" if found.kind == "link" else "not a folder"),
            where=str(ws.exports_dir),
            hint=f"Bandroom needs the name {name} in this folder for the files it exports. Ask the person to move what is there away or to give it "
                 f"another name, then run {COMMAND} init again. Nothing was changed, and no song was created.",
        )
