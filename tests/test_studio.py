from __future__ import annotations

import base64
import errno
import http.client
import json
import os
import socketserver

import pytest

from bandroom.core.events import EventStore
from bandroom.core.project import InitResult
from bandroom.errors import BandroomError
from bandroom.studio.server import WRITE_BYTES, StudioServer

from .authority_support import unpack_rmidi
from .conftest import new_occurrences, OTHER, PRESETS, get, post, request, soundfont_file, studio_midi, use_soundfonts


def test_song_is_laid_out_in_absolute_ticks(studio: StudioServer) -> None:
    studio.store.append("ai.main", "structure_set", {"sections": [{"name": "A", "chords": "C | G"}]})
    status, body, _ = get(studio, "/api/song")
    assert status == 200
    song = json.loads(body)
    assert [s["section"] for s in song["occurrences"]] == ["A", "B", "A"]
    assert [s["start_tick"] for s in song["occurrences"]] == [0, 3840, 5760]
    assert song["chords"] == {"A": "C | G"}
    piano, drums = song["tracks"]
    assert piano["track"] == "Piano" and piano["instrument_name"] == "Acoustic Grand Piano"
    # The A clip plays in both A sections.
    assert piano["notes"] == [[0, 960, 60, 90], [5760, 960, 60, 90]]
    assert drums["drums"] is True and drums["notes"] == [[3840, 240, 36, 90]]


def test_revision_follows_writes_from_other_processes(studio: StudioServer, project: InitResult) -> None:
    before = json.loads(get(studio, "/api/status")[1])["revision"]
    other = EventStore.open(project.workspace.db_path)
    try:
        other.append("human", "library_added", {"item_id": "bass.upright", "kind": "instrument", "body": {"program": 32}})
    finally:
        other.close()
    assert json.loads(get(studio, "/api/status")[1])["revision"] == before + 1


def test_serves_the_studio_and_midi(studio: StudioServer) -> None:
    status, body, headers = get(studio, "/")
    assert status == 200 and b"Bandroom" in body and headers["Content-Type"].startswith("text/html")
    status, body, _ = get(studio, "/static/app.js")
    assert status == 200 and b"/api/song" in body
    status, body, _ = get(studio, "/api/song.mid")
    assert status == 200 and body.startswith(b"MThd")


def test_serves_the_singing_runtime_as_a_module_and_webassembly(studio: StudioServer) -> None:
    # a browser takes a module script and streams WebAssembly only with these types
    runtime = "/static/vendor/onnxruntime-web/"
    assert get(studio, runtime + "ort.wasm.bundle.min.mjs")[2]["Content-Type"] == "text/javascript; charset=utf-8"
    assert get(studio, runtime + "ort-wasm-simd-threaded.wasm")[2]["Content-Type"] == "application/wasm"


LARGE = "/static/vendor/onnxruntime-web/ort-wasm-simd-threaded.wasm"  # a body far larger than one write


def test_a_large_body_goes_out_whole_in_bounded_writes(studio: StudioServer, monkeypatch: pytest.MonkeyPatch) -> None:
    sizes: list[int] = []
    write = socketserver._SocketWriter.write

    def recorded(self, data) -> int:
        sizes.append(memoryview(data).nbytes)
        return write(self, data)

    monkeypatch.setattr(socketserver._SocketWriter, "write", recorded)
    status, body, headers = get(studio, LARGE)
    assert status == 200 and len(body) == int(headers["Content-Length"]) > WRITE_BYTES
    assert max(sizes) <= WRITE_BYTES


def test_an_answer_that_fails_after_it_began_is_ended_not_followed_by_another(studio: StudioServer, monkeypatch: pytest.MonkeyPatch) -> None:
    write = socketserver._SocketWriter.write

    def failing(self, data) -> int:
        if memoryview(data).nbytes == WRITE_BYTES:  # the body's first piece, after the headers went out
            raise OSError(errno.ENOBUFS, "No buffer space available")
        return write(self, data)

    monkeypatch.setattr(socketserver._SocketWriter, "write", failing)
    conn = http.client.HTTPConnection("127.0.0.1", studio.server_port, timeout=5)
    try:
        conn.request("GET", LARGE)
        res = conn.getresponse()
        assert res.status == 200
        with pytest.raises(http.client.IncompleteRead) as cut:
            res.read()
    finally:
        conn.close()
    assert cut.value.partial == b""  # no error answer was sent as if it were the rest of this one


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example:80"},
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
    ],
)
def test_refuses_other_hosts_and_origins(studio: StudioServer, headers: dict[str, str]) -> None:
    status, body, _ = get(studio, "/api/song", headers)
    assert status == 403
    assert json.loads(body)["error"]["code"] == "FORBIDDEN_ORIGIN"


def test_accepts_its_own_origin(studio: StudioServer) -> None:
    status, _, _ = get(studio, "/api/status", {"Origin": f"http://localhost:{studio.server_port}", "Host": f"localhost:{studio.server_port}"})
    assert status == 200


def test_static_files_stay_inside_the_static_folder(studio: StudioServer) -> None:
    assert get(studio, "/static/../server.py")[0] == 404
    assert get(studio, "/static/%2e%2e/server.py")[0] == 404


def test_missing_soundfont_says_where_to_put_one(studio: StudioServer) -> None:
    for font in studio.ws.soundfonts_dir.iterdir():
        font.unlink()
    status, body, _ = get(studio, "/api/soundfont")
    assert status == 404
    error = json.loads(body)["error"]
    assert error["code"] == "NO_SOUNDFONT" and "soundfonts" in error["hint"] and "bandroom connect" in error["hint"]
    # the status says why there is no performance, so the page reads the song again when the reason changes
    status = json.loads(get(studio, "/api/status")[1])
    assert status["performance"] is None and status["unavailable"]["code"] == "NO_SOUNDFONT"
    (studio.ws.soundfonts_dir / "Broken.sf2").write_bytes(b"RIFF")
    status = json.loads(get(studio, "/api/status")[1])
    assert status["performance"] is None and status["unavailable"]["code"] == "BAD_SOUNDFONT"


def test_serves_the_songs_own_soundfont(studio: StudioServer) -> None:
    status, body, headers = get(studio, "/api/soundfont")  # the one init downloaded into the project folder
    assert status == 200 and body.startswith(b"RIFF") and headers["X-Soundfont-Name"] == "Default.sf3"
    assert headers["Cache-Control"] == "no-store"
    (studio.ws.soundfonts_dir / "A_mine.sf2").write_bytes(b"RIFF....sfbk")
    assert get(studio, "/api/soundfont")[2]["X-Soundfont-Name"] == "A_mine.sf2"  # the first in alphabetical order


def test_a_post_to_an_unknown_path_is_refused(studio: StudioServer) -> None:
    status, body, _ = get(studio, "/api/song", method="POST")
    assert status == 405 and json.loads(body)["error"]["code"] == "NOT_AVAILABLE"


def test_without_a_port_it_moves_past_a_busy_one(project: InitResult, store: EventStore, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    from bandroom.studio import server as studio_server

    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen()
    monkeypatch.setattr(studio_server, "DEFAULT_PORT", busy.getsockname()[1])
    try:
        server = studio_server.listen(project.workspace, store, None)
        assert server.server_port > busy.getsockname()[1]
        server.server_close()
        with pytest.raises(BandroomError) as excinfo:
            studio_server.listen(project.workspace, store, busy.getsockname()[1])
        assert excinfo.value.code == "PORT_IN_USE"
    finally:
        busy.close()


def test_song_tells_the_studio_each_tracks_midi_channel(studio: StudioServer) -> None:
    # The parts that receive a track are read by its channel, so it must match the MIDI the studio plays.
    song = json.loads(get(studio, "/api/song")[1])
    assert {t["track"]: t["channel"] for t in song["tracks"]} == {"Piano": 0, "Drums": 9}


def test_the_studio_gets_every_bar(studio: StudioServer) -> None:
    # The studio does all bar and beat arithmetic with this table: [start tick, beats, beat note value, ticks per beat,
    # start in seconds] per bar. At 96 BPM a bar of four quarter notes lasts 4 * 60 / 96 = 2.5 seconds.
    song = json.loads(get(studio, "/api/song")[1])
    assert song["info"]["bpm"] == 96
    assert song["bars"] == [[n * 1920, 4, 4, 480, 2.5 * n] for n in range(5)] and song["total_ticks"] == 5 * 1920
    # and, row for row, where each beat starts and where the bar ends: the page looks them up
    assert song["bar_beats"] == [[n * 1920 + beat * 480 for beat in range(4)] + [(n + 1) * 1920] for n in range(5)]


@pytest.mark.parametrize("length", ["abc", "-5"])
def test_a_bad_content_length_is_a_clear_error(studio: StudioServer, length: str) -> None:
    status, body, _ = get(studio, "/api/selection", headers={"Content-Length": length}, method="POST")
    assert status == 400 and json.loads(body)["error"]["code"] == "BAD_REQUEST"


@pytest.mark.parametrize("body", [b"{not json", b"[1, 2]"])
def test_a_body_that_is_not_a_json_object_is_refused(studio: StudioServer, body: bytes) -> None:
    status, raw, _ = request(studio, "POST", "/api/selection", body, {"Content-Type": "application/json", "Content-Length": str(len(body))})
    assert status == 400 and json.loads(raw)["error"]["code"] == "BAD_JSON"


def test_an_unknown_page_is_not_found(studio: StudioServer) -> None:
    status, raw, _ = get(studio, "/api/nothing")
    assert status == 404 and json.loads(raw)["error"]["code"] == "NOT_FOUND"


def test_hidden_files_are_not_soundfonts(studio: StudioServer) -> None:
    (studio.ws.soundfonts_dir / "._Default.sf3").write_bytes(b"\0\5\26\7 macOS metadata")
    assert get(studio, "/api/soundfont")[2]["X-Soundfont-Name"] == "Default.sf3"


def _fonts(studio: StudioServer) -> object:
    """Default.sf2 at the top, two more in a folder; returns what reads them."""
    from bandroom.soundfont import soundfont_sounds

    use_soundfonts(studio.ws, {"Default.sf2": PRESETS, "piano/Concert.sf2": OTHER, "piano/Other.sf2": OTHER})
    return lambda font=None: soundfont_sounds(studio.ws, font)


def _picks(data: bytes) -> dict[str, list[tuple[str, int]]]:
    """Each track's bank selects and program changes, by the track's instrument name."""
    from bandroom.midi.read import read_midi

    midi = read_midi(data)
    out = {}
    for i in range(1, midi.track_count):
        events = midi.track(i)
        name = next((e.get("name") for e in events if e.kind == "instrument_name"), None)
        if name:
            out[name] = [
                ("program", e.get("program")) if e.kind == "program_change" else ("msb" if e.get("control") == 0 else "lsb", e.get("value"))
                for e in events
                if e.kind == "program_change" or e.kind == "control_change" and e.get("control") in (0, 32)
            ]
    return out


def test_each_soundfont_is_played_as_it_is_known_by_its_content(studio: StudioServer) -> None:
    from bandroom.core.tracks import create_track

    sounds = _fonts(studio)
    create_track(studio.store, "ai.main", "Keys", "Mellow Grand Piano", sounds=sounds)
    create_track(studio.store, "ai.main", "Grand", "Bright Grand", soundfont="piano/Other.sf2", sounds=sounds)
    listed = json.loads(get(studio, "/api/soundfonts")[1])["soundfonts"]
    assert [f["soundfont"] for f in listed] == ["Default.sf2", "piano/Concert.sf2", "piano/Other.sf2"]
    assert all(f["bank_id"] == f"{f['soundfont']}@{f['sha256']}" for f in listed)  # a bank is its path and content
    offered = json.loads(get(studio, "/api/sounds?soundfont=piano/Other.sf2")[1])
    assert (offered["soundfont"], offered["bank_id"]) == ("piano/Other.sf2", listed[2]["bank_id"])
    bright, kit = offered["sounds"][1:3]
    assert {k: kit[k] for k in ("name", "program", "bank", "drums", "group")} == {"name": "Studio Kit", "program": 0, "bank": 0, "drums": True, "group": "Drum kits"}
    # what a track change names each by, a drum kit by its program, and the numbers the file sends for it: its own
    assert (kit["instrument"], kit["patch"]) == ({"program": 0, "drums": True}, {"program": 0, "bank": 0, "bank_lsb": 0})
    assert (bright["instrument"], bright["patch"]) == ({"program": 0, "bank": 1, "drums": False}, {"program": 0, "bank": 1, "bank_lsb": 0})
    status, body, headers = get(studio, "/api/soundfont?soundfont=piano/Other.sf2")
    assert status == 200 and headers["X-Soundfont-Name"] == "piano/Other.sf2"
    assert body == (studio.ws.soundfonts_dir / "piano" / "Other.sf2").read_bytes()  # the file as it is
    assert get(studio, "/api/soundfont?soundfont=../x.sf2")[0] == 404  # not one of the soundfonts
    # A soundfont replaced under the same path is told apart, so the page reads its sounds and loads it again.
    replaced = studio.ws.soundfonts_dir / "piano" / "Other.sf2"
    before = replaced.stat()
    replaced.write_bytes(soundfont_file(PRESETS))
    os.utime(replaced, ns=(before.st_atime_ns, before.st_mtime_ns))  # even with its old times
    again = json.loads(get(studio, "/api/soundfonts")[1])["soundfonts"]
    assert [f["sha256"] == g["sha256"] for f, g in zip(listed, again)] == [True, True, False]
    assert get(studio, "/api/soundfont?soundfont=piano/Other.sf2")[2]["X-Soundfont-Sha256"] == again[2]["sha256"]
    song = json.loads(get(studio, "/api/song")[1])
    played = song["playback"]
    # the banks it is played with: the default soundfont, then each soundfont an instrument use names, as they are now
    assert [(b["soundfont"], b["role"], b["sha256"]) for b in played["banks"]] == [
        ("Default.sf2", "default", again[0]["sha256"]), ("piano/Other.sf2", "alternate", again[2]["sha256"])]
    # the file the studio plays is the downloaded one, with each sound's own numbers
    playback = _picks(base64.b64decode(played["midi"]))
    assert playback == _picks(get(studio, "/api/song.mid")[1])
    assert playback["Mellow Grand Piano"] == [("msb", 8), ("lsb", 0), ("program", 0)]
    assert playback["Bright Grand (piano/Other.sf2)"] == [("msb", 1), ("lsb", 0), ("program", 0)]
    # each use's bank select and program change come bound to its soundfont's bank, the default one's when it names none
    ids = {t["track"]: t["id"] for t in song["tracks"]}
    bound = lambda name: {row["binding"] for row in played["schedule"] if row["origin"] == ids[name] and "binding" in row}  # noqa: E731
    assert (bound("Keys"), bound("Grand")) == ({played["banks"][0]["id"]}, {played["banks"][1]["id"]})


def test_the_rmidi_file_renumbers_sounds_that_collide(studio: StudioServer) -> None:
    from bandroom.core.tracks import create_track, set_track

    sounds = _fonts(studio)
    create_track(studio.store, "ai.main", "Keys", "Grand Piano", sounds=sounds)  # program 0, bank 0 of the default
    create_track(studio.store, "ai.main", "Grand", "Concert Grand", soundfont="piano/Concert.sf2", sounds=sounds)  # also program 0, bank 0
    create_track(studio.store, "ai.main", "Kit", "drums", soundfont="piano/Concert.sf2", sounds=sounds)
    set_track(studio.store, "ai.main", "Keys", instrument_changes=[{"bar": 2, "instrument": "Concert Grand", "soundfont": "piano/Concert.sf2"}], sounds=sounds)
    result = json.loads(get(studio, "/api/rmidi")[1])
    midi, headers, _ = unpack_rmidi(result)
    assert headers == {(0, 0): "Grand Piano", (0, 128): "Standard", (0, 1): "Concert Grand", (1, 128): "Studio Kit"}
    assert result["title"] and result["revision"] == studio.store.state["revision"]
    assert {(m["track"], m["tick"], m["sound"]) for m in result["moves"]} == {
        ("Grand", 0, "Concert Grand"), ("Keys", 1920, "Concert Grand"), ("Kit", 0, "Studio Kit")}
    rmidi = _picks(midi)
    assert rmidi["Concert Grand (piano/Concert.sf2)"] == [("msb", 1), ("lsb", 0), ("program", 0)]
    assert rmidi["Studio Kit (piano/Concert.sf2)"][-1] == ("program", 1)
    assert rmidi["Acoustic Grand Piano"] == [("msb", 0), ("lsb", 0), ("program", 0), ("msb", 1), ("lsb", 0), ("program", 0)]


def test_the_rmidi_file_carries_only_the_sounds_the_song_plays(studio: StudioServer) -> None:
    from bandroom.core.tracks import create_track, set_track

    sounds = _fonts(studio)
    studio.store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")})
    create_track(studio.store, "ai.main", "Keys", "Grand Piano", sounds=sounds)
    set_track(studio.store, "ai.main", "Keys", instrument_changes=[{"bar": 2, "instrument": "Concert Grand", "soundfont": "piano/Concert.sf2"}], sounds=sounds)
    studio.store.append("ai.main", "clips_written", {"track": "Keys", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}]}]})
    studio.store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 1}], "occurrences": new_occurrences("A")})  # the change at bar 2 is kept, not played
    # 17 tracks with Keys are more than the 15 channels left beside the drums: those that play nothing give theirs up.
    for i in range(16):
        create_track(studio.store, "ai.main", f"T{i}", "Grand Piano", sounds=sounds)
    create_track(studio.store, "ai.main", "Spare", "Concert Grand", soundfont="piano/Concert.sf2", sounds=sounds)
    (studio.ws.soundfonts_dir / "piano" / "Concert.sf2").unlink()
    _, headers, _ = unpack_rmidi(json.loads(get(studio, "/api/rmidi")[1]))
    assert "Concert Grand" not in headers.values()
    tracks = {t["track"]: t for t in json.loads(get(studio, "/api/song")[1])["tracks"]}
    assert tracks["Keys"]["channel"] is not None and tracks["Keys"]["soundfonts"] == [None]
    assert tracks["Spare"]["channel"] is None and tracks["Spare"]["soundfonts"] == []


def test_a_soundfont_with_any_name_is_served(studio: StudioServer) -> None:
    from urllib.parse import quote, unquote

    (studio.ws.soundfonts_dir / "ピアノ.sf2").write_bytes(b"RIFF....sfbk")
    status, body, headers = get(studio, "/api/soundfont?soundfont=" + quote("ピアノ.sf2"))
    assert status == 200 and body.startswith(b"RIFF") and unquote(headers["X-Soundfont-Name"]) == "ピアノ.sf2"


def test_a_tag_edit_without_its_name_is_refused(studio: StudioServer) -> None:
    status, data = post(studio, "/api/tags/delete", {})
    assert status == 400 and data["error"]["code"] == "BAD_ARGUMENT" and data["error"]["where"] == "tag"


def test_an_unexpected_failure_still_answers(studio: StudioServer, monkeypatch: pytest.MonkeyPatch) -> None:
    import bandroom.studio.server as server_module

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(server_module, "timeline", broken)
    status, body, _ = get(studio, "/api/song")
    assert status == 500 and json.loads(body)["error"]["code"] == "INTERNAL_ERROR"


def test_a_track_takes_a_sound_by_its_numbers_in_the_soundfont_named(studio: StudioServer) -> None:
    """/api/track with an instrument by numbers and a soundfont, the default one named too, gives that soundfont's sound."""
    from bandroom.core.tracks import create_track

    sounds = _fonts(studio)
    create_track(studio.store, "ai.main", "Keys", "Grand Piano", sounds=sounds)
    create_track(studio.store, "ai.main", "Kit", "drums", sounds=sounds)

    def pick(track: str, instrument: dict, soundfont: str) -> dict:
        row = next(t for t in json.loads(get(studio, "/api/song")[1])["tracks"] if t["track"] == track)
        status, data = post(studio, "/api/track", {"track": row["id"], "instrument": instrument, "soundfont": soundfont})
        assert status == 200, data
        return next(t for t in json.loads(get(studio, "/api/song")[1])["tracks"] if t["track"] == track)

    assert pick("Keys", {"program": 4, "bank": 0}, "Default.sf2")["instrument_name"] == "Electric Piano 1"  # General MIDI
    keys = pick("Keys", {"program": 0, "bank": 8}, "Default.sf2")
    assert (keys["instrument_name"], keys["bank"], keys.get("soundfont")) == ("Mellow Grand Piano", 8, None)
    keys = pick("Keys", {"program": 0, "bank": 1}, "piano/Other.sf2")
    assert (keys["instrument_name"], keys["soundfont"]) == ("Bright Grand", "piano/Other.sf2")
    assert pick("Kit", {"program": 40, "drums": True}, "Default.sf2")["instrument_name"] == "Brush"
    assert pick("Kit", {"program": 0, "drums": True}, "piano/Concert.sf2")["instrument_name"] == "Studio Kit"
    # the numbers the picker sends for a sound it lists (``instrument``) name that sound
    for track, soundfont, name in (("Keys", "Default.sf2", "Mellow Grand Piano"), ("Keys", "piano/Other.sf2", "Bright Grand"), ("Kit", "Default.sf2", "Brush")):
        listed = json.loads(get(studio, f"/api/sounds?soundfont={soundfont}")[1])["sounds"]
        assert pick(track, next(s for s in listed if s["name"] == name)["instrument"], soundfont)["instrument_name"] == name
