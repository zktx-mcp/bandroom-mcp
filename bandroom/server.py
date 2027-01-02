"""The MCP server, spoken over stdio, for the project in the folder it was started in.

The AI app starts it (``bandroom-mcp`` with no command) in the folder the person opened, and stops it when the session
ends. That folder is the only one it acts on (``workspace.project_in``): before it holds a project, every call is
answered with why (NOT_A_PROJECT, with the command that makes one there), and the first call after one is made there
opens it. Several apps may run their own server for the same folder at once; the project's gate and the work's store
serialize their writes.

The Node host speaks the protocol (``src/mcp.mts``): ``start`` sets up the tools and leaves them to it
(``host.serve``); it lists them with ``tools`` and hands each call to ``call`` with its arguments as the client wrote
them.
"""

from __future__ import annotations

import json
import logging

from bandroom import __version__, host
from bandroom.core.events import EventStore
from bandroom.errors import BandroomError
from bandroom.mcp_tools import BandroomServer, register_tools, unexpected_answer
from bandroom.workspace import WORKS_DIR, Workspace, command, project_in, project_made_in, waiting_in

INSTRUCTIONS = (
    "Bandroom lets you write music as MIDI with the person. Call `join` first to learn your agent id and role, "
    "then `get_state` to read the song. Before writing or changing music, read `get_guide`: it explains the tools, "
    "what a song can express, and optional ways to shape a performance. "
    "When the person talks about 'this part' or 'here', call `get_selection` to see what they selected in the studio. "
    "`listen` gives the audio of song bars; say you heard it only if you actually did. "
    "Every song edit is recorded and listed by `get_history`; the song is changed only by new writes. Errors say where the problem is and, when there is a next step, give it as a `hint`."
)

_served: BandroomServer | None = None  # the tools this process serves, once ``start`` set them up


def instructions(ws: Workspace) -> str:
    """What the server tells the AI app as it starts, with a project in its folder or none yet (``INSTRUCTIONS``): the
    folder it acts on and that no other is searched or copied from unasked, how the person's asking to use Bandroom
    there opens the project or makes one (only in the folder the person opened, whatever else is in it), that the song
    is read and changed only with the tools, also when one fails, what to do when an error is not resolved and what a
    check of a problem shows, that the project's instructions and guide overview are read once
    the project is identified, and how to run Bandroom's commands there with this installation
    (``workspace.command``), the studio opened as those instructions say."""
    return (
        f"{INSTRUCTIONS} Bandroom works only in the folder it was started in, {ws.root}, never in another. Do not look in "
        "other folders for a song or a project, or copy or move files into or out of this one, unless the person asks you "
        "to. When the person asks to use Bandroom there, call `join`: in a folder that holds a project it reads this connection’s selected work or the only work. "
        "Use get_works to identify an intended filename and open_work or create_work only as requested. "
        "A Studio tab never selects your target. Use file on reads to inspect another work without redirecting edits. "
        "Only the person may change a work lock. A locked work allows memos and the person’s mutes, but no music edits, save points or new renders. "
        "After a switch wait for join or the default get_state without a filename before editing. If join answers NOT_A_PROJECT, the folder has no project yet. Make one only in the folder the person opened "
        f"in the app, your working folder: if that is not {ws.root}, run nothing and ask the person to open the project "
        f"folder in the app. Otherwise run `{command('init')}` in that folder (with --title, --key, --bpm or --time-sig "
        "only when the person gives them), tell the person what it printed, then call `join` again. Files the person "
        "already has in the folder are no reason to hold back: `init` leaves them as they are, apart from its own section "
        "in an AGENTS.md, and says so when it cannot make the project. Never run `init` where a project is, and tell the "
        "person any error as it is, with its hint. Read and change the song only with Bandroom's tools: when one fails, do not "
        f"read or edit the files in {WORKS_DIR}/ or .bandroom/ in its place. Follow an error's hint within what the person asked "
        "of you; if neither the hint nor `doctor` resolves it, stop that task and tell the person what is needed. When "
        "you check a problem, report only the facts it needs: never show a whole settings file, a token or any other "
        "credential. At the start, once you have identified the project, read its AGENTS.md and call `get_guide()` "
        "for current limits, project manual paths and any update choices, even if AGENTS.md is missing or older. "
        "Use the project copies with the person's chosen methods. Run Bandroom's "
        "other commands in that folder the same way, with `connect`, `doctor`, `studio` or `--version` in place of `init`: "
        "that command line runs the installation this server runs, which a `bandroom-mcp` on PATH may not be. `studio` "
        "keeps running, so start it in the background, then show the matching work tab or open the intended filename in the app’s embedded browser as "
        "AGENTS.md says."
    )


def create_server(store: EventStore, ws: Workspace) -> BandroomServer:
    mcp = BandroomServer("bandroom", version=__version__, instructions=instructions(ws))
    register_tools(mcp, store, ws)
    return mcp


def start() -> None:
    """Set up the tools of the project in the working directory (``workspace.project_in``), or of that folder, kept by
    what it is, when it holds none yet (``workspace.waiting_in``; each call is then answered with why:
    ``Calls.identify``), and leave them to the host to serve on stdin/stdout: nothing else may write to stdout."""
    global _served
    try:
        ws = project_in(host.cwd())
    except BandroomError:
        ws = waiting_in(host.cwd())
    _served = create_server(EventStore.open(ws), ws)
    host.serve("mcp", {"name": _served.name, "version": _served.version, "instructions": _served.instructions})


def _server() -> BandroomServer:
    """The tools this process serves: once a project is made in the folder that held none when they were set up, the
    tools of that project, which keep the pace calls were taken at (``BandroomServer.admission``). A project another
    folder put at that folder's path is never served (``workspace.project_made_in``)."""
    global _served
    if _served is None:
        raise RuntimeError("The MCP server was not started")
    if _served.calls.ws.project is None:
        try:
            ws = project_made_in(_served.calls.ws)
        except BandroomError:
            return _served  # each call is answered with why (``Calls.identify``)
        bound = create_server(EventStore.open(ws), ws)
        bound.admission = _served.admission
        _served = bound
    return _served


def tools() -> str:
    """Every tool (an MCP ListToolsResult, as JSON text)."""
    return json.dumps({"tools": _server().list_tools()}, ensure_ascii=False)


async def call(name: str, arguments: str, decided_from: str | None = None) -> tuple[str, str]:
    """One tools/call request, answered (an MCP CallToolResult, as JSON text): the tool ``name`` with ``arguments``,
    the JSON object of its arguments with each number as the client wrote it, read here so each value keeps that form
    (73.0 is not 73, and no whole number is rounded). A failure that is not the call's own answer is INTERNAL_ERROR,
    as any unexpected failure of a tool is told: what it was goes to the error output only, since an answer reaches
    the AI app and this computer's own report can hold its paths.

    With the answer goes the selection the caller decides from (``Calls.context``, empty for automatic selection). Calls
    wait for one another, so the host gives that selection back as ``decided_from`` with each call it queues from then on: a
    change is made on the work that was its caller's as it was queued, not on one a call before it reads meanwhile
    (``BandroomServer.call_tool``)."""
    try:
        answered = json.dumps(await _server().call_tool(name, json.loads(arguments), decided_from), ensure_ascii=False)
    except Exception as exc:
        logging.getLogger(__name__).error("A tool call could not be answered", exc_info=exc)
        answered = json.dumps(unexpected_answer(f"The call to {name}"), ensure_ascii=False)
    return answered, "" if _served is None else _served.calls.context()


def analysis_finished(reply, stopping) -> None:
    """The child of this connection finished. Never rebind the project to deliver a result."""
    assert _served is not None
    _served.calls.analysis.finish(reply, stopping)
