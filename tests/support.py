"""What every test shares that needs nothing of pytest: projects and tool calls, the page's requests, and soundfonts and
the stand-in soundfont server. The pytest tests take them through ``conftest``; the checks that wait on the host
(``tests/waiting``, run by ``test/waits.test.mjs``) take them from here."""

from __future__ import annotations

import hashlib
import inspect
import json
import struct
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from bandroom import db, host, soundfont, works
from bandroom.core.events import EventStore
from bandroom.core.tracks import create_track
from bandroom.mcp_tools import BandroomServer
from bandroom.server import create_server
from bandroom.studio.server import Studio
from bandroom.workspace import Workspace, write_json


def finished(made: Any) -> Any:
    """What one of Bandroom's coroutines gives, run here to its end: one that awaits nothing of the host completes at
    once. One that waits on the host (a download, a child process, the clock) can only be awaited where Node's event
    loop runs, so it is checked in ``tests/waiting`` (run by the Node tests in ``test/``): here it fails, saying so."""
    if not inspect.iscoroutine(made):
        return made
    try:
        made.send(None)
    except StopIteration as done:
        return done.value
    made.close()
    raise AssertionError("this waits on the host (a download, a child process or the clock): it is checked in tests/waiting, run by the Node tests in test/")


# --- soundfonts ----------------------------------------------------------------------------------------------------


END = bytes.fromhex("00FF2F00")


def smf(*tracks: str, fmt: int = 1, ppq: int = 480) -> bytes:
    """A Standard MIDI File from tracks written as hex, each without its end-of-track event."""
    out = b"MThd" + (6).to_bytes(4, "big") + fmt.to_bytes(2, "big") + len(tracks).to_bytes(2, "big") + ppq.to_bytes(2, "big")
    for text in tracks:
        data = bytes.fromhex(text.replace(" ", "")) + END
        out += b"MTrk" + len(data).to_bytes(4, "big") + data
    return out


def chunk(kind: bytes, data: bytes) -> bytes:
    return kind + struct.pack("<I", len(data)) + data + b"\0" * (len(data) & 1)


def soundfont_file(presets: list[tuple[str, int, int]], *, name: str = "", copyright: str = "") -> bytes:
    """A soundfont laid out as real ones are (an INFO list, the samples, the preset data) with a preset list of
    (name, program, bank) and no sounds in it, enough for Bandroom and the synthesizer engine to read: the preset data
    has every chunk the format requires, each with only its closing record. Text chunks end in a zero and pad to even
    sizes."""

    texts = [(b"INAM", name), (b"ICOP", copyright)]
    info = b"INFO" + chunk(b"ifil", struct.pack("<HH", 2, 1)) + b"".join(chunk(kind, text.encode("latin-1") + b"\0") for kind, text in texts if text)
    records = b"".join(struct.pack("<20sHHHIII", preset.encode(), program, bank, 0, 0, 0, 0) for preset, program, bank in presets)
    closing = [  # after the preset headers, the zones and instruments: none, each chunk its closing record only
        (b"pbag", struct.pack("<HH", 0, 0)), (b"pmod", bytes(10)), (b"pgen", bytes(4)),
        (b"inst", struct.pack("<20sH", b"EOI", 0)), (b"ibag", struct.pack("<HH", 0, 0)), (b"imod", bytes(10)), (b"igen", bytes(4)),
        (b"shdr", struct.pack("<20sIIIIIBbHH", b"EOS", 0, 0, 0, 0, 0, 0, 0, 0, 0)),
    ]  # fmt: skip
    pdta = b"pdta" + chunk(b"phdr", records + struct.pack("<20sHHHIII", b"EOP", 0, 0, 0, 0, 0, 0)) + b"".join(chunk(kind, data) for kind, data in closing)
    sdta = b"sdta" + chunk(b"smpl", b"\0\0\0\0")
    return chunk(b"RIFF", b"sfbk" + chunk(b"LIST", info) + chunk(b"LIST", sdta) + chunk(b"LIST", pdta))


FAKE_SERVER = {"Default.sf3": soundfont_file([("Grand Piano", 0, 0), ("Standard", 0, 128)]), "Default_License.md": b"license text"}
# The default soundfont Bandroom downloads, as the stand-in server offers it (``offline``).
OFFLINE_DEFAULT = tuple(soundfont.Download(name, f"https://example.test/{name}", len(data), hashlib.sha256(data).hexdigest()) for name, data in FAKE_SERVER.items())
# Bandroom's own default soundfont and download, as this module finds them when first imported: before the stand-in
# (``OFFLINE_DEFAULT``, ``fake_download``) replaces them for the pytest tests and for the checks of ``tests/waiting``.
REAL_DOWNLOADS = (soundfont.DEFAULT, host.download)


async def fake_download(url: str, folder: Any, name: str, limit: int) -> dict[str, Any]:
    """What the host's download (``host.download``) gives for the stand-in server's files: each staged beside where it
    goes, as the host stages one; any other address is not reached (NetworkError)."""
    file = url.rsplit("/", 1)[-1]
    if file not in FAKE_SERVER:
        raise host.NetworkError("no route to host")
    data = FAKE_SERVER[file]
    sent = data[:limit + 1]
    staged = host.stage(folder, name, sent)
    if len(sent) > limit:
        return {"staged": staged, "size": len(sent), "over": True}
    return {"staged": staged, "size": len(sent), "sha256": hashlib.sha256(sent).hexdigest()}


PRESETS = [("Grand Piano", 0, 0), ("Mellow Grand Piano", 0, 8), ("Tine Electric Piano", 4, 0), ("Standard", 0, 128), ("Brush", 40, 128)]
OTHER = [("Concert Grand", 0, 0), ("Bright Grand", 0, 1), ("Studio Kit", 0, 128)]


def said_general_midi(ws: Workspace, *files: bytes) -> None:
    """The project has soundfonts of these contents, and no other, as General MIDI ones: as after the person said so
    (``soundfont.set_general_midi``). With none, nobody said anything of any."""
    write_json(ws.soundfonts_path, {"general_midi": {hashlib.sha256(data).hexdigest(): True for data in files}})


def use_soundfonts(ws: Workspace, fonts: dict[str, list[tuple[str, int, int]]] | None = None, *, general_midi: bool = True) -> None:
    """Replace what the project's resources/ holds with these soundfonts (path in resources/ → presets); by default one,
    Test.sf2. The project has them as General MIDI ones (``said_general_midi``), or, with ``general_midi`` false, as files
    nobody said anything of."""
    folder = resources(ws)
    said_general_midi(ws, *(soundfont_file(presets) for presets in (fonts or {"Test.sf2": PRESETS}).values() if general_midi))
    for old in sorted(folder.rglob("*"), reverse=True):
        old.rmdir() if old.is_dir() and not old.is_symlink() else old.unlink()
    for name, presets in (fonts or {"Test.sf2": PRESETS}).items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(soundfont_file(presets))


# --- projects and tool calls ---------------------------------------------------------------------------------------


Session = dict[str, Any]  # a project as the main agent uses it: {"ws", "store"}


@contextmanager
def work_file(ws: Workspace) -> Iterator[host.Db]:
    """The project's sole work file, opened as Bandroom opens it (``works.opened``: inside the project's gate), for a
    test to read what it holds as it is."""
    with works.opened(ws) as (conn, _):
        yield conn


def fresh_log(path: Any) -> EventStore:
    """A new work file at ``path`` with no song in it yet, made as a new work is (``works._fresh``): its log, private to
    the test, for the events the test records itself."""
    db.create(path).close()
    return EventStore.private(path, song=False)


@contextmanager
def opened(ws: Workspace) -> Iterator[Session]:
    store = EventStore.open(ws)
    try:
        yield {"ws": ws, "store": store}
    finally:
        store.close()


def build_song(store: EventStore) -> None:
    """A small song on top of a fresh project, made as the tools make it: sections A (2 bars), B (1) and A2 (2), a piano
    that plays the same note in A and A2, and drums in B; each sound taken from the project's default soundfont as the
    tools take it, which the track keeps."""
    sections = [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A2", "bars": 2}]
    store.append("ai.main", "structure_set", {"sections": sections, "order": ["A", "B", "A2"]})
    sounds = soundfont.request_sounds(store.ws)
    create_track(store, "ai.main", "Piano", "Acoustic Grand Piano", "sparse", sounds=sounds)
    create_track(store, "ai.main", "Drums", "drums", sounds=sounds)
    notes = [{"position": "1:1:0", "pitch": "C4", "duration": "2n"}]
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": name, "kind": "notes", "notes": notes} for name in ("A", "A2")]})
    store.append("ai.main", "clips_written", {"track": "Drums", "clips": [{"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 36, "duration": "8n"}]}]})


def server_of(session: Session) -> BandroomServer:
    """The project's MCP server: every call to it is the main agent's."""
    return create_server(session["store"], session["ws"])


async def calling(server: BandroomServer, name: str, args: dict | None = None) -> dict[str, Any]:
    """A tool call on ``server`` with ``args`` as JSON values, as a client sends them: its answer, an MCP
    CallToolResult as Python makes it ({content, isError})."""
    return await server.call_tool(name, json.loads(json.dumps(args or {})))


def call(server: BandroomServer, name: str, args: dict | None = None) -> dict[str, Any]:
    """``calling``, for a call that waits on nothing of the host."""
    return finished(calling(server, name, args))


def tool(session: Session, name: str, args: dict | None = None) -> dict[str, Any]:
    """Call a tool on the project's MCP server, as the main agent (``call``)."""
    return call(server_of(session), name, args)


def payload(result: dict[str, Any]) -> dict[str, Any]:
    assert not result["isError"], result["content"][0]["text"]
    return json.loads(result["content"][0]["text"])


def error(result: dict[str, Any]) -> dict[str, Any]:
    assert result["isError"]
    return json.loads(result["content"][0]["text"])


# --- the page's requests -------------------------------------------------------------------------------------------

# What the page sends for the song it shows: the project that song came with, which the server takes the request for.
# A request naming its own project is sent as it is.
SHOWN_READS = ("/api/song.mid", "/api/song.wav", "/api/rmidi", "/api/selection", "/api/soundfonts", "/api/sounds")
GESTURES = ("/api/work_lock", "/api/track_locks", "/api/selection", "/api/track", "/api/mix", "/api/tags/", "/api/memos/")


def as_the_page(project: Any, method: str, path: str, body: Any = None) -> tuple[str, Any]:
    """A request (path and body) as the page sends it for the song it shows, of ``project``: a read of that song names
    it in the query, a gesture in the body. One naming its own project is sent as it is."""
    if method == "GET" and path.split("?")[0] in SHOWN_READS and "project=" not in path:
        path += ("&" if "?" in path else "?") + urlencode({"project": json.dumps(project)})
    if method == "POST" and path.startswith(GESTURES) and (body is None or (isinstance(body, dict) and "project" not in body)):
        body = {**(body or {}), "project": project}
    return path, body


async def handled(server: Studio, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, bytes, dict[str, str]]:
    """A request answered by the studio (``Studio.handle``): the Host a browser on this computer sends unless another
    is given, the headers by lowercase name, and the body's length. Its status, body and headers."""
    sent = {"host": f"127.0.0.1:{server.port}", **({"content-length": str(len(body))} if body is not None else {})}
    sent.update({name.lower(): value for name, value in (headers or {}).items()})
    answer = await server.handle(method, path, sent, body or b"")
    return answer.status, answer.body, dict(answer.headers)


def shown_project(server: Studio) -> dict[str, Any]:
    """What a page names the song it shows by: the project and work the studio's answers named (``Handling._project``),
    as they name them once the song was read. A page has its first answer before it acts, and that answer's read is the
    one made here when the studio's store has read nothing yet."""
    if server.store.work is None:
        server.store.latest_revision()
    return server.store.shown


async def from_the_page(server: Studio, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, bytes, dict[str, str]]:
    """A request as the page sends it for the song it shows (``as_the_page``, ``shown_project``): a GET as it is, a POST
    of JSON (an empty body when there is nothing to send)."""
    path, body = as_the_page(shown_project(server), method, path, body)
    if method != "POST":
        return await handled(server, method, path, headers=headers)
    data = b"" if body is None else json.dumps(body).encode()
    return await handled(server, method, path, data, {"Content-Type": "application/json", **(headers or {})})


def resources(ws: Workspace) -> Path:
    """The project's ``resources/``, as this computer's folder."""
    return Path(str(ws.resources_dir))
