"""The MCP server for one project, spoken over stdio.

The AI client starts it from the project's `.mcp.json` and stops it when the session ends. Several clients may run
their own server for the same folder at once; the project's gate and the work's store serialize their writes.

The Node host speaks the protocol (``src/mcp.mts``): ``start`` sets up this project's tools and leaves them to it
(``host.serve``); it lists them with ``tools`` and hands each call to ``call`` with its arguments as the client wrote
them.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from bandroom import __version__, host
from bandroom.core.events import EventStore
from bandroom.errors import BandroomError
from bandroom.mcp_tools import BandroomServer, register_tools, unexpected_answer
from bandroom.workspace import TOKEN_ENV, Workspace, find_workspace

INSTRUCTIONS = (
    "Bandroom lets you write music as MIDI with the person. Call `join` first to learn your agent id and role, "
    "then `get_state` to read the song. Before writing or changing music, read `get_guide`: it explains the tools, "
    "what a song can express, and how to make notes sound played rather than mechanical. "
    "When the person talks about 'this part' or 'here', call `get_selection` to see what they selected in the studio. "
    "If the person lets you listen in this project, `listen` gives the audio of song bars; say you heard it only if you actually did. "
    "Every change is recorded. The main agent can undo changes to the song with `revert`; tags and memos stay as they are. Errors say where the problem is and, when there is a next step, give it as a `hint`."
)

_served: BandroomServer | None = None  # the tools this process serves, once ``start`` set them up


def create_server(store: EventStore, ws: Workspace, token: str | None) -> BandroomServer:
    mcp = BandroomServer("bandroom", version=__version__, instructions=INSTRUCTIONS)
    register_tools(mcp, store, ws, token)
    return mcp


def resolve_workspace(project: Any = None) -> Workspace:
    """The project around the working directory, or ``project`` when the client starts us elsewhere.

    The working directory wins so that a copied folder never writes to the original.
    """
    try:
        return find_workspace(host.cwd())
    except BandroomError as exc:
        if project is None or exc.code != "NOT_A_PROJECT":
            raise
    return find_workspace(project)


def start(project: Any = None) -> None:
    """Set up the tools of the project (``resolve_workspace``), with the token the client started this server with,
    and leave them to the host to serve on stdin/stdout: nothing else may write to stdout."""
    global _served
    ws = resolve_workspace(project)
    _served = create_server(EventStore.open(ws), ws, host.env(TOKEN_ENV))
    host.serve("mcp", {"name": _served.name, "version": _served.version, "instructions": _served.instructions})


def _server() -> BandroomServer:
    if _served is None:
        raise RuntimeError("The MCP server was not started")
    return _served


def tools() -> str:
    """Every tool (an MCP ListToolsResult, as JSON text)."""
    return json.dumps({"tools": _server().list_tools()}, ensure_ascii=False)


async def call(name: str, arguments: str) -> str:
    """One tools/call request, answered (an MCP CallToolResult, as JSON text): the tool ``name`` with ``arguments``,
    the JSON object of its arguments with each number as the client wrote it, read here so each value keeps that form
    (73.0 is not 73, and no whole number is rounded). A failure that is not the call's own answer is INTERNAL_ERROR,
    as any unexpected failure of a tool is told: what it was goes to the error output only, since an answer reaches
    the AI app and this computer's own report can hold its paths."""
    try:
        return json.dumps(await _server().call_tool(name, json.loads(arguments)), ensure_ascii=False)
    except Exception as exc:
        logging.getLogger(__name__).error("A tool call could not be answered", exc_info=exc)
        return json.dumps(unexpected_answer(f"The call to {name}"), ensure_ascii=False)
