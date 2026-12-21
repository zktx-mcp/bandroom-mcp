"""What the tests share: an isolated home and soundfont server, projects, tool calls, the studio, and soundfonts."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.client
import io
import itertools
import json
import struct
import subprocess
import threading
import urllib.error
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
from mcp import Client

from bandroom.core.held import Held
from bandroom import soundfont
from bandroom.core import exports
from bandroom.core.events import EventStore
from bandroom.core.project import InitResult, create_project
from bandroom.core.tracks import create_track, set_track
from bandroom.server import create_server
from bandroom.studio.server import StudioServer
from bandroom.workspace import MAIN_AGENT_ID, Workspace, load_config

GOLDEN = Path(__file__).parent / "golden"
REAL_DOWNLOADS = (soundfont.DEFAULT, soundfont.fetch)  # the module's own downloads, before the stand-in below replaces them
_SYLLABLES = itertools.count()


def multibyte(template: str) -> str:
    """Text shaped like ``template`` with each '*' a syllable not used before: letters three bytes long in UTF-8
    that decompose under NFD, chosen by number, not by meaning (11172 syllables from U+AC00, stepped by 97 so that
    each is new)."""
    return "".join(chr(0xAC00 + next(_SYLLABLES) * 97 % 11172) if c == "*" else c for c in template)


# --- the machine ---------------------------------------------------------------------------------------------------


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


def fake_fetch(url: str):
    name = url.rsplit("/", 1)[-1]
    if name not in FAKE_SERVER:
        raise urllib.error.URLError("no route to host")
    return io.BytesIO(FAKE_SERVER[name])


@pytest.fixture(autouse=True, scope="session")
def offline_soundfonts() -> Iterator[None]:
    """A small stand-in server for the default soundfont: tests never reach the internet."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(soundfont, "DEFAULT", tuple(soundfont.Download(name, f"https://example.test/{name}", len(data), hashlib.sha256(data).hexdigest()) for name, data in FAKE_SERVER.items()))
        patch.setattr(soundfont, "fetch", fake_fetch)
        yield


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty home folder for every test."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture(autouse=True)
def dialogs(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """No test shows a dialog: asking the person whether to replace a file fails as it does where no one can be asked,
    unless the test gives their answer (``person_answers``). The commands that would have shown one, in order."""
    shown: list[list[str]] = []

    def no_one_to_ask(command: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
        shown.append(command)
        raise OSError("no dialog is shown in the tests")

    monkeypatch.setattr(exports, "run_dialog", no_one_to_ask)
    return shown


def person_answers(monkeypatch: pytest.MonkeyPatch, shown: list[list[str]], stdout: bytes = b"Replace\n", returncode: int = 0, stderr: bytes = b"") -> None:
    """Every replace dialog from here on is answered as osascript reports the person's answer: Replace by default."""

    def answered(command: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
        shown.append(command)
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    monkeypatch.setattr(exports, "run_dialog", answered)


# --- projects and tool calls ---------------------------------------------------------------------------------------


def new_project(folder: Path) -> InitResult:
    """The test project: Test Song in A minor at 96 bpm."""
    return create_project(folder / "song", title="Test Song", key="Am", bpm=96)


@pytest.fixture
def project(tmp_path: Path) -> InitResult:
    return new_project(tmp_path)


@pytest.fixture
def store(project: InitResult) -> Iterator[EventStore]:
    s = EventStore.open(project.workspace.db_path)
    yield s
    s.close()


Session = dict[str, Any]  # a project as the main agent uses it: {"ws", "store", "token"}
MAIN = object()  # "use the project's main token"


@contextmanager
def opened(ws: Workspace) -> Iterator[Session]:
    store = EventStore.open(ws.db_path)
    try:
        yield {"ws": ws, "store": store, "token": load_config(ws)["agents"][MAIN_AGENT_ID]["token"]}
    finally:
        store.close()


@pytest.fixture
def empty(project: InitResult) -> Iterator[Session]:
    """A fresh project: no structure, no tracks."""
    with opened(project.workspace) as session:
        yield session


@pytest.fixture
def song(empty: Session) -> Session:
    """The small song of `build_song`."""
    build_song(empty["store"])
    return empty


def new_occurrences(*sections: str) -> list[dict]:
    return [{"section": name, "id": None} for name in sections]


def build_song(store: EventStore) -> None:
    """A small song on top of a fresh project, made as the tools make it: A2 B1 A2, a piano and drums, two clips."""
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B", "A")})
    create_track(store, "ai.main", "Piano", "Acoustic Grand Piano", "sparse")
    create_track(store, "ai.main", "Drums", "drums")
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "2n"}]}]})
    store.append("ai.main", "clips_written", {"track": "Drums", "clips": [{"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 36, "duration": "8n"}]}]})


def call(target, name: str, args: dict | None = None):
    """Call a tool on a server, or on a client target such as the stdio parameters."""
    async def run():
        async with Client(target) as client:
            return await client.call_tool(name, args or {})

    return asyncio.run(run())


def tool(session: Session, name: str, args: dict | None = None, *, token=MAIN):
    """Call a tool through the MCP server, as the main agent unless another token is given."""
    return call(create_server(session["store"], session["ws"], session["token"] if token is MAIN else token), name, args)


def payload(result) -> dict[str, Any]:
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def error(result) -> dict[str, Any]:
    assert result.is_error
    return json.loads(result.content[0].text)


def registered_tools(session: Session) -> list:
    """The tools the MCP server lists, with their descriptions and input schemas."""

    async def run():
        async with Client(create_server(session["store"], session["ws"], session["token"])) as client:
            return (await client.list_tools()).tools

    return asyncio.run(run())


def record(store: EventStore, name: str) -> None:
    """Append the inputs of golden/<name>_input.json through the write rules, with their authors and times."""
    for entry in json.loads((GOLDEN / f"{name}_input.json").read_text(encoding="utf-8")):
        store.append(entry["author"], entry["type"], entry["payload"], ts=entry["ts"])


# --- the studio ----------------------------------------------------------------------------------------------------


@contextmanager
def serving(ws: Workspace, store: EventStore) -> Iterator[StudioServer]:
    server = StudioServer(ws, store, port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)  # shutdown waits one poll
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def studio(song: Session) -> Iterator[StudioServer]:
    """The studio on the small song."""
    with serving(song["ws"], song["store"]) as server:
        yield server


def request(server: StudioServer, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, bytes, dict[str, str]]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        res = conn.getresponse()
        return res.status, res.read(), dict(res.getheaders())
    finally:
        conn.close()


# What the page sends for the song it shows: the project that song came with, which the server takes the request for.
# A request naming its own project is sent as it is.
SHOWN_READS = ("/api/song.mid", "/api/rmidi", "/api/selection", "/api/soundfonts", "/api/sounds")
GESTURES = ("/api/selection", "/api/track", "/api/undo", "/api/redo", "/api/tags/", "/api/memos/")


def shown_project(server: StudioServer) -> list[int] | None:
    """The project of the song the page shows, as the server's answers name it."""
    return server.store.project


def as_the_page(project: list[int] | None, method: str, path: str, body: Any = None) -> tuple[str, Any]:
    """A request (path and body) as the page sends it for the song it shows, of ``project``: a read of that song names
    it in the query, a gesture in the body. One naming its own project is sent as it is."""
    if method == "GET" and path.split("?")[0] in SHOWN_READS and "project=" not in path:
        path += ("&" if "?" in path else "?") + urlencode({"project": json.dumps(project)})
    if method == "POST" and path.startswith(GESTURES) and (body is None or (isinstance(body, dict) and "project" not in body)):
        body = {**(body or {}), "project": project}
    return path, body


def get(server: StudioServer, path: str, headers: dict[str, str] | None = None, method: str = "GET") -> tuple[int, bytes, dict[str, str]]:
    """A GET as the page sends it (``as_the_page``)."""
    path, _ = as_the_page(shown_project(server), method, path)
    return request(server, method, path, headers=headers)


def post(server: StudioServer, path: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    """A POST as the studio page sends it (``as_the_page``): JSON, or an empty body."""
    path, body = as_the_page(shown_project(server), "POST", path, body)
    data = b"" if body is None else json.dumps(body).encode()
    status, raw, _ = request(server, "POST", path, data, {"Content-Type": "application/json", "Content-Length": str(len(data)), **(headers or {})})
    return status, json.loads(raw)


def studio_song(server: StudioServer) -> dict[str, Any]:
    return json.loads(get(server, "/api/song")[1])


def nothing_held(revision: int) -> Held:
    """No held state, for a read of what is written alone: the engine is not run."""
    return Held(revision, None, unavailable={"code": "NOT_RUN", "message": "The engine is not run in this test"})


def studio_midi(server: StudioServer) -> bytes:
    """The MIDI the studio plays: the one in its performance."""
    return base64.b64decode(json.loads(get(server, "/api/song")[1])["playback"]["midi"])


# --- soundfonts ----------------------------------------------------------------------------------------------------

PRESETS = [("Grand Piano", 0, 0), ("Mellow Grand Piano", 0, 8), ("Tine Electric Piano", 4, 0), ("Standard", 0, 128), ("Brush", 40, 128)]
OTHER = [("Concert Grand", 0, 0), ("Bright Grand", 0, 1), ("Studio Kit", 0, 128)]


def use_soundfonts(ws: Workspace, fonts: dict[str, list[tuple[str, int, int]]] | None = None) -> None:
    """Replace the project's soundfonts with these (path in soundfonts/ → presets); by default one, Test.sf2."""
    for old in sorted(ws.soundfonts_dir.rglob("*"), reverse=True):
        old.rmdir() if old.is_dir() else old.unlink()
    for name, presets in (fonts or {"Test.sf2": PRESETS}).items():
        (ws.soundfonts_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (ws.soundfonts_dir / name).write_bytes(soundfont_file(presets))


# The song the size limits are set for, shaped as a real song: 32 bars in 10 sections as they play, 8 tracks with
# eighth notes in every bar, the names, styles, chords and tags a real song has, and two agents, with every track
# owned by someone other than the main agent (so the summary names each track's owner).
REFERENCE_FORM = [
    ("Intro", 2), ("Verse", 4), ("Pre-Chorus", 2), ("Chorus", 4), ("Verse", 4),
    ("Pre-Chorus", 2), ("Chorus", 4), ("Bridge", 4), ("Chorus", 4), ("Outro", 2),
]  # fmt: skip
REFERENCE_TRACKS = [
    ("Drums", "drums", "steady backbeat, ghost notes on the snare, open hi-hat into each chorus"),
    ("Bass", "Electric Bass (finger)", "root and fifth, walks into section changes, locks with the kick"),
    ("Piano", "Acoustic Grand Piano", "broken chords in the verse, full block chords in the chorus"),
    ("Guitar", "Electric Guitar (clean)", "muted sixteenths, clean chord stabs on 2 and 4"),
    ("Strings", "String Ensemble 1", "long held pad under the chorus, swells into each section"),
    ("Lead", "Flute", "singing melody, breathy, a little vibrato late in long notes"),
    ("Pad", "Pad 2 (warm)", "warm wash, very quiet, common tones held across chords"),
    ("Organ", "Drawbar Organ", "drawbar organ fills only in the outro"),
]
REFERENCE_CHORDS = {
    "Intro": "Am7 | Fmaj7",
    "Verse": "Am7 | Fmaj7 | C | G",
    "Pre-Chorus": "Dm7 | E7",
    "Chorus": "F | G | Em7 | Am",
    "Bridge": "Dm7 | G | Cmaj7 | E7sus4 E7",
    "Outro": "Am7 | C",
}
SECOND_AGENT = "ai.second"
# Who owns each track once the song is made: the second agent plays most of them; the person has locked the lead.
REFERENCE_OWNERS = {"Lead": "human"}


def reference_clips(drums: bool, in_multibyte: bool = False) -> list[dict]:
    clips = []
    for section, bars in dict(REFERENCE_FORM).items():
        section = reference_name(section, in_multibyte)
        notes = [
            {"position": f"{bar}:{beat}:{half * 240}", "pitch": 36 + beat % 2 * 2 if drums else 48 + (bar * 3 + beat) % 24, "duration": "8n", "velocity": 70 + (beat * 7 + half * 5) % 40}
            for bar in range(1, bars + 1) for beat in range(1, 5) for half in (0, 1)
        ]
        clip = {"section": section, "kind": "notes", "notes": notes}
        if not drums:
            clip["controllers"] = [{"controller": "expression", "points": [[f"{bar}:1:0", 60 + bar * 3] for bar in range(1, bars + 1)]}]
        clips.append(clip)
    return clips


# The reference song's track and section names in multibyte letters, as long as a person would give them.
REFERENCE_NAMES_IN_MULTIBYTE = {
    name: multibyte(shape)
    for name, shape in {
        "Drums": "**", "Bass": "***", "Piano": "***", "Guitar": "**", "Strings": "**", "Lead": "**", "Pad": "**", "Organ": "***",
        "Intro": "**", "Verse": "**", "Pre-Chorus": "*****", "Chorus": "**", "Bridge": "***", "Outro": "**",
    }.items()
}


def reference_name(name: str, in_multibyte: bool = False) -> str:
    """A track or section of the reference song, by its English name: as the song has it, in multibyte letters when asked."""
    return REFERENCE_NAMES_IN_MULTIBYTE[name] if in_multibyte else name


# The reference song's other words in multibyte letters: title, copyright, tag names and memos.
REFERENCE_IN_MULTIBYTE = {
    text: multibyte(shape)
    for text, shape in {
        "Late Train Home": "** ** ** ** *",
        "(c) 2026 The Band": "(c) 2026 ** **",
        "keep the bass simple everywhere": "**** * ** ****",
        "the turn into the chorus: let the strings swell here": "**** **** *: *** *** *** ***",
        "lead too busy here, thin it out": "** *** ** *** ** **",
        "song": "***_***",
        "Strings_Pre-Chorus": "****_**",
        "Lead_Chorus": "**_**",
    }.items()
}


def reference_song(session: Session, in_multibyte: bool = False) -> None:
    """Make the reference song through the tools, as an agent would (its names and words in multibyte letters when asked); then
    the second agent joins, the person hands the tracks over as in the studio, and the main agent reads the song."""
    word = (lambda text: REFERENCE_IN_MULTIBYTE[text]) if in_multibyte else (lambda text: text)
    tag = (lambda name: {"tag": REFERENCE_IN_MULTIBYTE[name]}) if in_multibyte else (lambda name: {})
    name = lambda english: reference_name(english, in_multibyte)  # noqa: E731
    payload(tool(session, "set_song_info", {"title": word("Late Train Home"), "copyright": word("(c) 2026 The Band")}))
    sections = [
        {"name": name(section), "bars": bars, **({"chords": REFERENCE_CHORDS[section]} if section in REFERENCE_CHORDS else {})}
        for section, bars in dict(REFERENCE_FORM).items()
    ]
    payload(tool(session, "set_structure", {"sections": sections, "occurrences": new_occurrences(*(name(section) for section, _ in REFERENCE_FORM))}))
    for track, instrument, style in REFERENCE_TRACKS:
        payload(tool(session, "create_track", {"track": name(track), "instrument": instrument, "style": style}))
        payload(tool(session, "write_clips", {"track": name(track), "clips": reference_clips(instrument == "drums", in_multibyte)}))
    payload(tool(session, "set_track", {"track": name("Lead"), "mix": {"volume": 90, "pan": 20, "reverb": 50}}))
    payload(tool(session, "create_tag", {**tag("song"), "text": word("keep the bass simple everywhere")}))
    payload(tool(session, "create_tag", {**tag("Strings_Pre-Chorus"), "text": word("the turn into the chorus: let the strings swell here"), "tracks": [name("Strings")], "from_bar": 7, "to_bar": 8}))
    payload(tool(session, "create_tag", {**tag("Lead_Chorus"), "text": word("lead too busy here, thin it out"), "tracks": [name("Lead")], "from_bar": 9, "to_bar": 12}))
    store = session["store"]
    store.append("human", "library_added", {"item_id": SECOND_AGENT, "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    for track, _, _ in REFERENCE_TRACKS:
        set_track(store, "human", name(track), owner=REFERENCE_OWNERS.get(track, SECOND_AGENT))
    payload(tool(session, "get_state"))  # the main agent reads the song as it is now

