"""Rendering a vocal track whole in the studio: what the singing engine is given of it (``core.singing``), a render from
the page's request to the one waveform the track keeps (``/api/sing``, ``studio.rendering``), and an agent's sing request,
asked with the tool sing and claimed by one page (``/api/sing/claim``). The engine itself is not run here: ``Engine``
stands in for its process, telling what the real one tells (``engine/vocal/Program.cs``)."""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path, PurePosixPath
from time import monotonic
from typing import Any
from urllib.parse import urlencode

import pytest

from bandroom import host, works
from bandroom.core import singing
from bandroom.core.events import EventStore, utc_now
from bandroom.core.state import NEW_SONG
from bandroom.core.vocals import CLAIMED, FINISHED, WITHDRAWN, Work, vocals
from bandroom.engine import TIMEOUT_S, ask_sing, keep_render, sing_step, sing_steps, work_read
from bandroom.engine import vocal as vocal_engine
from bandroom.errors import BandroomError
from bandroom.export.smf import sending
from bandroom.studio import rendering
from bandroom.studio.server import Studio

from .conftest import Session, error, finished, post, request, tool
from .test_expression import express
from .test_lyrics import vocal, with_melody, write

# The song read (/api/song) runs the engine for what the synthesizer holds, a wait on the host: not run here, and not what
# these tests check (tests/waiting checks it).
pytestmark = pytest.mark.usefixtures("engine_not_run")

# The melody of test_lyrics (section A: C4 D4 E4 F4 a quarter each, then G4 a half, at 96 BPM), sung as three
# syllables, the last held over E4 and F4; G4 is not sung. The notes follow one another: one phrase.
PIECES = [("la ", [1]), ("li ", [2]), ("lu\n", [3, 4])]
# The same words with a rest between notes 1 and 3: two phrases.
SPLIT = [("la ", [1]), ("li ", [3]), ("lu\n", [4])]
MARKS = [{"from": 0, "to": 2, "hint": "en/aa"}, {"from": 3, "to": 5, "hint": "en/iy"}, {"from": 6, "to": 8, "hint": "en/uw"}]


def write_lead(store: EventStore, pieces: list[tuple[str, list[int]]] = PIECES, **more: Any) -> None:
    """The melody on a new instrument track Vocal, and the new vocal track "lead", sung by a voice and a vocoder, fitted to
    it, with a hint for each sung syllable."""
    with_melody(store)
    rewrite_lead(store, pieces, **{"voice": "singer", "vocoder": "vocoder", **more})


def rewrite_lead(store: EventStore, pieces: list[tuple[str, list[int]]] = PIECES, **more: Any) -> None:
    """The words of the vocal track "lead" written whole on the Vocal track as it is. What sings a track there already is
    changed on the track (``track_updated``): the same words written again change nothing, and are refused."""
    write(store, "lead", pieces, **{"language": "en", "marks": MARKS, **more})


# --- what the engine is given ------------------------------------------------------------------------------------------


def test_the_engine_is_given_the_notes_the_words_and_what_the_track_names(store: EventStore) -> None:
    said = {"en": {"method": "A method", "data": "words/en.zip"}, "ja": {"method": "Another"}}
    write_lead(store, marks=MARKS[:2], voice_color="Soft", pronunciation=said, lexicons={"en": "words/en.dict", "ja": "words/ja.dict"})
    given = singing.job(singing.line(store.state, "lead"))
    assert (given["voice"], given["vocoder"], given["color"], given["tempos"]) == ("singer", "vocoder", "Soft", [[0, 96.0]])
    # of the languages, only those sung
    assert (given["pronunciation"], given["lexicons"]) == ({"en": said["en"]}, {"en": "words/en.dict"})
    [phrase] = given["phrases"]
    assert [(s["syllable"], s["role"], s["notes"]) for s in phrase] == [
        (1, "whole", [[0, 480, 60]]), (2, "whole", [[480, 960, 62]]), (3, "whole", [[960, 1440, 64], [1440, 1920, 65]])]
    assert [s["said"] for s in phrase] == [
        [{"span": 0, "text": "la", "pieces": ["la"], "at": 0, "language": "en", "hint": "en/aa"}],
        [{"span": 1, "text": "li", "pieces": ["li"], "at": 0, "language": "en", "hint": "en/iy"}],
        [{"span": 2, "text": "lu", "pieces": ["lu"], "at": 0, "language": "en", "hint": None}]]
    # a word over two syllables is one span, each syllable its piece; a rest ends a phrase
    rewrite_lead(store, [("la", [1]), ("lu\n", [3])], marks=None)
    first, second = singing.job(singing.line(store.state, "lead"))["phrases"]
    assert [(s["said"][0]["span"], s["said"][0]["text"], s["said"][0]["pieces"], s["said"][0]["at"]) for s in (*first, *second)] == [
        (0, "lalu", ["la", "lu"], 0), (0, "lalu", ["la", "lu"], 1)]


def test_what_sings_the_track_is_part_of_what_it_is_rendered_from(store: EventStore) -> None:
    write_lead(store, marks=None)
    inputs = [singing.line(store.state, "lead").input]
    for setting in ({"voice_color": "Soft"}, {"pronunciation": {"en": {"method": "A method"}}}, {"vocoder": "another"}):
        store.append("ai.main", "track_updated", {"track": "lead", **setting})
        inputs.append(singing.line(store.state, "lead").input)
    assert len(set(inputs)) == 4
    # a language not sung is no part of it, and neither is the mix
    store.append("ai.main", "track_updated", {"track": "lead", "mix": {"volume": 30}, "pronunciation": {"en": {"method": "A method"}, "ko": {"method": "Another"}}})
    assert singing.line(store.state, "lead").input == inputs[-1]


@pytest.mark.parametrize(("pieces", "more", "said"), [
    (PIECES, {"language": None, "marks": MARKS[:2]}, "'lu': no language is written for it, and it has no hint"),
    ([("la", [1]), ("lu\n", [])], {"marks": [{"from": 0, "to": 4, "hint": "en/aa en/uw"}]}, "its hint says all of 'lalu', and only this part of it is sung"),
])  # fmt: skip
def test_a_word_no_way_is_given_to_say_is_refused_before_anything_runs(store: EventStore, pieces, more, said) -> None:
    write_lead(store, pieces, **more)  # written as it is: a hint is not refused when written
    with pytest.raises(BandroomError) as refused:
        singing.line(store.state, "lead")
    assert refused.value.code == "CANNOT_SING" and said in refused.value.message


def test_words_not_sung_are_not_said(store: EventStore) -> None:
    # "xx" has no note, and no language or hint says it: the track is rendered without it
    write_lead(store, [("la ", [1]), ("xx ", []), ("lu\n", [3])], language=None, marks=[MARKS[0], MARKS[2]])
    given = singing.job(singing.line(store.state, "lead"))
    assert [s["said"][0]["text"] for phrase in given["phrases"] for s in phrase] == ["la", "lu"]
    # a hint over the letters sung alone makes them a word of their own, said by it
    rewrite_lead(store, [("la", [1]), ("lu\n", [])], marks=[{"from": 0, "to": 2, "hint": "en/aa"}])
    [[segment]] = singing.job(singing.line(store.state, "lead"))["phrases"]
    assert [(s["text"], s["hint"]) for s in segment["said"]] == [("la", "en/aa")]


def test_lyrics_not_fitted_to_the_melody_as_it_is_are_not_sung(store: EventStore) -> None:
    write_lead(store)
    store.append("ai.main", "clips_written", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "1n"}]}]})
    with pytest.raises(BandroomError) as refused:
        singing.line(store.state, "lead")
    assert refused.value.code == "CANNOT_SING" and refused.value.where == "fit"
    # fitted again with no note sung: the fit is current and gives nothing to render, so the track needs a fit that does
    rewrite_lead(store, [("la ", []), ("li ", []), ("lu\n", [])])
    with pytest.raises(BandroomError) as refused:
        singing.line(store.state, "lead")
    assert (refused.value.code, refused.value.where) == ("CANNOT_SING", "fit.syllables")
    [part] = vocals(store.state, sending(store.state), Work(store.state["revision"], (), {}, {}))
    assert (part.fit, part.needs, part.line) == ("current", ("fit",), "none")


# --- a render ------------------------------------------------------------------------------------------------------------


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Engine:
    """The singing engine's process, as ``studio.rendering`` has one (``engine.vocal.Singer``, and its child): it tells
    the files it would read (``files``, by path, for the voice and the vocoder it is sung with: none for a Classic voice,
    whose files are told as one, its folder; a DiffSinger voice with none named is refused), waits for the word to go,
    then tells how far it is and what it made: ``samples``, or ``refusal``."""

    started: list[Engine] = []
    build = "OpenUtau 0.1.576 build 1"  # which one it is, as it was when it was started
    classic = "recorded"  # the folder of a Classic voice; any other is a DiffSinger one's
    files: dict[str, bytes] = {}
    samples: bytes = b""
    refusal: dict[str, Any] | None = None

    def __init__(self, ws: Any) -> None:
        self.folder, self.child, self.lines, self.closed, self.died = PurePosixPath(f"singing-{len(Engine.started)}"), self, [], False, False
        Engine.started.append(self)

    async def sing(self, job: dict[str, Any]) -> None:
        self.job, self.vocoder = job, None if job["voice"] == Engine.classic else job["vocoder"]
        if job["voice"] == Engine.classic:
            self.lines.append({"files": [{"choice": "voice", "path": Engine.classic, "sha256": sha(Engine.files[Engine.classic])}]})
        elif self.vocoder is None:
            self.lines.append({"refused": {"message": f"{job['voice']} is a DiffSinger voice, which is sung with a vocoder, and the track names none", "syllables": [], "notes": [], "words": []}})
        else:
            self.lines.append({"files": [{"choice": choice, "path": path, "sha256": sha(data)} for choice in ("voice", "vocoder")
                                         for path, data in Engine.files.items() if path.startswith(f"{job[choice]}/")]})

    def expression(self) -> dict[str, Any] | None:
        """What it made of the expression it was given: for each note written with ``dyn``, by its start, a level line."""
        written = [(note[0], one) for phrase in self.job["phrases"] for segment in phrase for note, one in zip(segment["notes"], segment.get("expression", [])) if one]
        return {"switches": {"tenc": "use_tension_embed"}, "lines": [[start, {"dyn": one["dyn"]}] for start, one in written if "dyn" in one]} if written else None

    async def go(self) -> None:
        self.lines.append({"progress": {"stage": "render", "percent": 50.0}})
        self.lines.append({"refused": Engine.refusal} if Engine.refusal else {"result": {
            "rate": 44100, "samples": len(Engine.samples) // 4, "renderer": "DIFFSINGER" if self.vocoder else "WORLDLINE-R", "vocoder": self.vocoder, "methods": {"en": "A method"}, "color": "", "pitch": "notes",
            "remarks": ["The first note starts later"], "phrases": [[["en/aa", 0.0, 0.625, 60.0, 60.0, 0, 0]]], "expression": self.expression()}})

    def take(self) -> dict[str, Any]:
        lines, self.lines = self.lines, []
        return {"lines": [json.dumps(line) for line in lines], "ended": self.died, "failed": None, "status": 1 if self.died else None}

    def waveform(self) -> bytes:
        return Engine.samples

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> type[Engine]:
    monkeypatch.setattr(rendering, "Singer", Engine)
    monkeypatch.setattr(Engine, "started", [])
    monkeypatch.setattr(Engine, "files", {"singer/acoustic.onnx": b"a voice", "tenor/acoustic.onnx": b"another voice", "vocoder/model.onnx": b"a vocoder",
                                            "recorded": b"its recordings"})
    monkeypatch.setattr(Engine, "samples", struct.pack("<4f", 0.25, 0.5, -0.5, 0.0))
    monkeypatch.setattr(Engine, "refusal", None)
    monkeypatch.setattr(Engine, "build", Engine.build)  # put back when a test makes it another
    return Engine


def song_vocal(studio: Studio, name: str = "lead") -> dict[str, Any]:
    song = json.loads(request(studio, "GET", "/api/song")[1])
    return next(v for v in song["vocals"] if v["track"] == name)


def lead_of(studio: Studio) -> int:
    return studio.store.state["tracks"]["lead"]["id"]


def read_as_page(studio: Studio, path: str, **query: str) -> tuple[int, bytes, dict[str, str]]:
    return request(studio, "GET", f"{path}?{urlencode({'project': json.dumps(studio.store.shown), **query})}")


def press(studio: Studio, **more: Any) -> tuple[int, dict[str, Any]]:
    """Sing pressed for the vocal track "lead" as the song read shows it."""
    return post(studio, "/api/sing", {"project": studio.store.shown, "track": lead_of(studio), "input": song_vocal(studio).get("input"), **more})


def ended(studio: Studio) -> dict[str, Any]:
    """How the render going on ends, as the page that asks is told, once the host has told of all the engine wrote."""
    for _ in range(3):
        finished(studio.renderings.advance())
    return json.loads(read_as_page(studio, "/api/sing")[1])["run"]


def sung(studio: Studio, **more: Any) -> dict[str, Any]:
    status, body = press(studio, **more)
    assert status == 200, body
    return ended(studio)


def test_a_track_is_rendered_whole_and_played_until_a_new_render_takes_its_place(studio: Studio, engine: type[Engine]) -> None:
    write_lead(studio.store, SPLIT)
    assert song_vocal(studio)["line"] == "none"
    status, body = press(studio)
    assert status == 200 and (body["run"]["stage"], body["run"]["name"]) == ("files", "lead"), body
    # one render at a time: another is refused, and the one going on goes on
    assert press(studio)[1]["error"]["code"] == "RENDER_RUNNING"
    finished(studio.renderings.advance())  # the files are as good as any the first time: it sings
    assert json.loads(read_as_page(studio, "/api/sing")[1])["run"]["stage"] == "phonemes"
    first = ended(studio)
    assert (first["id"], first["outcome"]) == (body["run"]["id"], "kept") and engine.started[0].closed
    current = song_vocal(studio)["current"]
    assert (current["id"], current["seconds"], current["samples"], current["rate"], current["sha256"]) == (first["render"], 0, 4, 44100, sha(engine.samples))
    status, got, headers = read_as_page(studio, "/api/sing/render", render=str(first["render"]))
    assert (status, got, headers["X-Render-Sha256"]) == (200, engine.samples, sha(engine.samples))
    # what it was sung with, when the person asks on its head: its own voice and vocoder, whatever the track names since
    studio.store.append("ai.main", "track_updated", {"track": "lead", "voice": "tenor"})
    given = json.loads(read_as_page(studio, "/api/sing/given", track=str(lead_of(studio)))[1])["given"]
    assert (given["voice"], given["vocoder"], given["remarks"]) == ("singer", "vocoder", ["The first note starts later"])
    assert (given["methods"], given["pitch"], given["phrases"]) == ({"en": "A method"}, "the notes' own", [[["en/aa", 0.0, 0.625, 60.0, 60.0, 1, 0]]])  # note 1's word, its first sound
    studio.store.append("ai.main", "track_updated", {"track": "lead", "voice": "singer"})

    # asked again as it is, it is rendered again, and the new render takes the place of the one kept, which is kept no more
    again = sung(studio)
    assert again["outcome"] == "kept" and song_vocal(studio)["current"]["id"] == again["render"] != first["render"]
    assert read_as_page(studio, "/api/sing/render", render=str(first["render"]))[0] == 400
    # an edit leaves it; Sing is of the track as the page shows it
    shown = song_vocal(studio)["input"]
    rewrite_lead(studio.store, SPLIT, marks=[*MARKS[:2], {"from": 6, "to": 8, "hint": "en/aa"}])
    assert song_vocal(studio)["current"]["id"] == again["render"]
    assert press(studio, input=shown)[1]["error"]["code"] == "SUNG_LINE_CHANGED"

    # whatever ends a render without one to keep, the render kept plays on: words changed while it was made, a refusal of
    # the engine's, the engine stopped by itself, samples that are not the ones it told of, or the studio stopped
    def changed() -> None:
        rewrite_lead(studio.store, SPLIT)

    def refused() -> None:
        engine.refusal = {"message": "'lu' has no vowel.", "syllables": [3], "notes": [], "words": []}

    def died() -> None:
        engine.started[-1].died, engine.started[-1].lines = True, []

    for spoil, code, said in ((changed, "SUNG_LINE_CHANGED", "changed while it was rendered"), (refused, "CANNOT_SING", "lead: 'lu' has no vowel. Syllable 3 (at 1:4:0)."),
                              (died, "ENGINE_FAILED", "stopped before the track was sung"), (studio.renderings.close, "ENGINE_FAILED", "The studio was stopped")):
        assert press(studio)[0] == 200
        spoil()
        failed = ended(studio)
        assert (failed["outcome"], failed["error"]["code"]) == ("failed", code) and said in failed["message"], failed
        assert engine.started[-1].closed and song_vocal(studio)["current"]["id"] == again["render"]
        engine.refusal = None

    # the track deleted while it is rendered: nothing of the render comes back, and the one it kept is gone with it
    assert press(studio)[0] == 200
    track = lead_of(studio)
    studio.store.append("ai.main", "track_deleted", {"track": "lead"})
    assert ended(studio)["error"]["code"] == "TRACK_MISSING"
    work = work_read(studio.ws, studio.store, monotonic() + TIMEOUT_S)
    assert [r for r in work.renders if r["track"] == track] == [] and track not in work.known


def test_the_expression_written_is_sung_with_at_the_next_render_and_told_as_it_was_sung(studio: Studio, engine: type[Engine]) -> None:
    write_lead(studio.store)

    def shown() -> dict[str, Any]:  # what the page shows on the track's head
        return json.loads(read_as_page(studio, "/api/sing/given", track=str(lead_of(studio)))[1])

    first = sung(studio)
    assert (shown()["render"], shown()["expression"]) == (first["render"], {}) and "expression" not in shown()["given"]
    # written on the third note's word: its second note alone, and the note before it
    express(studio.store, {"notes": 2, "dyn": -60}, {"notes": 4, "bend": [[0, 0], [480, 50]]})
    bent = {"bend": [[0, 0], [480, 50]]}
    assert (song_vocal(studio)["current"]["id"], shown()["expression"]["notes"]) == (first["render"], [[2, "1:2:0", {"dyn": -60}], [4, "1:4:0", bent]])
    # a control the voice does not take is refused with the notes it is written for, each with the note its word begins on
    # where it goes on with one, and the render kept stays
    engine.refusal = {"message": "The voice takes no bend.", "syllables": [], "notes": [1440], "words": [[1440, 960]]}
    failed = sung(studio)
    assert (failed["error"]["code"], failed["error"]["where"]) == ("CANNOT_SING", "expression")
    assert "lead: The voice takes no bend. Note 4 (at 1:4:0). Note 4 goes on with the word note 3 begins." in failed["message"]
    assert shown()["render"] == first["render"] and "expression" not in shown()["given"]
    engine.refusal = None
    second = sung(studio)
    assert [segment.get("expression") for segment in engine.started[-1].job["phrases"][0]] == [None, [{"dyn": -60}], [None, bent]]
    # what it was sung with is the render's own, whatever is written after it
    express(studio.store, replace=True)
    now = shown()
    assert (now["render"], now["expression"]) == (second["render"], {})
    assert (now["given"]["expression"]["switches"], now["given"]["expression"]["notes"]) == ({"tenc": "use_tension_embed"}, [[2, 0.625, {"dyn": -60}, {"dyn": -60}], [4, 1.875, bent, {}]])


def test_a_render_is_told_to_the_work_it_was_asked_for_in_only(studio: Studio, engine: type[Engine]) -> None:
    write_lead(studio.store)
    first = studio.store.shown
    assert press(studio)[0] == 200
    works.new_work(studio.ws, "another.bandroom", {"title": "Another", **NEW_SONG, "main_app": "mcp-client"})
    store = studio.store
    with store.expecting(None, file="another.bandroom"):
        write_lead(store)
        assert store.shown["work"] != first["work"]
        assert json.loads(read_as_page(studio, "/api/sing")[1])["run"] is None
        busy = press(studio)[1]["error"]
        assert (busy["code"], busy["message"].startswith("A track of another song")) == ("RENDER_RUNNING", True)
    for _ in range(3):
        finished(studio.renderings.advance())
    with store.expecting(None, file="another.bandroom"):
        assert song_vocal(studio)["line"] == "none"
        assert json.loads(read_as_page(studio, "/api/sing")[1])["run"] is None
        assert press(studio)[0] == 200
        second = store.shown
    # A's first poll is late. B has already begun rendering the same track number.
    def poll(page):
        status, data, _ = request(studio, "GET", "/api/sing?" + urlencode({"project": json.dumps(page)}))
        assert status == 200
        return json.loads(data)["run"]

    saved = poll(first)
    assert saved["outcome"] == "kept" and saved["id"] != poll(second)["id"]
    for _ in range(3):
        finished(studio.renderings.advance())
    assert poll(second)["outcome"] == "kept" and poll(first) == saved


def test_other_files_than_the_track_was_rendered_with_wait_for_the_person(studio: Studio, engine: type[Engine]) -> None:
    write_lead(studio.store)
    first = sung(studio)
    engine.files["singer/acoustic.onnx"] = b"a voice replaced"
    asked = sung(studio)
    assert (asked["outcome"], asked["changed_from"]) == ("confirmation_needed", ["singer/acoustic.onnx"]) and "singer/acoustic.onnx" in asked["message"]
    assert song_vocal(studio)["current"]["id"] == first["render"]
    # confirmed, those files are sung with, and only those: replaced again meanwhile, they are asked about again
    engine.files["singer/acoustic.onnx"] = b"a voice replaced again"
    other = sung(studio, confirmed=asked["files"])
    assert other["outcome"] == "confirmation_needed" and other["files"] != asked["files"]
    assert sung(studio, confirmed=other["files"])["outcome"] == "kept"
    # another voice, named for the first time, is the track's new choice, not a change of files
    studio.store.append("ai.main", "track_updated", {"track": "lead", "voice": "tenor"})
    assert sung(studio)["outcome"] == "kept"
    # the voice before, named again: compared with what it was rendered with, though the tenor's render took its place
    studio.store.append("ai.main", "track_updated", {"track": "lead", "voice": "singer"})
    engine.files["singer/more.onnx"] = b"a file more"
    assert sung(studio)["changed_from"] == ["singer/more.onnx (not there before)"]
    del engine.files["singer/more.onnx"]
    # a file both were rendered with replaced: told, whatever voice the track names now
    engine.files["vocoder/model.onnx"] = b"another vocoder"
    assert sung(studio)["changed_from"] == ["vocoder/model.onnx"]
    # another build of the engine is told and asked about as files are, and what was confirmed of one is not of the next
    engine.files["vocoder/model.onnx"] = b"a vocoder"
    kept = sung(studio)["render"]
    engine.build = "OpenUtau 0.1.576 build 2"
    asked = sung(studio)
    assert asked["changed_from"] == ["the engine (OpenUtau 0.1.576 build 1 before, OpenUtau 0.1.576 build 2 now)"]
    engine.build = "OpenUtau 0.1.576 build 3"
    assert sung(studio, confirmed=asked["files"])["outcome"] == "confirmation_needed" and song_vocal(studio)["current"]["id"] == kept
    engine.build = "OpenUtau 0.1.576 build 2"
    assert sung(studio, confirmed=asked["files"])["outcome"] == "kept"


def test_an_engine_not_ready_keeps_only_a_new_render_waiting(song: Session, studio: Studio, engine: type[Engine], monkeypatch: pytest.MonkeyPatch) -> None:
    write_lead(studio.store)
    kept = sung(studio)["render"]
    project, lead = studio.store.shown, lead_of(studio)
    here: dict[str, Any] = {"system": "osx-arm64", "folder": None, "program": None, "unready": None, "about": {"build": engine.build}}
    monkeypatch.setattr(host, "vocal_engine", lambda: here)
    monkeypatch.setattr(rendering, "Singer", vocal_engine.Singer)  # the real one: it starts nothing that is not ready

    def read(path: str) -> dict[str, Any]:
        return json.loads(request(studio, "GET", path)[1])

    before = read("/api/song")
    assert read("/api/status")["engine_ready"] is True and lead in before["muted"]
    here["unready"] = "network"
    status = read("/api/status")
    assert (status["engine_ready"], status["engine_unavailable"]["code"]) == (False, "SINGING_ENGINE_NOT_READY")
    # neither the person nor an agent has it rendered: no request is kept, and nothing of the song or its work changes
    refused = error(tool(song, "sing", {"track": "lead"}))
    assert refused["code"] == press(studio)[1]["error"]["code"] == "SINGING_ENGINE_NOT_READY" and refused["hint"].startswith("Nothing was asked. ")
    assert read("/api/song") == before
    # the render kept is given, and a mute stays what the person makes it, whether the engine comes or goes
    assert read_as_page(studio, "/api/sing/render", render=str(kept))[0] == 200
    for on in (True, False):
        assert post(studio, "/api/mute", {"project": project, "tracks": [lead], "muted": not on})[0] == 200
        for unready in (None, "downloading", "inaccessible"):
            here["unready"] = unready
            assert (read("/api/status")["engine_ready"], lead in read("/api/song")["muted"]) == (unready is None, not on)
    # a request a page took while it was ready ends with why it was not rendered
    number = ask_sing(studio.ws, studio.store, monotonic() + TIMEOUT_S, studio.store.state["revision"],
                      {"track": lead, "input": song_vocal(studio)["input"], "agent": "ai.main", "made": utc_now()})
    assert post(studio, "/api/sing/claim", {"project": project, "request": number})[0] == 200
    assert press(studio, request=number)[1]["error"]["code"] == "SINGING_ENGINE_NOT_READY"
    asked = song_vocal(studio)["request"]
    assert (asked["id"], asked["state"], asked["outcome"]["outcome"], asked["outcome"]["error"]["code"]) == (number, "finished", "failed", "SINGING_ENGINE_NOT_READY")
    assert song_vocal(studio)["current"]["id"] == kept


def test_a_track_changes_between_a_classic_and_a_diffsinger_voice(studio: Studio, engine: type[Engine], monkeypatch: pytest.MonkeyPatch) -> None:
    kept: list[dict[str, Any]] = []  # the rows kept

    def keeping(ws, store, deadline, revision, row, *more):
        kept.append(row)
        return keep_render(ws, store, deadline, revision, row, *more)

    monkeypatch.setattr(rendering, "keep_render", keeping)
    # a Classic voice needs no vocoder, and nothing asks for one before it is sung
    write_lead(studio.store, voice="recorded")
    studio.store.append("ai.main", "track_updated", {"track": "lead", "unset": ["vocoder"]})
    assert "needs" not in song_vocal(studio)
    assert sung(studio)["outcome"] == "kept" and engine.started[-1].job["vocoder"] is None
    assert (kept[-1]["provenance"]["renderer"], kept[-1]["provenance"]["vocoder"]) == ("WORLDLINE-R", None)
    first = song_vocal(studio)["current"]["id"]
    # a DiffSinger voice with none named is refused by the engine, which knows its type; the render kept plays on
    studio.store.append("ai.main", "track_updated", {"track": "lead", "voice": "singer"})
    failed = sung(studio)
    assert (failed["outcome"], failed["error"]["code"]) == ("failed", "CANNOT_SING") and "the track names none" in failed["message"]
    assert song_vocal(studio)["current"]["id"] == first
    studio.store.append("ai.main", "track_updated", {"track": "lead", "vocoder": "vocoder"})
    assert sung(studio)["outcome"] == "kept" and kept[-1]["provenance"]["vocoder"] == "vocoder"
    # back to the Classic one, the vocoder still named: not used, not told as what it was made with, and its files are not
    # compared; the voice is, with what the track was rendered with before
    studio.store.append("ai.main", "track_updated", {"track": "lead", "voice": "recorded"})
    engine.files["vocoder/model.onnx"] = b"another vocoder"
    assert sung(studio)["outcome"] == "kept" and kept[-1]["provenance"]["vocoder"] is None
    engine.files["recorded"] = b"other recordings"
    assert sung(studio)["changed_from"] == ["recorded"]


@pytest.mark.parametrize("kept", [True, False])
def test_a_render_whose_keeping_was_not_confirmed_is_told_as_the_work_has_it(studio: Studio, engine: type[Engine], monkeypatch: pytest.MonkeyPatch, kept: bool) -> None:
    write_lead(studio.store)

    def unconfirmed(*args: Any) -> int:
        if kept:
            keep_render(*args)
        raise BandroomError("WORK_UNCONFIRMED", "It is not known whether the vocal render was kept")

    monkeypatch.setattr(rendering, "keep_render", unconfirmed)
    run = sung(studio)
    if kept:
        assert (run["outcome"], run["render"]) == ("kept", song_vocal(studio)["current"]["id"])
    else:
        assert (run["outcome"], run["error"]["code"], song_vocal(studio)["line"]) == ("failed", "ENGINE_FAILED", "none")


def test_mutes_are_kept_for_what_the_song_has_and_read_with_it(studio: Studio) -> None:
    write_lead(studio.store)
    track, lead = studio.store.state["tracks"]["Vocal"]["id"], lead_of(studio)
    project = studio.store.shown
    shown = lambda: json.loads(request(studio, "GET", "/api/song")[1])["muted"]  # noqa: E731
    assert shown() == [lead]  # never switched: a vocal track starts off, an instrument track on
    status, body = post(studio, "/api/mute", {"project": project, "tracks": [track], "muted": True})
    assert status == 200, body
    assert shown() == sorted([track, lead])
    assert post(studio, "/api/mute", {"project": project, "tracks": [lead], "muted": False})[0] == 200 and shown() == [track]  # switched on, it stays on
    # one id the song does not have refuses the whole change; another project's page changes nothing
    assert post(studio, "/api/mute", {"project": project, "tracks": [lead, 999], "muted": True})[1]["error"]["code"] == "TRACK_MISSING"
    assert post(studio, "/api/mute", {"project": [0, 0], "tracks": [track], "muted": False})[1]["error"]["code"] == "PROJECT_REPLACED"
    assert post(studio, "/api/mute", {"project": project, "tracks": [track], "lyrics": [], "muted": False})[1]["error"]["code"] == "UNKNOWN_ARGUMENT"
    assert shown() == [track]
    # mute all names every track the song has now, instrument and vocal (the fixture's own instruments too): a list that
    # leaves one out (one added since the page read the song) refuses it whole
    everything = sorted(t["id"] for t in studio.store.state["tracks"].values())
    every = {"project": project, "tracks": everything, "muted": False, "all": True}
    assert post(studio, "/api/mute", {**every, "tracks": [track]})[1]["error"]["code"] == "SONG_PARTS_CHANGED"
    assert post(studio, "/api/mute", {**every, "tracks": [t for t in everything if t != lead]})[1]["error"]["code"] == "SONG_PARTS_CHANGED"
    assert shown() == [track]
    assert post(studio, "/api/mute", every)[0] == 200 and shown() == []
    assert post(studio, "/api/mute", {**every, "muted": True})[0] == 200 and shown() == everything
    # a mute is not part of the song's history: an edit of the song leaves it
    studio.store.append("ai.main", "track_updated", {"track": "Vocal", "style": "airy"})
    assert shown() == everything
    # a track deleted takes its setting with it; one made again under its name is another track, and starts as its
    # kind does
    assert post(studio, "/api/mute", {"project": project, "tracks": [lead], "muted": False})[0] == 200
    studio.store.append("ai.main", "track_deleted", {"track": "lead"})
    assert lead not in work_read(studio.ws, studio.store, monotonic() + TIMEOUT_S).mutes
    vocal(studio.store, "lead")
    assert lead_of(studio) != lead and lead_of(studio) in shown()


def test_an_agents_sing_request_is_claimed_by_one_page_and_finished_with_how_its_render_ended(studio: Studio, engine: type[Engine]) -> None:
    write_lead(studio.store)
    ws, store, project = studio.ws, studio.store, studio.store.shown
    deadline = monotonic() + TIMEOUT_S

    def ask(made: str | None = None) -> int:  # as the tool sing asks
        return ask_sing(ws, store, deadline, store.state["revision"], {"track": lead_of(studio), "input": song_vocal(studio)["input"], "agent": "ai.main",
                                                                       "made": made or utc_now()})

    def claim(number: int) -> tuple[int, dict[str, Any]]:
        return post(studio, "/api/sing/claim", {"project": project, "request": number})

    number = ask()
    assert song_vocal(studio)["request"]["state"] == "pending"
    assert press(studio, request=number)[1]["error"]["code"] == "SING_REQUEST_TAKEN"  # not claimed yet
    # one page claims it, and has the track rendered as it was asked for; no other page does, and the asking call can no
    # longer withdraw it
    status, body = claim(number)
    assert status == 200 and (body["track"], body["name"], body["input"]) == (lead_of(studio), "lead", song_vocal(studio)["input"]), body
    assert claim(number)[1]["error"]["code"] == "SING_REQUEST_TAKEN"
    with pytest.raises(BandroomError) as taken:
        sing_step(ws, store, deadline, number, WITHDRAWN, {}, utc_now(), unless=(CLAIMED, WITHDRAWN))
    assert taken.value.code == "SING_REQUEST_TAKEN" and song_vocal(studio)["request"]["state"] == "claimed"
    kept = sung(studio, request=number)
    now = song_vocal(studio)["request"]
    assert (now["id"], now["state"], now["outcome"]) == (number, "finished", {"outcome": "kept"})
    assert song_vocal(studio)["current"]["id"] == kept["render"]
    # one the asking call withdrew is never claimed, nor one asked too long ago, nor one not kept
    withdrawn = ask()
    # the finished one is kept past the next request while the call that asked may still read how it ended
    assert sing_steps(ws, store, deadline, number)["steps"][FINISHED]["detail"] == {"outcome": "kept"}
    sing_step(ws, store, deadline, withdrawn, WITHDRAWN, {"outcome": "not_claimed"}, utc_now(), unless=(CLAIMED, WITHDRAWN))
    assert claim(withdrawn)[1]["error"]["code"] == "SING_REQUEST_TAKEN"
    late = ask("2026-01-01T00:00:00.000Z")
    assert claim(late)[1]["error"]["code"] == "SING_REQUEST_LATE"
    assert claim(999)[1]["error"]["code"] == "NO_SUCH_REQUEST"
    # other files than the track was rendered with, or what the engine cannot sing: the request is finished with that, and
    # only the person confirms files
    engine.files["vocoder/model.onnx"] = b"another vocoder"
    refused = {"message": "It has no vowel", "syllables": [], "notes": [], "words": []}  # all the engine says with a refusal (Program.cs)
    for refusal, outcome, code, why in ((None, "confirmation_needed", None, "The files lead is sung with changed since it was rendered: vocoder/model.onnx"),
                                        (refused, "failed", "CANNOT_SING", "lead: It has no vowel.")):
        engine.refusal = refusal
        asked = ask()
        assert claim(asked)[0] == 200 and sung(studio, request=asked)["outcome"] == outcome
        said = song_vocal(studio)["request"]
        assert (said["id"], said["state"], said["outcome"]["outcome"], said["outcome"]["message"]) == (asked, "finished", outcome, why)
        assert said["outcome"].get("error", {}).get("code") == code
        engine.files["vocoder/model.onnx"] = b"a vocoder"
    # claimed for a track changed since it was asked: finished as refused at once, and not sung; asking it let go of the
    # one asked too long ago for any call to wait for it
    changed = ask()
    assert claim(late)[1]["error"]["code"] == "NO_SUCH_REQUEST"
    rewrite_lead(store, marks=[*MARKS[:2], {"from": 6, "to": 8, "hint": "en/aa"}])
    assert claim(changed)[1]["error"]["code"] == "SUNG_LINE_CHANGED"
    assert song_vocal(studio)["request"]["outcome"]["outcome"] == "refused"
    # claimed for a track the person locked since: refused, as only its owner has it rendered; the guide's lock is no
    # matter
    store.append("human", "track_updated", {"track": "Vocal", "owner": "human"})
    guided = ask()
    status, body = claim(guided)
    assert status == 200, body
    store.append("human", "track_updated", {"track": "lead", "owner": "human"})
    assert claim(ask())[1]["error"]["code"] == "NOT_OWNER"
    store.append("human", "track_updated", {"track": "lead", "owner": "ai.main"})
    pending = ask()
    store.append("human", "work_lock_set", {"work_locked": True})
    assert claim(pending)[1]["error"]["code"] == "WORK_LOCKED"
    assert song_vocal(studio)["request"]["outcome"]["outcome"] == "refused"


@pytest.mark.parametrize("after_files", [False, True])
def test_a_work_locked_during_singing_keeps_its_previous_recording(song, studio, engine, after_files):
    write_lead(studio.store)
    old = sung(studio)["render"]
    assert press(studio)[0] == 200
    if after_files:
        finished(studio.renderings.advance())
    assert post(studio, "/api/work_lock", {"work_locked": True})[0] == 200
    assert ended(studio)["error"]["code"] == "WORK_LOCKED"
    assert press(studio)[1]["error"]["code"] == "WORK_LOCKED"
    assert error(tool(song, "sing", {"track": "lead"}))["code"] == "WORK_LOCKED"
    assert len(engine.started) == 2 and song_vocal(studio)["current"]["id"] == old
    assert "request" not in song_vocal(studio)


def test_points_at_the_same_revision_keep_mutes_and_resource_facts_without_recordings(studio, engine):
    ws, store = studio.ws, studio.store
    write_lead(store)
    first = sung(studio)
    lead = lead_of(studio)
    before = store.state
    project = store.shown
    assert post(studio, "/api/mute", {"project": project, "tracks": [lead], "muted": False})[0] == 200
    point = works.save_point(ws, "take", target=store.work)["save_point"]
    engine.files["singer/acoustic.onnx"] = b"changed voice"
    changed = sung(studio)
    next_render = sung(studio, confirmed=changed["files"])
    assert next_render["render"] != first["render"]
    assert post(studio, "/api/mute", {"project": project, "tracks": [lead], "muted": True})[0] == 200
    later = works.save_point(ws, "take", target=store.work)["save_point"]
    assert point["revision"] == later["revision"] == before["revision"]
    assert works.get_save_points(ws, None)["save_points"] == [point, later]
    works.copy_work(ws, "whole.bandroom", None, target=store.work)
    with store.expecting(project["work"], file=project["file"]):
        store.append("ai.main", "track_deleted", {"track": "lead"})
    works.copy_work(ws, "early.bandroom", point["id"], target=store.work)
    works.copy_work(ws, "later.bandroom", later["id"], target=store.work)
    with store.expecting(None, file="whole.bandroom"):
        assert store.state == before and song_vocal(studio)["current"]["id"] == next_render["render"]
        assert works.get_save_points(ws, "whole.bandroom")["save_points"] == [point, later]
    with store.expecting(None, file="early.bandroom"):
        assert store.state == before and song_vocal(studio)["line"] == "none"
        assert work_read(ws, store, monotonic() + TIMEOUT_S).mutes[lead] is False
        assert sung(studio)["changed_from"] == ["singer/acoustic.onnx"]
    with store.expecting(None, file="later.bandroom"):
        assert store.state == before and song_vocal(studio)["line"] == "none"
        assert work_read(ws, store, monotonic() + TIMEOUT_S).mutes[lead] is True
        assert sung(studio)["outcome"] == "kept"
    with store.expecting(None, file=works.FIRST_FILE):
        assert "lead" not in store.state["tracks"] and works.get_save_points(ws, works.FIRST_FILE)["save_points"] == [point, later]


def test_replacing_the_file_does_not_transfer_a_render_or_page_gesture(studio, engine):
    write_lead(studio.store)
    first = studio.store.shown
    lead = lead_of(studio)
    assert press(studio)[0] == 200
    file = Path(str(studio.ws.works_dir / first["file"]))
    held = file.rename(file.with_name("aside"))
    file.write_bytes(held.read_bytes())
    finished(studio.renderings.advance())
    assert studio.renderings.told(first)["error"]["code"] == "WORK_REPLACED"
    assert song_vocal(studio)["line"] == "none"
    assert post(studio, "/api/mute", {"project": first, "tracks": [lead], "muted": False})[1]["error"]["code"] == "WORK_REPLACED"
