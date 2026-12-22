"""Singing one fitted line in the studio: what the page is given to sing it with (``/api/sing``, decided in
``core.singing``) from the files the Node reader reads for the lyrics' voice and vocoder, and each model's bytes as
that answer named them (``/api/sing/model``). The page's own run of the models (ONNX Runtime Web) is not run here."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import struct
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from bandroom.core import history, singing
from bandroom.core.events import EventStore
from bandroom.errors import BandroomError
from bandroom.studio.server import StudioServer

from .conftest import request
from .test_lyrics import with_melody, write
from .test_resources import ALIKE

# The melody of test_lyrics (section A: C4 D4 E4 F4 a quarter each, then G4 a half, at 96 BPM), sung as three
# syllables, the last held over E4 and F4; G4 is not sung.
PIECES = [("la ", [1]), ("li ", [2]), ("lu\n", [3, 4])]
MARKS = [{"from": 0, "to": 2, "hint": "en/aa"}, {"from": 3, "to": 5, "hint": "en/iy"}, {"from": 6, "to": 8, "hint": "en/uw"}]

# A voicebank as an OpenUtau DiffSinger singer keeps one, each config with tables and a speaker of its own; its
# variance models and their tables in a folder beside its variance config.
VARIANCE_PHONEMES = {"SP": 0, "AP": 1, "en/aa": 2, "en/iy": 3, "en/uw": 4}
ACOUSTIC_PHONEMES = {"SP": 0, "en/aa": 10, "en/iy": 11, "en/uw": 12}
SPEAKERS = {"singer/lead.emb": [0.5, -1.0, 0.25, 2.0], "singer/dsvariance/lead.emb": [1.0, 2.0, 3.0, 4.0]}
CONFIGS = {
    "singer/dsconfig.yaml": {"acoustic": "acoustic.onnx", "phonemes": "phonemes.json", "languages": "languages.json", "speakers": ["lead"],
                             "hidden_size": 4, "max_depth": 0.3, "use_lang_id": True, **ALIKE},
    "singer/dsvariance/dsconfig.yaml": {"linguistic": "../files/linguistic.onnx", "variance": "../files/variance.onnx", "phonemes": "../files/phonemes.json",
                                        "languages": "../files/languages.json", "speakers": ["lead"], "hidden_size": 4, "sample_rate": 44100, "hop_size": 512,
                                        "predict_dur": False, "predict_breathiness": True, "predict_tension": True},
    "vocoder/vocoder.yaml": {"model": "model.onnx", **ALIKE},
}  # fmt: skip
TABLES = {"singer/phonemes.json": ACOUSTIC_PHONEMES, "singer/languages.json": {"en": 3}, "singer/files/phonemes.json": VARIANCE_PHONEMES,
          "singer/files/languages.json": {"en": 1, "ja": 2}}
MODELS = {"singer/files/linguistic.onnx": b"linguistic model", "singer/files/variance.onnx": b"variance model", "singer/acoustic.onnx": b"acoustic model",
          "vocoder/model.onnx": b"vocoder model"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def put_bank(root: Path) -> None:
    """The voicebank and vocoder in Resources/, as files (a config's YAML written as JSON, which YAML reads)."""
    files: dict[str, bytes] = {path: "".join(f"{key}: {json.dumps(value)}\n" for key, value in content.items()).encode() for path, content in CONFIGS.items()}
    files |= {path: json.dumps(table).encode() for path, table in TABLES.items()} | MODELS
    files |= {path: struct.pack(f"<{len(vector)}f", *vector) for path, vector in SPEAKERS.items()}
    for path, data in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)


def observed() -> dict[str, Any]:
    """The same files as the Node reader tells them (``engine.singing_inputs``)."""

    def read(path: str, folder: str) -> dict[str, Any]:
        content = CONFIGS[path]
        files: dict[str, Any] = {}
        def at(name: str) -> str:  # where a name the config gives leads, as the reader tells it
            return str(Path(folder, name)).replace("singer/dsvariance/../", "singer/")

        for key in ("acoustic", "linguistic", "variance", "model"):
            if key in content:
                files[key] = {"path": at(content[key]), "sha256": sha(MODELS[at(content[key])]), "size": len(MODELS[at(content[key])])}
        for key in ("phonemes", "languages"):
            if key in content:
                files[key] = {"path": at(content[key]), "sha256": sha(json.dumps(TABLES[at(content[key])]).encode()), "table": TABLES[at(content[key])]}
        if "speakers" in content:
            files["speakers"] = [{"path": f"{folder}/lead.emb", "sha256": "0" * 64, "vector": SPEAKERS[f"{folder}/lead.emb"]}]
        return {"path": folder, "file": path.rsplit("/", 1)[1], "sha256": "1" * 64, "content": copy.deepcopy(content), "files": files}

    return {"configs": {"acoustic": read("singer/dsconfig.yaml", "singer"), "variance": read("singer/dsvariance/dsconfig.yaml", "singer/dsvariance"),
                        "vocoder": read("vocoder/vocoder.yaml", "vocoder")}}


def write_lead(store: EventStore, pieces: list[tuple[str, list[int]]] = PIECES, **more: Any) -> None:
    """The melody on a new Vocal track, and the lyrics "lead" fitted to it, with a hint for each sung syllable."""
    with_melody(store)
    rewrite_lead(store, pieces, **more)


def rewrite_lead(store: EventStore, pieces: list[tuple[str, list[int]]] = PIECES, **more: Any) -> None:
    """The lyrics "lead" written whole again on the Vocal track as it is (``write_lead``)."""
    write(store, "lead", pieces, **{"language": "en", "marks": MARKS, "voice": "singer", "vocoder": "vocoder", **more})


def test_a_line_is_given_in_frames_of_its_notes_with_its_phonemes_in_each_models_tables(store: EventStore) -> None:
    write_lead(store)
    asked = singing.request(singing.line(store.state, "lead"), observed())
    # one grid of 512-sample frames at 44100 Hz from the song's start: a quarter at 96 BPM is 0.625 s, and each time is on
    # its nearest frame (0, 54, 108, 161, 215), so the held syllable's two notes add up to its frames
    assert (asked["start"], asked["seconds"], asked["frames"], asked["durations"]) == (0, 0.0, 215, [54, 54, 107])
    assert asked["pitch"] == [60] * 54 + [62] * 54 + [64] * 53 + [65] * 54
    assert asked["f0"][0] == pytest.approx(261.6256, abs=1e-4) and asked["f0"][-1] == pytest.approx(349.2282, abs=1e-4)
    assert [(p["syllable"], p["text"], p["phoneme"], p["frames"]) for p in asked["phonemes"]] == [(1, "la ", "en/aa", 54), (2, "li ", "en/iy", 54), (3, "lu\n", "en/uw", 107)]
    assert asked["variance"] == {"tokens": [2, 3, 4], "languages": [1, 1, 1], "speaker": [1.0, 2.0, 3.0, 4.0], "steps": 40, "retake": 2}
    assert asked["acoustic"] == {"tokens": [10, 11, 12], "languages": [3, 3, 3], "speaker": [0.5, -1.0, 0.25, 2.0], "steps": 20, "gender": 0, "velocity": 1, "depth": 0.3}
    assert list(asked["models"]) == ["linguistic", "variance", "acoustic", "vocoder"]
    # the same line read from the same files is the same; another file read is another
    assert singing.request(singing.line(store.state, "lead"), observed())["identity"] == asked["identity"]
    other = observed()
    other["configs"]["acoustic"]["files"]["speakers"][0]["sha256"] = "2" * 64
    assert singing.request(singing.line(store.state, "lead"), other)["identity"] != asked["identity"]


def test_a_line_that_starts_later_is_placed_once_at_its_first_frame(store: EventStore) -> None:
    write_lead(store, [("la ", []), ("li ", [2]), ("lu\n", [3])])
    asked = singing.request(singing.line(store.state, "lead"), observed())
    assert (asked["start"], asked["frames"], asked["durations"]) == (54, 107, [54, 53])  # 108 - 54 and 161 - 108
    assert asked["seconds"] == 54 * 512 / 44100


def change(path: list[Any], value: Any):
    def changed(found: dict[str, Any]) -> None:
        *way, last = path
        for step in way:
            found = found[step]
        found[last] = value
    return changed


@pytest.mark.parametrize(("pieces", "more", "changed", "said"), [
    ([("la ", [1]), ("li ", [3])], {"marks": MARKS[:2]}, None, "A rest comes between syllable 1 and syllable 2"),
    (PIECES, {"marks": MARKS[:2]}, None, "Syllable 3 ('lu\\n', text 6-9) has no hint"),
    (PIECES, {"marks": [{"from": 0, "to": 5, "hint": "en/aa"}, MARKS[2]]}, None, "reaches outside syllable 1"),
    (PIECES, {"marks": [{"from": 0, "to": 1, "hint": "en/aa"}, *MARKS[1:]]}, None, "'a ' is outside its hint"),
    (PIECES, {"marks": [{"from": 0, "to": 2, "hint": "too"}, *MARKS[1:]]}, None, "The hint 'too' of syllable 1 is not one phoneme key"),
    (PIECES, {"language": "ja"}, None, "is a phoneme of en, and the syllable is written in ja"),
    (PIECES, {}, change(["configs", "acoustic", "files", "phonemes", "table"], {"en/aa": 10}), "en/iy (syllable 2) is not a phoneme of singer/phonemes.json"),
    (PIECES, {}, change(["configs", "acoustic", "files", "speakers"], [{"path": "a.emb", "sha256": "0" * 64, "vector": [0.0] * 4}] * 2), "names 2 speakers"),
    (PIECES, {}, change(["configs", "variance", "content", "predict_energy"], True), "predicts energy, breathiness, tension"),
    (PIECES, {}, change(["configs", "vocoder", "content", "hop_size"], 256), "do not write their settings alike"),
])  # fmt: skip
def test_what_this_line_cannot_sing_yet_is_said_before_anything_runs(store: EventStore, pieces, more, changed, said) -> None:
    write_lead(store, pieces, **more)  # written as it is: a hint is not refused when written
    read = observed()
    if changed:
        changed(read)
    with pytest.raises(BandroomError) as refused:
        singing.request(singing.line(store.state, "lead"), read)
    assert refused.value.code == "CANNOT_SING" and said in refused.value.message


def test_lyrics_not_fitted_to_the_melody_as_it_is_are_not_sung(store: EventStore) -> None:
    write_lead(store)
    store.append("ai.main", "clips_written", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "1n"}]}]})
    with pytest.raises(BandroomError) as refused:
        singing.line(store.state, "lead")
    assert refused.value.code == "CANNOT_SING" and refused.value.where == "lyrics"


def sing_path(server: StudioServer, path: str, **query: str) -> str:
    """A studio address for the lyrics "lead" of the song the page shows; Sing (/api/sing) asks for the sung input the
    song read shows for them, as singing.js does."""
    if path == "/api/sing":
        query = {"input": song_vocal(server).get("input", ""), **query}
    return f"{path}?{urlencode({'project': json.dumps(server.store.project), 'lyrics': 'lead', **query})}"


def test_the_studio_gives_a_line_and_its_models_as_they_were_read(studio: StudioServer) -> None:
    root = studio.ws.root / "Resources"
    put_bank(root)
    write_lead(studio.store)
    status, body, _ = request(studio, "GET", sing_path(studio, "/api/sing"))
    assert status == 200, body
    asked = json.loads(body)
    assert asked["project"] == studio.store.project and asked["durations"] == [54, 54, 107]
    assert asked["models"] == {name: {"path": path, "sha256": sha(MODELS[path]), "size": len(MODELS[path])} for name, path in
                               zip(["linguistic", "variance", "acoustic", "vocoder"], MODELS)}
    assert (asked["acoustic"]["speaker"], asked["variance"]["speaker"]) == (SPEAKERS["singer/lead.emb"], SPEAKERS["singer/dsvariance/lead.emb"])
    for name, path in zip(["linguistic", "variance", "acoustic", "vocoder"], MODELS):
        status, body, headers = request(studio, "GET", sing_path(studio, "/api/sing/model", model=name, sha256=asked["models"][name]["sha256"]))
        assert (status, body, headers["X-Model-Sha256"]) == (200, MODELS[path], sha(MODELS[path]))
    # a model replaced since the line was read is not given for it, and the line read again is another
    (root / "singer/acoustic.onnx").write_bytes(b"another acoustic model")
    status, body, _ = request(studio, "GET", sing_path(studio, "/api/sing/model", model="acoustic", sha256=asked["models"]["acoustic"]["sha256"]))
    assert status == 400 and json.loads(body)["error"]["code"] == "VOICE_CHANGED"
    again = json.loads(request(studio, "GET", sing_path(studio, "/api/sing"))[1])
    assert again["identity"] != asked["identity"] and again["durations"] == asked["durations"]
    # only the models a line is sung with, by name; nothing for another project's page
    assert json.loads(request(studio, "GET", sing_path(studio, "/api/sing/model", model="../acoustic", sha256="0" * 64))[1])["error"]["code"] == "BAD_ARGUMENT"
    assert request(studio, "GET", f"/api/sing?{urlencode({'project': json.dumps([0, 0]), 'lyrics': 'lead'})}")[0] == 400


def keep(studio: StudioServer, identity: str, samples: bytes) -> tuple[int, dict[str, Any]]:
    """The page sending back the line it sang."""
    status, body, _ = request(studio, "POST", sing_path(studio, "/api/sing/render", identity=identity), samples,
                              {"Content-Type": "application/octet-stream", "Content-Length": str(len(samples))})
    return status, json.loads(body)


def song_vocal(studio: StudioServer, name: str = "lead") -> dict[str, Any]:
    song = json.loads(request(studio, "GET", "/api/song")[1])
    return next(v for v in song["vocals"] if v["lyrics"] == name)


def test_a_line_sung_is_kept_only_as_the_line_it_was_asked_for_and_the_song_plays_it(studio: StudioServer) -> None:
    put_bank(studio.ws.root / "Resources")
    write_lead(studio.store)
    asked = json.loads(request(studio, "GET", sing_path(studio, "/api/sing"))[1])
    assert asked["engine"] == singing.ENGINE and (asked["voice"], asked["vocoder"]) == ("singer", "vocoder")
    samples = struct.pack(f"<{asked['frames'] * asked['hop']}f", *([0.25] * (asked["frames"] * asked["hop"])))
    assert song_vocal(studio)["line"] == "none"

    # not what the request gives: refused, nothing kept
    status, body = keep(studio, asked["identity"], samples[:-4])
    assert (status, body["error"]["code"]) == (400, "BAD_SAMPLES")
    status, body = keep(studio, asked["identity"], samples[:-4] + struct.pack("<f", float("nan")))
    assert (status, body["error"]["code"]) == (400, "BAD_SAMPLES")
    status, body = keep(studio, "0" * 64, samples)
    assert (status, body["error"]["code"]) == (400, "SUNG_LINE_CHANGED")
    assert song_vocal(studio)["line"] == "none"

    status, body = keep(studio, asked["identity"], samples)
    assert status == 200, body
    vocal = song_vocal(studio)
    assert (vocal["line"], vocal["current"]["id"], vocal["current"]["sha256"]) == ("current", body["render"], sha(samples))
    assert vocal["current"]["seconds"] == asked["seconds"] and vocal["current"]["samples"] == asked["frames"] * asked["hop"]
    status, data, headers = request(studio, "GET", sing_path(studio, "/api/sing/render", render=str(body["render"])))
    assert (status, data, headers["X-Render-Sha256"]) == (200, samples, sha(samples))
    # Sing is of the input the page shows; one it no longer is gives nothing
    assert json.loads(request(studio, "GET", sing_path(studio, "/api/sing", input="0" * 64))[1])["error"]["code"] == "SUNG_LINE_CHANGED"
    # a file the kept line was not made with: said, and the kept line still plays
    (studio.ws.root / "Resources/singer/acoustic.onnx").write_bytes(b"another acoustic model")
    again = json.loads(request(studio, "GET", sing_path(studio, "/api/sing"))[1])
    assert again["changed_from"] == [{"render": body["render"], "files": ["acoustic"]}] and song_vocal(studio)["line"] == "current"
    (studio.ws.root / "Resources/singer/acoustic.onnx").write_bytes(MODELS["singer/acoustic.onnx"])
    assert "changed_from" not in json.loads(request(studio, "GET", sing_path(studio, "/api/sing"))[1])

    # the mix is no part of the line; the tempo is (the fit stays)
    rewrite_lead(studio.store, mix={"volume": 30})
    assert song_vocal(studio)["line"] == "current" and song_vocal(studio)["mix"] == {"volume": 30, "pan": 64}
    studio.store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bpm": 120}]})
    assert (song_vocal(studio)["fit"], song_vocal(studio)["line"]) == ("current", "stale")
    # a line asked for before that change is not kept for the song as it is now
    assert keep(studio, asked["identity"], samples)[1]["error"]["code"] == "SUNG_LINE_CHANGED"
    # the stale line is still the part's line: a file of the same voice changed since it was made is said before another
    # line is made, and the kept line is not taken for out of date by it
    resources = studio.ws.root / "Resources"
    (resources / "singer/acoustic.onnx").write_bytes(b"another acoustic model")
    again = json.loads(request(studio, "GET", sing_path(studio, "/api/sing"))[1])
    assert again["changed_from"] == [{"render": body["render"], "files": ["acoustic"]}] and song_vocal(studio)["line"] == "stale"
    # another voice named for the first time is the lyrics' new choice, not a change of files a line of it was made with:
    # nothing is said of it, and the vocoder, which the kept line was made with too, is as it was
    shutil.copytree(resources / "singer", resources / "tenor")
    rewrite_lead(studio.store, voice="tenor")
    tried = json.loads(request(studio, "GET", sing_path(studio, "/api/sing"))[1])
    assert tried["voice"] == "tenor" and "changed_from" not in tried
    status, kept = keep(studio, tried["identity"], struct.pack(f"<{tried['frames'] * tried['hop']}f", *([0.5] * (tried["frames"] * tried["hop"]))))
    assert status == 200 and kept["render"] > body["render"]
    # that voice tried, sung, and undone: the first voice is the lyrics' again, and the line made with it is still the
    # evidence of its files, though a newer line of the other voice is kept and neither plays now (the tempo changed)
    history.undo(studio.store, "ai.main")
    assert song_vocal(studio)["voice"] == "singer" and song_vocal(studio)["line"] == "stale"
    again = json.loads(request(studio, "GET", sing_path(studio, "/api/sing"))[1])
    assert again["changed_from"] == [{"render": body["render"], "files": ["acoustic"]}]


def test_mutes_are_kept_for_what_the_song_has_and_read_with_it(studio: StudioServer) -> None:
    write_lead(studio.store)
    track = studio.store.state["tracks"]["Vocal"]["id"]
    project = studio.store.project
    shown = lambda: json.loads(request(studio, "GET", "/api/song")[1])["muted"]  # noqa: E731
    assert shown() == {"tracks": [], "lyrics": []}
    status, body = post_json(studio, "/api/mute", {"project": project, "tracks": [track], "lyrics": ["lead"], "muted": True})
    assert status == 200, body
    assert shown() == {"tracks": [track], "lyrics": ["lead"]}
    # one key the song does not have refuses the whole change; another project's page changes nothing
    assert post_json(studio, "/api/mute", {"project": project, "tracks": [track], "lyrics": ["gone"], "muted": False})[1]["error"]["code"] == "LYRICS_MISSING"
    assert post_json(studio, "/api/mute", {"project": [0, 0], "tracks": [track], "lyrics": [], "muted": False})[1]["error"]["code"] == "PROJECT_REPLACED"
    assert shown() == {"tracks": [track], "lyrics": ["lead"]}
    # mute all names every track and lyrics part the song has now (the fixture's own instruments too): a list that
    # leaves one out (one added since the page read the song) refuses it whole
    everything = sorted(t["id"] for t in studio.store.state["tracks"].values())
    every = {"project": project, "tracks": everything, "lyrics": ["lead"], "muted": False, "all": True}
    assert post_json(studio, "/api/mute", {**every, "tracks": [track]})[1]["error"]["code"] == "SONG_PARTS_CHANGED"
    assert post_json(studio, "/api/mute", {**every, "lyrics": []})[1]["error"]["code"] == "SONG_PARTS_CHANGED"
    assert shown() == {"tracks": [track], "lyrics": ["lead"]}
    assert post_json(studio, "/api/mute", every)[0] == 200 and shown() == {"tracks": [], "lyrics": []}
    assert post_json(studio, "/api/mute", {**every, "muted": True})[0] == 200 and shown() == {"tracks": everything, "lyrics": ["lead"]}
    # a mute is not part of the song's history: undo leaves it
    status, _ = post_json(studio, "/api/undo", {"project": project})
    after = sorted(t["id"] for t in studio.store.state["tracks"].values())
    assert status == 200 and track in after and shown()["tracks"] == after


def post_json(studio: StudioServer, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode()
    status, raw, _ = request(studio, "POST", path, data, {"Content-Type": "application/json", "Content-Length": str(len(data))})
    return status, json.loads(raw)


def test_a_missing_variance_model_is_said_where_it_is_named(studio: StudioServer) -> None:
    root = studio.ws.root / "Resources"
    put_bank(root)
    (root / "singer/files/variance.onnx").unlink()
    write_lead(studio.store)
    status, body, _ = request(studio, "GET", sing_path(studio, "/api/sing"))
    error = json.loads(body)["error"]
    assert (status, error["code"], error["where"]) == (400, "VOICE_UNAVAILABLE", "variance") and "missing" in error["message"]
