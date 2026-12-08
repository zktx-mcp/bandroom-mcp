"""Creating a project in a folder (``bandroom init``)."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from bandroom.core.events import EventStore
from bandroom.errors import BandroomError
from bandroom.core.exports import write_midi
from bandroom.soundfont import install_default
from bandroom.workspace import (
    MAIN_AGENT_ID,
    Workspace,
    atomic_write_text,
    check_ascii_path,
    new_token,
    save_config,
    write_mcp_json,
)

GUIDE_BEGIN = "<!-- bandroom:begin -->"
GUIDE_END = "<!-- bandroom:end -->"


@dataclass(frozen=True)
class InitResult:
    workspace: Workspace
    main_agent: str
    soundfont_error: BandroomError | None = None  # the song was made, but the default soundfont could not be downloaded


def create_project(
    root: Path,
    *,
    title: str | None = None,
    key: str = "C",
    bpm: float = 120,
    time_sig: str = "4/4",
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
    if not root.exists():
        root.mkdir(parents=True)

    ws.dot.mkdir(exist_ok=True)
    ws.cache_dir.mkdir(exist_ok=True)
    ws.exports_dir.mkdir(exist_ok=True)

    store = EventStore.open(ws.db_path)
    try:
        store.append(
            "human",
            "project_created",
            {"title": title or root.name, "key": key, "bpm": bpm, "time_sig": time_sig, "template": None},
        )
        store.append(
            "system",
            "library_added",
            {
                "item_id": MAIN_AGENT_ID,
                "kind": "agent",
                "body": {"app": main_app, "invoke": "direct", "role": "main", "aliases": ["main"]},
                "description": "The main agent: the AI app the person talks to.",
            },
        )
        write_midi(store.state, ws.common_mid)
    finally:
        store.close()

    token = new_token()
    save_config(ws, {"agents": {MAIN_AGENT_ID: {"token": token}}})
    write_mcp_json(ws, token)
    write_guide(ws)
    try:
        install_default(ws)
    except BandroomError as exc:
        return InitResult(ws, MAIN_AGENT_ID, soundfont_error=exc)
    return InitResult(ws, MAIN_AGENT_ID)


def guide_text() -> str:
    return (resources.files("bandroom") / "guide" / "project.md").read_text(encoding="utf-8")


def write_guide(ws: Workspace) -> None:
    """Create AGENTS.md, or replace the Bandroom section in an existing one."""
    section = f"{GUIDE_BEGIN}\n{guide_text().strip()}\n{GUIDE_END}\n"
    if not ws.agent_guide.exists():
        atomic_write_text(ws.agent_guide, section)
        return
    text = ws.agent_guide.read_text(encoding="utf-8")
    if GUIDE_BEGIN in text and GUIDE_END in text:
        before, _, rest = text.partition(GUIDE_BEGIN)
        _, _, after = rest.partition(GUIDE_END)
        text = before + section.rstrip("\n") + after
    else:
        text = text.rstrip("\n") + "\n\n" + section
    atomic_write_text(ws.agent_guide, text)
