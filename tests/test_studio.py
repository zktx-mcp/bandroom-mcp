from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator

import pytest

from bandroom.core.events import EventStore
from bandroom.core.project import InitResult
from bandroom.studio.server import StudioServer
from tests.conftest import build_song


@pytest.fixture
def studio(project: InitResult, store: EventStore) -> Iterator[StudioServer]:
    build_song(store)
    server = StudioServer(project.workspace, store, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def get(server: StudioServer, path: str, headers: dict[str, str] | None = None, method: str = "GET") -> tuple[int, bytes, dict[str, str]]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    conn.request(method, path, headers=headers or {})
    res = conn.getresponse()
    body = res.read()
    conn.close()
    return res.status, body, dict(res.getheaders())


def test_song_is_laid_out_in_absolute_ticks(studio: StudioServer) -> None:
    status, body, _ = get(studio, "/api/song")
    assert status == 200
    song = json.loads(body)
    assert [s["name"] for s in song["sections"]] == ["A", "B", "A"]
    assert [s["start_tick"] for s in song["sections"]] == [0, 3840, 5760]
    piano, drums = song["tracks"]
    assert piano["id"] == "Piano" and piano["instrument_name"] == "Acoustic Grand Piano"
    # The A clip plays in both A sections.
    assert piano["notes"] == [[0, 960, 60, 90], [5760, 960, 60, 90]]
    assert drums["drums"] is True and drums["notes"] == [[3840, 240, 36, 90]]


def test_seq_follows_writes_from_other_processes(studio: StudioServer, project: InitResult) -> None:
    before = json.loads(get(studio, "/api/seq")[1])["seq"]
    other = EventStore.open(project.workspace.db_path)
    try:
        other.append("human", "palette_added", {"item_id": "bass.upright", "kind": "instrument", "body": {"program": 32}})
    finally:
        other.close()
    assert json.loads(get(studio, "/api/seq")[1])["seq"] == before + 1


def test_serves_the_screen_and_midi(studio: StudioServer) -> None:
    status, body, headers = get(studio, "/")
    assert status == 200 and b"Bandroom" in body and headers["Content-Type"].startswith("text/html")
    status, body, _ = get(studio, "/static/app.js")
    assert status == 200 and b"/api/song" in body
    status, body, _ = get(studio, "/api/song.mid")
    assert status == 200 and body.startswith(b"MThd")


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
    status, _, _ = get(studio, "/api/seq", {"Origin": f"http://localhost:{studio.server_port}", "Host": f"localhost:{studio.server_port}"})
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


def test_serves_the_songs_own_soundfont(studio: StudioServer) -> None:
    status, body, headers = get(studio, "/api/soundfont")  # the one init copied into the song folder
    assert status == 200 and body.startswith(b"RIFF") and headers["X-Soundfont-Name"] == "Default.sf3"
    assert headers["Cache-Control"] == "no-store"
    (studio.ws.soundfonts_dir / "A_mine.sf2").write_bytes(b"RIFF....sfbk")
    assert get(studio, "/api/soundfont")[2]["X-Soundfont-Name"] == "A_mine.sf2"  # the first in alphabetical order


def test_a_post_to_an_unknown_path_is_refused(studio: StudioServer) -> None:
    status, body, _ = get(studio, "/api/song", method="POST")
    assert status == 405 and json.loads(body)["error"]["code"] == "READ_ONLY"


def test_without_a_port_it_moves_past_a_busy_one(project: InitResult, store: EventStore, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    from bandroom.studio import server as studio_server

    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen()
    monkeypatch.setattr(studio_server, "DEFAULT_PORT", busy.getsockname()[1])
    try:
        server = studio_server._listen(project.workspace, store, None)
        assert server.server_port > busy.getsockname()[1]
        server.server_close()
        with pytest.raises(Exception) as excinfo:
            studio_server._listen(project.workspace, store, busy.getsockname()[1])
        assert excinfo.value.code == "PORT_IN_USE"
    finally:
        busy.close()


def test_song_tells_the_screen_each_tracks_midi_channel(studio: StudioServer) -> None:
    # The screen mutes a track by its channel, so it must match the MIDI the screen plays.
    song = json.loads(get(studio, "/api/song")[1])
    assert {t["id"]: t["channel"] for t in song["tracks"]} == {"Piano": 0, "Drums": 9}


def test_the_screen_gets_every_bar(studio: StudioServer) -> None:
    # The screen does all bar and beat arithmetic with this table: [start tick, beats, beat note value] per bar.
    song = json.loads(get(studio, "/api/song")[1])
    assert song["bars"] == [[n * 1920, 4, 4] for n in range(5)] and song["total_ticks"] == 5 * 1920
    assert "ticks_per_bar" not in song and "ticks_per_beat" not in song


@pytest.mark.parametrize("length", ["abc", "-5"])
def test_a_bad_content_length_is_a_clear_error(studio: StudioServer, length: str) -> None:
    status, body, _ = get(studio, "/api/selection", headers={"Content-Length": length}, method="POST")
    assert status == 400 and json.loads(body)["error"]["code"] == "BAD_REQUEST"


def test_hidden_files_are_not_soundfonts(studio: StudioServer) -> None:
    (studio.ws.soundfonts_dir / "._Default.sf3").write_bytes(b"\0\5\26\7 macOS metadata")
    assert get(studio, "/api/soundfont")[2]["X-Soundfont-Name"] == "Default.sf3"
