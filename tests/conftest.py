"""What the tests share: an isolated home and soundfont server, projects, tool calls, the studio, and soundfonts.

The tests run under Pyodide in the Node host (``tests/pyodide.mjs``), so everything Bandroom reads and writes goes
through the host as in the product. They check what Bandroom's Python decides: a tool call is made on the server's
tools (``BandroomServer.call_tool``) and a studio request on the studio (``Studio.handle``), each answered as Python
answers it. The protocol, the web server and every wait on the host (a download, a child process, the clock) are
checked where Node's event loop runs them: the Node tests in ``test/``, which also await the checks of
``tests/waiting``. What needs nothing of pytest is in ``tests/support.py``, shared with those checks."""

from __future__ import annotations

import base64
import itertools
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from bandroom import engine, host, listening, soundfont
from bandroom.core.held import Held
from bandroom.core import exports
from bandroom.core.events import EventStore
from bandroom.core.project import InitResult, create_project
from bandroom.core.tracks import set_track
from bandroom.errors import BandroomError
from bandroom.studio import DEFAULT_PORT
from bandroom.studio import server as studio_server
from bandroom.studio.server import Studio
from bandroom.workspace import Workspace

from .support import (  # noqa: F401  (shared with the tests through here)
    FAKE_SERVER, GESTURES, OFFLINE_DEFAULT, OTHER, PRESETS, REAL_DOWNLOADS, SHOWN_READS, Session, as_the_page, build_song, call, chunk, error,
    fake_download, finished, fresh_log, from_the_page, handled, opened, payload, resources, server_of, shown_project, soundfont_file, tool,
    use_soundfonts,
)

GOLDEN = Path(__file__).parent / "golden"
_SYLLABLES = itertools.count()


def multibyte(template: str) -> str:
    """Text shaped like ``template`` with each '*' a syllable not used before: letters three bytes long in UTF-8
    that decompose under NFD, chosen by number, not by meaning (11172 syllables from U+AC00, stepped by 97 so that
    each is new)."""
    return "".join(chr(0xAC00 + next(_SYLLABLES) * 97 % 11172) if c == "*" else c for c in template)


# --- the machine ---------------------------------------------------------------------------------------------------


@pytest.fixture(autouse=True, scope="session")
def offline_soundfonts() -> Iterator[None]:
    """A small stand-in server for the default soundfont: tests never reach the internet."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(soundfont, "DEFAULT", OFFLINE_DEFAULT)
        patch.setattr(host, "download", fake_download)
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

    async def no_one_to_ask(command: list[str], timeout: float) -> host.Ran:
        shown.append(command)
        raise OSError("no dialog is shown in the tests")

    monkeypatch.setattr(exports, "run_dialog", no_one_to_ask)
    return shown


def person_answers(monkeypatch: pytest.MonkeyPatch, shown: list[list[str]], stdout: bytes = b"Replace\n", returncode: int = 0, stderr: bytes = b"") -> None:
    """Every replace dialog from here on is answered as osascript reports the person's answer: Replace by default."""

    async def answered(command: list[str], timeout: float) -> host.Ran:
        shown.append(command)
        return host.Ran(returncode, None, False, stdout, stderr.decode("utf-8", "replace"))

    monkeypatch.setattr(exports, "run_dialog", answered)


# --- projects and tool calls ---------------------------------------------------------------------------------------


def new_project(folder: Path) -> InitResult:
    """The test project: Test Song in A minor at 96 bpm."""
    return finished(create_project(folder / "song", title="Test Song", key="Am", bpm=96))


@pytest.fixture
def project(tmp_path: Path) -> InitResult:
    return new_project(tmp_path)


@pytest.fixture
def store(project: InitResult) -> Iterator[EventStore]:
    s = EventStore.open(project.workspace)
    yield s
    s.close()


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


def registered_tools(session: Session) -> list[dict[str, Any]]:
    """The tools the MCP server lists, in the order they are listed."""
    return server_of(session).list_tools()


def record(store: EventStore, name: str) -> None:
    """Append the inputs of golden/<name>_input.json through the write rules, with their authors and times."""
    for entry in json.loads((GOLDEN / f"{name}_input.json").read_text(encoding="utf-8")):
        store.append(entry["author"], entry["type"], entry["payload"], ts=entry["ts"])


# --- the studio ----------------------------------------------------------------------------------------------------


@contextmanager
def serving(ws: Workspace, store: EventStore) -> Iterator[Studio]:
    """The studio of the project, served on the default port."""
    yield Studio(ws, store, DEFAULT_PORT)


@pytest.fixture
def studio(song: Session) -> Iterator[Studio]:
    """The studio on the small song."""
    with serving(song["ws"], song["store"]) as server:
        yield server


def nothing_held(revision: int) -> Held:
    """No held state, for a read of what is written alone: the engine is not run."""
    return Held(revision, None, unavailable={"code": "NOT_RUN", "message": "The engine is not run in this test"})


@pytest.fixture
def engine_not_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the synthesizer holds is the engine's run, a wait on the host: the studio and the common audio output make none
    here, for the tests of what they read of what is written. A performance is told as Bandroom tells it when its run is
    not made (``engine._failed``): nothing held, and the sounds that cannot be played. What it holds is checked in
    ``tests/waiting``."""

    async def not_run(ws: Any, state: dict[str, Any], decided: Any = None, *, deadline: float | None = None) -> Any:
        if isinstance(decided, engine.Performance):
            return engine._failed(decided, BandroomError("NOT_RUN", "The engine is not run in this test"))
        return nothing_held(state["revision"])

    monkeypatch.setattr(studio_server, "held", not_run)
    monkeypatch.setattr(listening, "held", not_run)
    monkeypatch.setattr("bandroom.mcp_tools.engine_held", not_run)


def request(server: Studio, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, bytes, dict[str, str]]:
    """A request answered by the studio (``support.handled``)."""
    return finished(handled(server, method, path, body, headers))


def get(server: Studio, path: str, headers: dict[str, str] | None = None, method: str = "GET") -> tuple[int, bytes, dict[str, str]]:
    """A GET as the page sends it (``support.from_the_page``)."""
    return finished(from_the_page(server, method, path, headers=headers))


def post(server: Studio, path: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    """A POST as the studio page sends it (``support.from_the_page``): JSON, or an empty body."""
    status, raw, _ = finished(from_the_page(server, "POST", path, body, headers))
    return status, json.loads(raw)


def studio_song(server: Studio) -> dict[str, Any]:
    return json.loads(get(server, "/api/song")[1])


def studio_midi(server: Studio) -> bytes:
    """The MIDI the studio plays: the one in its performance."""
    return base64.b64decode(json.loads(get(server, "/api/song")[1])["playback"]["midi"])


# The song the size limits are set for, shaped as a real song: 32 bars in 10 sections, 8 tracks with eighth notes in
# every bar, the names, styles, chords and tags a real song has, and two agents, with every track owned by someone other
# than the main agent (so the summary names each track's owner).
REFERENCE_FORM = [
    ("Intro", 2), ("Verse", 4), ("Pre-Chorus", 2), ("Chorus", 4), ("Verse 2", 4),
    ("Pre-Chorus 2", 2), ("Chorus 2", 4), ("Bridge", 4), ("Chorus 3", 4), ("Outro", 2),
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
    "Verse 2": "Am7 | Fmaj7 | C | G",
    "Pre-Chorus 2": "Dm7 | E7",
    "Chorus 2": "F | G | Em7 | Am",
    "Chorus 3": "F | G | Em7 | Am",
    "Bridge": "Dm7 | G | Cmaj7 | E7sus4 E7",
    "Outro": "Am7 | C",
}
SECOND_AGENT = "ai.second"
# Who owns each track once the song is made: the second agent plays most of them; the person has locked the lead.
REFERENCE_OWNERS = {"Lead": "human"}


def reference_clips(drums: bool, in_multibyte: bool = False) -> list[dict]:
    clips = []
    for section, bars in REFERENCE_FORM:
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
        "Verse 2": "** 2", "Pre-Chorus 2": "***** 2", "Chorus 2": "** 2", "Chorus 3": "** 3",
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
    sections = [{"name": name(section), "bars": bars, "chords": REFERENCE_CHORDS[section]} for section, bars in REFERENCE_FORM]
    payload(tool(session, "set_structure", {"sections": sections, "order": [row["name"] for row in sections]}))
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
