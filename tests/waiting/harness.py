"""What the checks that wait on the host share: projects, each in a folder of its own, the tools and the studio as their
callers make them (``support.calling``, ``support.from_the_page``), awaited to their end, and the tests' own Node
scripts (the independent engine ``tests/authority_engine.mjs``, the song processor's host ``tests/song_processor.mjs``),
run through the module the test loader registers (``tests/python.mjs``, ``waiting_host``)."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import tempfile
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from bandroom import host, soundfont
from bandroom.core.events import EventStore
from bandroom.core.project import create_project
from bandroom.studio import DEFAULT_PORT
from bandroom.studio.server import Studio

from ..support import (
    OFFLINE_DEFAULT, Session, build_song, calling, error, fake_download, from_the_page, handled, opened, payload, resources, said_general_midi, server_of,
)

Q = 480
BAR = 4 * Q
DEFAULT = "Main.sf2"  # the default soundfont of these projects: the engine's own sample bank (``install``)
SOUNDS = (("House Piano", 0, 0), ("Solo Bow", 40, 0), ("Air Flute", 73, 0), ("House Kit", 0, 128))


def close(actual: Any, expected: Any, *, rel: float = 1e-6, abs_: float = 1e-12) -> bool:
    """``actual`` is ``expected`` as ``pytest.approx`` takes it, with its default tolerances unless others are given:
    within the larger of ``rel`` of the expected value and ``abs_``; numbers in a list, each in order, all of them."""
    if isinstance(expected, (list, tuple)):
        return isinstance(actual, (list, tuple)) and len(actual) == len(expected) and all(close(a, e, rel=rel, abs_=abs_) for a, e in zip(actual, expected))
    return abs(actual - expected) <= max(rel * abs(expected), abs_)


def skipped(reason: str | None) -> Callable[[Any], Any]:
    """A check skipped for ``reason`` when one is given: ``test/waits.test.mjs`` reports it as skipped, never as
    passed."""

    def mark(check: Any) -> Any:
        check.skipped = reason
        return check

    return mark


def isolated() -> None:
    """What every check runs in, as the pytest tests do (``conftest.offline_soundfonts``, ``isolated_home``): the
    default soundfont from the stand-in server, so nothing reaches the internet, and an empty home folder. Called once,
    before the first check."""
    soundfont.DEFAULT = OFFLINE_DEFAULT
    host.download = fake_download
    os.environ["HOME"] = tempfile.mkdtemp(prefix="bandroom-waiting-home-")


@asynccontextmanager
async def project(*, song: bool = False) -> AsyncIterator[Session]:
    """A new project, Test Song in A minor at 96 bpm, made as ``bandroom-mcp init`` makes it, in a folder of its own
    (``folder``), as the main agent uses it; with the small song of ``support.build_song`` when ``song``. The folder is
    removed after."""
    folder = Path(tempfile.mkdtemp(prefix="bandroom-waiting-"))
    try:
        made = await create_project(folder / "song", title="Test Song", key="Am", bpm=96)
        with opened(made.workspace) as session:
            if song:
                build_song(session["store"])
            yield {**session, "folder": folder}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# --- the tools ------------------------------------------------------------------------------------------------------


async def tool(session: Session, name: str, args: dict | None = None) -> dict[str, Any]:
    """A tool call on the project's MCP server (``support.calling``), as the main agent."""
    return await calling(session.get("server") or server_of(session), name, args)


async def ask(session: Session, name: str, **args: Any) -> dict[str, Any]:
    return payload(await tool(session, name, args))


async def another_work(session: Session, file: str) -> Session:
    """Keep one MCP connection for the new work. Its Studio and replay reads name the file independently."""
    other = {"ws": session["ws"], "store": EventStore.open(session["ws"], file=file), "server": server_of(session)}
    await ask(other, "create_work", file=file)
    chosen = (await ask(other, "open_work", file=file))["work"]
    summary = await ask(other, "get_state")
    assert (summary["file"], summary["work"]) == (file, chosen["id"])
    return other


async def refusal(session: Session, name: str, **args: Any) -> dict[str, Any]:
    return error(await tool(session, name, args))


async def start(session: Session, bars: int = 2, **fields: Any) -> dict[str, Any]:
    """A song of one section, A, of ``bars``."""
    return await ask(session, "set_structure", sections=[{"name": "A", "bars": bars, **fields}], order=["A"])

async def write(session: Session, track: str = "Lead", *, section: str = "A", notes: list | None = None, **fields: Any) -> dict[str, Any]:
    """One notes clip on ``track`` in ``section``: a quarter C4 on its first beat unless ``notes`` are given."""
    if notes is None:
        notes = [{"position": "1:1:0", "pitch": 60, "duration": "4n"}]
    return await ask(session, "write_clips", track=track, clips=[{"section": section, "kind": "notes", "notes": notes, **fields}])


async def performed(session: Session, first: int, last: int | None = None) -> dict[str, Any]:
    """The performed read of bars ``first`` (to ``last``)."""
    return await ask(session, "get_state", detail="performed", bars=str(first) if last is None else f"{first}-{last}")


# --- the studio -----------------------------------------------------------------------------------------------------


def studio_of(session: Session) -> Studio:
    """The studio of the project, one for the session, as ``bandroom-mcp studio`` serves it."""
    if "studio" not in session:
        session["studio"] = Studio(session["ws"], session["store"], DEFAULT_PORT)
    return session["studio"]


async def request(session: Session, path: str, body: Any = None) -> tuple[int, bytes, dict[str, str]]:
    """A request to the studio's API (``/api/<path>``) as the page makes it (``support.from_the_page``): a GET without a
    body, a POST of JSON with one."""
    return await from_the_page(studio_of(session), "GET" if body is None else "POST", f"/api/{path}", body)


async def studio(session: Session, path: str = "song", body: Any = None) -> dict[str, Any]:
    status, data, _ = await request(session, path, body)
    assert status == 200, (path, data[:500])
    return json.loads(data)


async def download(session: Session, path: str) -> bytes:
    status, data, _ = await request(session, path)
    assert status == 200, (path, data[:500])
    return data


async def rmidi_file(session: Session) -> tuple[dict[str, Any], bytes]:
    """The RMIDI download as the page reads it: the line of JSON that says what it is, and the file after it."""
    said, _, file = (await download(session, "rmidi")).partition(b"\n")
    return json.loads(said), file


async def studio_midi(session: Session) -> bytes:
    """The MIDI the studio plays: the one in its performance."""
    return base64.b64decode((await studio(session))["playback"]["midi"])


async def import_map(session: Session) -> str:
    """The import map of the page the studio serves (``/``), as the page's script element holds it: the text engine.js
    reads."""
    status, data, _ = await handled(studio_of(session), "GET", "/")
    assert status == 200, data[:300]
    found = re.findall(r'<script type="importmap">(.*?)</script>', data.decode("utf-8"), re.DOTALL)
    assert len(found) == 1, "the page holds one import map"
    return found[0]


# --- the tests' own Node scripts ------------------------------------------------------------------------------------


async def node(script: str, job: Any) -> str:
    """A Node script of the tests (its path from the repository's root) run to its end with ``job`` as JSON on its
    standard input: what it wrote on its standard output. It must end well."""
    import waiting_host  # registered by the test loader (tests/python.mjs)

    ran = json.loads(await waiting_host.node(script, json.dumps(job)))
    assert ran["status"] == 0, ran["stderr"]
    return ran["stdout"]


async def engine(**job: Any) -> Any:
    """The independent player (``tests/authority_engine.mjs``): the vendored engine handed each message in turn."""
    return json.loads(await node("tests/authority_engine.mjs", job))


_BANKS: dict[Any, bytes] = {}


async def bank(sounds: tuple = SOUNDS, generators: Any = ()) -> bytes:
    """The technical fixture bank: the engine's own sample bank with ``sounds`` as its presets, and ``generators``,
    (SF2 generator number, value) pairs, set on its one instrument's global zone. A tuple of values sets each local zone
    in order instead. None removes the global generators. Made once for each."""
    key = (sounds, generators)
    if key not in _BANKS:
        _BANKS[key] = base64.b64decode(await engine(make=sounds, generators=None if generators is None else dict(generators)))
    return _BANKS[key]


async def install(session: Session, sounds: tuple = SOUNDS, generators: Any = ()) -> Path:
    """The project's default soundfont replaced by the fixture bank (``bank``) as ``DEFAULT``, which the project has as a
    General MIDI one: its ``resources/``."""
    folder = resources(session["ws"])
    data = await bank(sounds, generators)
    (folder / "Default.sf3").rename(folder / DEFAULT)
    (folder / DEFAULT).write_bytes(data)
    said_general_midi(session["ws"], data)
    return folder


async def served(session: Session, playback: dict[str, Any]) -> list[tuple[dict[str, Any], str]]:
    """Each bank of the performance the page is given (``playback``) as the studio serves its file (/api/soundfont),
    checked to be the content the performance names: its row, and the file's bytes in base64."""
    banks = []
    for row in playback["banks"]:
        status, data, headers = await request(session, "soundfont?" + urlencode({"soundfont": row["soundfont"]}))
        assert status == 200 and headers["X-Soundfont-Sha256"] == row["sha256"], (row, data[:300])
        banks.append((row, base64.b64encode(data).decode()))
    return banks


async def play(session: Session, *, channel: int = 0) -> dict[int, dict[str, Any]]:
    """The studio's actual inputs through the independent player: the performance the page is given, its banks as the
    studio serves their files (``served``), and its schedule with each use's binding. What one part (``channel``, from 0
    over all the song's ports, 16 each) holds at each tick."""
    played = (await studio(session))["playback"]
    banks = [{**row, "data": data} for row, data in await served(session, played)]
    result = await engine(schedule=played["schedule"], banks=banks, channel=channel)
    return {int(tick): state for tick, state in result.items()}
