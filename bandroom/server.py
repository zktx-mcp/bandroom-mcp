"""The MCP server for one project, spoken over stdio.

The AI client starts it from the project's `.mcp.json` and stops it when the
session ends. Several clients may run their own server for the same folder at
once; the event log serializes their writes.
"""

from __future__ import annotations

import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from bandroom import __version__
from bandroom.core.events import EventStore
from bandroom.errors import BandroomError
from bandroom.mcp_tools import BandroomServer, register_tools
from bandroom.workspace import TOKEN_ENV, Workspace, find_workspace

INSTRUCTIONS = (
    "Bandroom lets you write music as MIDI with the person. Call `join` first to learn your agent id and role, "
    "then `get_state` to read the song. Before writing or changing music, read `get_guide`: it explains the tools, "
    "what a song can express, and how to make notes sound played rather than mechanical. "
    "When the person talks about 'this part' or 'here', call `get_selection` to see what they selected in the studio. "
    "If the person lets you listen in this project, `listen` gives the audio of song bars; say you heard it only if you actually did. "
    "Every change is recorded. The main agent can undo changes to the song with `revert`; tags and memos stay as they are. Errors say where the problem is and, when there is a next step, give it as a `hint`."
)


def create_server(store: EventStore, ws: Workspace, token: str | None) -> MCPServer:
    mcp = BandroomServer("bandroom", version=__version__, instructions=INSTRUCTIONS)
    register_tools(mcp, store, ws, token)
    return mcp


def resolve_workspace(project: Path | None) -> Workspace:
    """The project around the working directory, or ``project`` when the client starts us elsewhere.

    The working directory wins so that a copied folder never writes to the original.
    """
    try:
        return find_workspace(Path.cwd())
    except BandroomError as exc:
        if project is None or exc.code != "NOT_A_PROJECT":
            raise
    return find_workspace(project)


def run_stdio(project: Path | None = None) -> None:
    """Serve one client on stdin/stdout. Nothing else may write to stdout."""
    ws = resolve_workspace(project)
    with EventStore.open(ws.db_path) as store:
        create_server(store, ws, os.environ.get(TOKEN_ENV)).run("stdio")
