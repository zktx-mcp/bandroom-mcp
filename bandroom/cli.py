"""Command line: bandroom init | connect | export | doctor | mcp | studio.

The Node host (``src/main.mts``) runs ``main`` with the command's arguments and awaits it; what it prints goes to the
command's own output. ``mcp`` and ``studio`` return once their server is set up (``host.serve``): the host then serves
it, handing each request to Bandroom's Python, until it is stopped.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from bandroom import __version__
from bandroom.core.state import NEW_SONG
from bandroom.errors import BandroomError
from bandroom.jsonutil import json_number
from bandroom.studio import DEFAULT_PORT, HOST

if TYPE_CHECKING:
    from bandroom.soundfont import Installed
    from bandroom.workspace import Workspace


async def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # --help, --version and a command line argparse refused: its status, as a command's
        return exc.code if isinstance(exc.code, int) else 0 if exc.code is None else 2
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    handler: Callable[[argparse.Namespace], Awaitable[int]] = args.handler
    try:
        return await handler(args)
    except BandroomError as exc:
        report(exc)
        return 1


def report(exc: BandroomError) -> None:
    """A command's error, as every command tells it on its error output."""
    print(f"error: {exc.code}: {exc.message}", file=sys.stderr)
    if exc.hint:
        print(f"hint: {exc.hint}", file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bandroom", description="Bandroom: write music as MIDI with an AI assistant, through MCP.")
    parser.add_argument("--version", action="version", version=f"bandroom {__version__}")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("init", help="create a project in a folder")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--title", help="song title (default: folder name)")
    p.add_argument("--key", default=NEW_SONG["key"], help=f"key, e.g. C, Am, F#m, Bb (default: {NEW_SONG['key']})")
    p.add_argument("--bpm", default=NEW_SONG["bpm"], type=float, help=f"tempo (default: {NEW_SONG['bpm']})")
    p.add_argument("--time-sig", default=NEW_SONG["time_sig"], help=f"time signature (default: {NEW_SONG['time_sig']})")
    p.set_defaults(handler=_init)

    p = sub.add_parser(
        "connect",
        help="rewrite the bandroom entry of .mcp.json for this folder and this Node.js; download Bandroom's default soundfont again "
             "if Resources/ has no default, and its license if that soundfont is there without it",
    )
    p.add_argument("path", nargs="?", default=".")
    p.set_defaults(handler=_connect)

    p = sub.add_parser(
        "export",
        help="write MIDI for the latest revision or an earlier one; a file already there is replaced only if you choose Replace in the dialog that asks",
    )
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--at-revision", type=int, help="export the song as it was after this revision")
    p.add_argument("-o", "--output", help="output file inside the project folder (default: common.mid, or exports/at-NNNNNN.mid with --at-revision)")
    p.set_defaults(handler=_export)

    p = sub.add_parser("doctor", help="check the environment and the project")
    p.add_argument("path", nargs="?", default=".")
    p.set_defaults(handler=_doctor)

    p = sub.add_parser("mcp", help="run the MCP server on stdio (see the project entry in .mcp.json)")
    p.add_argument("--project", help="project folder to use when the working directory is not inside one")
    p.set_defaults(handler=_mcp)

    p = sub.add_parser("studio", help=f"open the studio on {HOST}")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--port", type=int, default=None, help=f"port to listen on (default: the first free port from {DEFAULT_PORT})")
    p.set_defaults(handler=_studio)
    return parser


async def _init(args: argparse.Namespace) -> int:
    from bandroom.core.project import create_project

    result = await create_project(args.path, title=args.title, key=args.key, bpm=json_number(args.bpm), time_sig=args.time_sig)
    print(f"Created Bandroom project in {result.workspace.root}")
    _report_soundfonts(result.workspace, result.soundfonts, "warning")
    print(result.listening)
    print("Next: open the project in your AI app, configure 'bandroom' from .mcp.json and ask the assistant to read AGENTS.md and join.")
    return 0


async def _connect(args: argparse.Namespace) -> int:
    from bandroom.soundfont import download_if_missing
    from bandroom.workspace import connect, find_workspace

    ws = find_workspace(args.path)
    entry = connect(ws)
    print(f"Updated {ws.mcp_json}: the MCP client can start Bandroom with {entry['command']}")
    installed = await download_if_missing(ws)
    _report_soundfonts(ws, installed, "error")
    print("Reload the project settings in your MCP client.")
    return 1 if installed.failed else 0


def _report_soundfonts(ws: Workspace, installed: Installed, failure: str) -> None:
    """What a download of the default soundfont did (``soundfont.Installed``), as it happened: each file put in place,
    each name left as it is because a file was put there meanwhile, and why it stopped (as ``failure``)."""
    for path in installed.written:
        print(f"Downloaded {path.relative_to(ws.root)}")
    for path in installed.left:
        print(f"Left {path.relative_to(ws.root)} as it is: a file was put there while it was downloaded, so the download was not kept")
    if installed.failed:
        print(f"{failure}: {installed.failed.code}: {installed.failed.message}", file=sys.stderr)
        if installed.failed.hint:
            print(f"hint: {installed.failed.hint}", file=sys.stderr)


async def _mcp(args: argparse.Namespace) -> int:
    from bandroom.server import start

    start(args.project)
    return 0


async def _studio(args: argparse.Namespace) -> int:
    from bandroom.studio.server import start
    from bandroom.workspace import find_workspace

    start(find_workspace(args.path), args.port)
    return 0


async def _export(args: argparse.Namespace) -> int:
    from bandroom.core.events import EventStore
    from bandroom.core.exports import export_project
    from bandroom.workspace import find_workspace

    ws = find_workspace(args.path)
    with EventStore.open(ws) as store:
        result = await export_project(store, ws, at_revision=args.at_revision, out=args.output)
    print(f"Wrote {result['path']} (revision {result['revision']}, {result['tracks']} tracks, {result['notes']} notes)")
    for warning in result["warnings"]:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


async def _doctor(args: argparse.Namespace) -> int:
    from bandroom.doctor import FAIL, run_checks

    checks = run_checks(args.path)
    width = max(len(c.name) for c in checks)
    for check in checks:
        print(f"[{check.status:>4}] {check.name:<{width}}  {check.detail}")
    return 1 if any(c.status == FAIL for c in checks) else 0
