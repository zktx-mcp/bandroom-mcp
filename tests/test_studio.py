"""What the studio decides for each request (``Studio.handle``): the song, its playback, the soundfonts and the guards.
The web server, the engine's runs and the RMIDI check wait on the host, so they are checked by the Node tests in
``test/``: here the engine is not run (``nothing_held``)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from bandroom import works
from bandroom.errors import BandroomError
from bandroom.server import create_server
from bandroom.core.events import EventStore
from bandroom.core.project import InitResult
from bandroom.core.state import library_body
from bandroom.core.tracks import create_track
from bandroom.soundfont import request_sounds
from bandroom.studio import server as studio_server
from bandroom.studio.server import Studio
from bandroom.workspace import command

from .conftest import FAKE_SERVER, OTHER, PRESETS, call, error, get, payload, post, request, resources, soundfont_file, studio_song, use_soundfonts

pytestmark = pytest.mark.usefixtures("engine_not_run")  # what the synthesizer holds is checked in tests/waiting


def test_song_is_laid_out_in_absolute_ticks(studio: Studio) -> None:
    studio.store.append("ai.main", "structure_set", {"sections": [{"name": "A", "chords": "C | G"}]})
    status, body, _ = get(studio, "/api/song")
    assert status == 200
    song = json.loads(body)
    assert [s["section"] for s in song["sections"]] == ["A", "B", "A2"]
    assert [s["start_tick"] for s in song["sections"]] == [0, 3840, 5760]
    assert song["chords"] == {"A": "C | G"}
    piano, drums = song["tracks"]
    assert piano["track"] == "Piano" and piano["instrument_name"] == "Acoustic Grand Piano"
    # The piano has a clip in A and one in A2.
    assert piano["notes"] == [[0, 960, 60, 90], [5760, 960, 60, 90]]
    assert drums["drums"] is True and drums["notes"] == [[3840, 240, 36, 90]]


def test_revision_follows_writes_from_other_processes(studio: Studio, project: InitResult) -> None:
    before = json.loads(get(studio, "/api/status")[1])["revision"]
    other = EventStore.open(project.workspace)
    other.append("human", "library_added", {"item_id": "bass.upright", "kind": "instrument", "body": {"program": 32}})
    assert json.loads(get(studio, "/api/status")[1])["revision"] == before + 1


def test_tabs_keep_their_own_file_selection_and_downloads(studio: Studio) -> None:
    told = json.loads(get(studio, "/api/status")[1])
    assert told["work_target"]["id"] == told["project"]["work"] and told["work_target"]["origin"] == {"kind": "new"}
    assert (told["work_target"]["folder"], told["work_target"]["file"]) == ("song", "song.bandroom")
    works.copy_work(studio.ws, "my mix.bandroom", None, target=studio.store.work)
    listed = json.loads(get(studio, "/api/works")[1])
    assert [row["file"] for row in listed["works"]] == ["my mix.bandroom", works.FIRST_FILE]
    assert json.loads(get(studio, "/api/status")[1])["error"]["code"] == "WORK_AMBIGUOUS"
    path = "?" + urlencode({"file": "my mix.bandroom", "work": listed["works"][0]["id"]})
    status = json.loads(get(studio, "/api/status" + path)[1])
    song = json.loads(get(studio, "/api/song" + path)[1])
    assert status["project"] == song["project"] != told["project"]
    assert status["work_target"]["file"] == song["file"] == "my mix.bandroom"
    assert status["work_target"]["path"] == str(studio.ws.works_dir / "my mix.bandroom")
    assert song["downloads"] == {"mid": "my mix.mid", "wav": "my mix.wav", "rmi": "my mix.rmi"}


    client = create_server(studio.store, studio.ws)
    for bar, page in enumerate([told, status], 1):
        pick = {"tracks": [song["tracks"][0]["id"]], "from_bar": bar, "to_bar": bar}
        assert post(studio, "/api/selection", {"project": page["project"], "selection": pick})[0] == 200
    for bar, page in enumerate([told, status], 1):
        shown = page["project"]
        assert json.loads(get(studio, "/api/song?" + urlencode({"project": json.dumps(shown)}))[1])["project"] == shown
        assert payload(call(client, "get_selection", {"file": shown["file"]}))["selection"]["from_bar"] == bar
    assert post(studio, "/api/selection", {"project": told["project"], "selection": None})[0] == 200
    assert payload(call(client, "get_selection", {"file": song["file"]}))["selection"]["from_bar"] == 2


def test_all_track_locks_are_one_person_only_change_for_the_displayed_tracks(studio):
    store = studio.store
    client = create_server(store, studio.ws)
    original = studio_song(studio)
    stale = {"tracks": original["order"], "locked": True}
    store.append("ai.main", "track_created", {"track": "Voice", "kind": "vocal"})
    tracks = studio_song(studio)["order"]
    request = {"tracks": tracks, "locked": True}
    before = payload(call(client, "get_state"))["revision"]
    with pytest.raises(BandroomError) as denied:
        store.append("ai.main", "track_locks_set", request)
    assert denied.value.code == "FORBIDDEN"
    assert post(studio, "/api/track_locks", stale)[1]["error"]["code"] == "SONG_PARTS_CHANGED"
    assert post(studio, "/api/track_locks", request) == (200, {"revision": before + 1, "owner": "human"})
    assert post(studio, "/api/track_locks", request)[1]["error"]["code"] == "NO_CHANGE"
    history = payload(call(client, "get_history"))
    notice, = history["changes_by_others"]["changes"]
    assert notice == {"type": "track_locks_set", "revision": before + 1, "author": "human", "target": "all tracks", "owner": "human"}
    assert history["changes"][0] == {**notice, "time": history["changes"][0]["time"]}
    assert all(t["owner"] == "human" for t in store.state_at(before + 1)["tracks"].values())
    assert error(call(client, "delete_track", {"track": "Voice"}))["code"] == "NOT_OWNER"
    post(studio, "/api/track", {"track": tracks[0], "owner": "ai.main"})
    assert [r["owner"] for r in studio_song(studio)["tracks"]] == ["ai.main", "human"]
    assert post(studio, "/api/track_locks", {**request, "locked": False}) == (200, {"revision": before + 3, "owner": "ai.main"})
    assert all(t["owner"] == "ai.main" for t in store.state["tracks"].values())


def test_work_lock_protects_both_authors_and_full_copy_is_independent(studio):
    ws = studio.ws
    client = create_server(studio.store, ws)
    source = payload(call(client, "join"))["work"]
    shown = studio.store.shown
    track = studio.store.state["tracks"]["Piano"]["id"]
    assert post(studio, "/api/track", {"track": track, "owner": "human"})[0] == 200
    point = payload(call(client, "save_point", {"name": "Start"}))["save_point"]
    with pytest.raises(BandroomError) as denied:
        studio.store.append("ai.main", "work_lock_set", {"work_locked": True})
    assert denied.value.code == "FORBIDDEN"
    status, locked = post(studio, "/api/work_lock", {"work_locked": True})
    assert status == 200 and locked == {"work_locked": True, "revision": point["revision"] + 1}
    assert json.loads(get(studio, "/api/song")[1])["work_locked"]
    assert payload(call(client, "get_state"))["work_locked"]
    for path, args in (("track_locks", {"tracks": studio_song(studio)["order"], "locked": True}),
                       ("track", {"track": track, "owner": "ai.main"}), ("mix", {"tracks": {str(track): {"volume": 25}}})):
        assert post(studio, "/api/" + path, args)[1]["error"]["code"] == "WORK_LOCKED"
    for name, args in (("create_track", {"track": "New", "instrument": 40}), ("set_song_info", {"title": "Wrong"}),
                       ("delete_track", {"track": "Drums"}), ("save_point", {"name": "Wrong"})):
        assert error(call(client, name, args))["code"] == "WORK_LOCKED"
    assert studio.store.latest_revision() == locked["revision"]
    assert post(studio, "/api/mute", {"project": shown, "tracks": [track], "muted": True})[0] == 200
    assert post(studio, "/api/tags/create", {"from_bar": 1, "to_bar": 1, "tag": "Idea", "text": "Try this"})[0] == 200
    assert error(call(client, "delete_tag", {"tag": "Idea"}))["code"] == "NOT_AUTHOR"
    payload(call(client, "write_memo", {"tag": "Idea", "text": "OK"}))
    assert payload(call(client, "export_midi"))["file"] == source["file"]
    copy = {"file": "Whole.bandroom"}
    payload(call(client, "copy_work", copy))
    payload(call(client, "copy_work", {"file": "Early.bandroom", "save_point": point["id"]}))
    assert not payload(call(client, "join", {"file": "Early.bandroom"}))["work_locked"]
    assert payload(call(client, "get_save_points", copy))["save_points"] == [point]
    whole = json.loads(get(studio, "/api/song?file=Whole.bandroom")[1])
    assert whole["work_locked"] and track in whole["muted"]
    assert post(studio, "/api/work_lock", {"project": whole["project"], "work_locked": False})[0] == 200
    for file, expected in ((source["file"], True), (copy["file"], False)):
        reopened = EventStore.open(ws, file=file)
        assert reopened.state.get("work_locked", False) is expected
        assert reopened.state["tracks"]["Piano"]["owner"] == "human"
    payload(call(client, "open_work", copy))
    assert not payload(call(client, "join"))["work_locked"]
    assert error(call(client, "delete_track", {"track": "Piano"}))["code"] == "NOT_OWNER"
    payload(call(client, "set_song_info", {"title": "Changed copy"}))


def test_serves_the_studio_and_midi(studio: Studio) -> None:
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
def test_refuses_other_hosts_and_origins(studio: Studio, headers: dict[str, str]) -> None:
    status, body, _ = get(studio, "/api/song", headers)
    assert status == 403
    assert json.loads(body)["error"]["code"] == "FORBIDDEN_ORIGIN"


def test_accepts_its_own_origin(studio: Studio) -> None:
    status, _, _ = get(studio, "/api/status", {"Origin": f"http://localhost:{studio.port}", "Host": f"localhost:{studio.port}"})
    assert status == 200


def test_static_files_stay_inside_the_static_folder(studio: Studio) -> None:
    assert get(studio, "/static/../server.py")[0] == 404
    assert get(studio, "/static/%2e%2e/server.py")[0] == 404


def test_a_missing_soundfont_withholds_the_tracks_that_play_from_it(studio: Studio) -> None:
    before = json.loads(get(studio, "/api/status")[1])["performance"]
    for font in resources(studio.ws).iterdir():
        font.unlink()
    status, body, _ = get(studio, "/api/soundfont")
    assert status == 404
    error = json.loads(body)["error"]
    assert error["code"] == "NO_SOUNDFONT" and "resources" in error["hint"] and command("connect") in error["hint"]
    # the status names another performance, so the page reads the song again; its playback says which tracks and why
    assert json.loads(get(studio, "/api/status")[1])["performance"] != before
    unavailable = studio_song(studio)["playback"]["unavailable"]
    assert unavailable["code"] == "SOUNDFONT_MISSING" and [t["track"] for t in unavailable["affected"]] == ["Piano", "Drums"]
    # another file put in the folder, the default now, is not taken for the one they were chosen from
    use_soundfonts(studio.ws, {"Another.sf2": PRESETS})
    assert studio_song(studio)["playback"]["unavailable"]["code"] == "SOUNDFONT_MISSING"
    # the file put back as it was plays them again
    (resources(studio.ws) / "Default.sf3").write_bytes(FAKE_SERVER["Default.sf3"])
    assert "unavailable" not in studio_song(studio)["playback"]


def test_serves_the_songs_own_soundfont(studio: Studio) -> None:
    status, body, headers = get(studio, "/api/soundfont")  # the one init downloaded into the project folder
    assert status == 200 and body.startswith(b"RIFF") and headers["X-Soundfont-Name"] == "Default.sf3"
    assert headers["Cache-Control"] == "no-store"
    (resources(studio.ws) / "A_mine.sf2").write_bytes(b"RIFF....sfbk")
    assert get(studio, "/api/soundfont")[2]["X-Soundfont-Name"] == "A_mine.sf2"  # the first in alphabetical order


def test_a_post_to_an_unknown_path_is_refused(studio: Studio) -> None:
    status, body, _ = get(studio, "/api/song", method="POST")
    assert status == 405 and json.loads(body)["error"]["code"] == "NOT_AVAILABLE"


def test_song_tells_the_studio_each_tracks_midi_channel(studio: Studio) -> None:
    # Each as it is written, counted from 1.
    song = json.loads(get(studio, "/api/song")[1])
    assert {t["track"]: (t["port"], t["channel"]) for t in song["tracks"]} == {"Piano": (1, 1), "Drums": (1, 10)}


def test_the_studio_gets_every_bar(studio: Studio) -> None:
    # The studio does all bar and beat arithmetic with this table: [start tick, beats, beat note value, ticks per beat,
    # start in seconds] per bar. At 96 BPM a bar of four quarter notes lasts 4 * 60 / 96 = 2.5 seconds.
    song = json.loads(get(studio, "/api/song")[1])
    assert song["info"]["bpm"] == 96
    assert song["bars"] == [[n * 1920, 4, 4, 480, 2.5 * n] for n in range(5)] and song["total_ticks"] == 5 * 1920
    # and, row for row, where each beat starts and where the bar ends: the page looks them up
    assert song["bar_beats"] == [[n * 1920 + beat * 480 for beat in range(4)] + [(n + 1) * 1920] for n in range(5)]


@pytest.mark.parametrize("length", ["abc", "-5"])
def test_a_bad_content_length_is_a_clear_error(studio: Studio, length: str) -> None:
    status, body, _ = get(studio, "/api/selection", headers={"Content-Length": length}, method="POST")
    assert status == 400 and json.loads(body)["error"]["code"] == "BAD_REQUEST"


@pytest.mark.parametrize("body", [b"{not json", b"[1, 2]"])
def test_a_body_that_is_not_a_json_object_is_refused(studio: Studio, body: bytes) -> None:
    status, raw, _ = request(studio, "POST", "/api/selection", body, {"Content-Type": "application/json", "Content-Length": str(len(body))})
    assert status == 400 and json.loads(raw)["error"]["code"] == "BAD_JSON"


def test_an_unknown_page_is_not_found(studio: Studio) -> None:
    status, raw, _ = get(studio, "/api/nothing")
    assert status == 404 and json.loads(raw)["error"]["code"] == "NOT_FOUND"


def test_hidden_files_are_not_soundfonts(studio: Studio) -> None:
    (resources(studio.ws) / "._Default.sf3").write_bytes(b"\0\5\26\7 macOS metadata")
    assert get(studio, "/api/soundfont")[2]["X-Soundfont-Name"] == "Default.sf3"


def _fonts(studio: Studio) -> Any:
    """Default.sf2 at the top, two more in a folder; returns what a write reads them with (``request_sounds``)."""
    use_soundfonts(studio.ws, {"Default.sf2": PRESETS, "piano/Concert.sf2": OTHER, "piano/Other.sf2": OTHER})
    return request_sounds(studio.ws)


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


def test_each_track_plays_the_soundfont_its_sound_was_chosen_from(studio: Studio) -> None:
    sounds = _fonts(studio)
    create_track(studio.store, "ai.main", "Keys", "Mellow Grand Piano", sounds=sounds)
    create_track(studio.store, "ai.main", "Grand", "Bright Grand", soundfont="piano/Other.sf2", sounds=sounds)
    listed = json.loads(get(studio, "/api/soundfonts")[1])["soundfonts"]
    assert [f["soundfont"] for f in listed] == ["Default.sf2", "piano/Concert.sf2", "piano/Other.sf2"]
    assert all(f["bank_id"] == f"{f['soundfont']}@{f['sha256']}" for f in listed)  # a bank is its path and content
    # the work keeps where each sound was taken from, the default soundfont too, by its path and content: Piano's from
    # the default the project had when it was chosen, which another file is now
    state = studio.store.state
    kept = {name: library_body(state, state["tracks"][name]["instrument"]).get("resource") for name in ("Keys", "Grand", "Piano")}
    assert kept == {"Keys": {"soundfont": "Default.sf2", "sha256": listed[0]["sha256"]},
                    "Grand": {"soundfont": "piano/Other.sf2", "sha256": listed[2]["sha256"]},
                    "Piano": {"soundfont": "Default.sf3", "sha256": hashlib.sha256(FAKE_SERVER["Default.sf3"]).hexdigest()}}
    offered = json.loads(get(studio, "/api/sounds?soundfont=piano/Other.sf2")[1])
    assert (offered["soundfont"], offered["bank_id"]) == ("piano/Other.sf2", listed[2]["bank_id"])
    bright, kit = offered["sounds"][1:3]
    assert {k: kit[k] for k in ("name", "program", "bank", "drums", "group")} == {"name": "Studio Kit", "program": 0, "bank": 0, "drums": True, "group": "Drum kits"}
    # what a track change names each by, a drum kit by its program, and the numbers the file sends for it: its own
    assert (kit["instrument"], kit["patch"]) == ({"program": 0, "drums": True}, {"program": 0, "bank": 0, "bank_lsb": 0})
    assert (bright["instrument"], bright["patch"]) == ({"program": 0, "bank": 1, "drums": False}, {"program": 0, "bank": 1, "bank_lsb": 0})
    status, body, headers = get(studio, "/api/soundfont?soundfont=piano/Other.sf2")
    assert status == 200 and headers["X-Soundfont-Name"] == "piano/Other.sf2"
    assert body == (resources(studio.ws) / "piano" / "Other.sf2").read_bytes()  # the file as it is
    assert get(studio, "/api/soundfont?soundfont=../x.sf2")[0] == 404  # not one of the soundfonts
    song = studio_song(studio)
    ids = {t["track"]: t["id"] for t in song["tracks"]}
    # The default changed since Piano and Drums were chosen: they are not played from the new one, nor is anything else
    # in their place. Play names them, with the performance the status names too, so the page does not read it again.
    refused = song["playback"]
    assert refused["unavailable"]["code"] == "SOUNDFONT_MISSING"
    assert [(t["track"], t["soundfont"]) for t in refused["unavailable"]["affected"]] == [("Piano", "Default.sf3"), ("Drums", "Default.sf3")]
    assert refused["performance"] == json.loads(get(studio, "/api/status")[1])["performance"]
    # each such track's row says so with what the engine held (tests/waiting/engine.py): not run here

    def mute(muted: bool, *tracks: str) -> dict[str, Any]:
        status, data = post(studio, "/api/mute", {"project": studio.store.shown, "tracks": [ids[name] for name in tracks], "muted": muted})
        assert status == 200, data
        return studio_song(studio)["playback"]

    # whose notes need their sounds only a run tells, and none is made here: a track still on may have some, on a channel
    # they share, until every instrument track is off
    unread = mute(True, "Piano", "Drums")["unavailable"]
    assert unread["code"] == "SOUNDFONT_MISSING" and [(t["track"], t["needed_by"]) for t in unread["affected"]] == [("Piano", None), ("Drums", None)]
    played = mute(True, "Keys", "Grand")
    # switched off, they select no sound: no default one is chosen for them, muted or not. The rest they send stays, for
    # a track that shares a channel with them.
    messages = played["schedule"]["messages"]
    selects = [row for row in messages if row["data"][0] & 0xF0 == 0xC0 or row["data"][0] & 0xF0 == 0xB0 and row["data"][1] in (0, 32)]
    assert {row["origin"]: row["lacking"] for row in selects if row["origin"] in (ids["Piano"], ids["Drums"])} == {ids["Piano"]: 0, ids["Drums"]: 1}
    assert [row for row in messages if "lacking" in row] == [row for row in selects if row["origin"] in (ids["Piano"], ids["Drums"])]
    # the banks it is played with: the default one, the one the tracks that named none play from, first
    assert [(b["soundfont"], b["role"], b["sha256"]) for b in played["banks"]] == [
        ("Default.sf2", "default", listed[0]["sha256"]), ("piano/Other.sf2", "alternate", listed[2]["sha256"])]
    # the file the studio plays is the downloaded one, with each sound's own numbers
    playback = _picks(base64.b64decode(played["midi"]))
    assert playback == _picks(get(studio, "/api/song.mid")[1])
    assert playback["Mellow Grand Piano"] == [("msb", 8), ("lsb", 0), ("program", 0)]
    assert playback["Bright Grand (piano/Other.sf2)"] == [("msb", 1), ("lsb", 0), ("program", 0)]

    def bound(playback: dict[str, Any], name: str) -> set[str]:
        return {row["binding"] for row in playback["schedule"]["messages"] if row["origin"] == ids[name] and "binding" in row}

    assert (bound(played, "Keys"), bound(played, "Grand")) == ({played["banks"][0]["id"]}, {played["banks"][1]["id"]})
    # Another file put at that path, even with its old times, is a change: the track keeps its sound as chosen and is
    # not played in its place, while the rest is.
    replaced = resources(studio.ws) / "piano" / "Other.sf2"
    before = replaced.stat()
    replaced.write_bytes(soundfont_file(PRESETS))
    os.utime(replaced, ns=(before.st_atime_ns, before.st_mtime_ns))
    again = json.loads(get(studio, "/api/soundfonts")[1])["soundfonts"]
    assert [f["sha256"] == g["sha256"] for f, g in zip(listed, again)] == [True, True, False]
    assert get(studio, "/api/soundfont?soundfont=piano/Other.sf2")[2]["X-Soundfont-Sha256"] == again[2]["sha256"]
    unavailable = mute(False, "Grand")["unavailable"]
    assert [(t["track"], t["soundfont"], t["code"]) for t in unavailable["affected"]] == [
        ("Piano", "Default.sf3", "SOUNDFONT_MISSING"), ("Drums", "Default.sf3", "SOUNDFONT_MISSING"), ("Grand", "piano/Other.sf2", "SOUNDFONT_CHANGED")]
    without = mute(True, "Grand")
    assert [(b["soundfont"], b["role"]) for b in without["banks"]] == [("Default.sf2", "default")]
    assert bound(without, "Grand") == set() and bound(without, "Keys") == {without["banks"][0]["id"]}
    # choosing Piano's sound again, from the file there now, is how it takes another file
    create_track(studio.store, "ai.main", "Piano 2", "Acoustic Grand Piano", sounds=request_sounds(studio.ws))
    again_kept = library_body(studio.store.state, studio.store.state["tracks"]["Piano 2"]["instrument"])["resource"]
    assert again_kept == {"soundfont": "Default.sf2", "sha256": listed[0]["sha256"]}


def test_a_soundfont_with_any_name_is_served(studio: Studio) -> None:
    from urllib.parse import quote, unquote

    (resources(studio.ws) / "ピアノ.sf2").write_bytes(b"RIFF....sfbk")
    status, body, headers = get(studio, "/api/soundfont?soundfont=" + quote("ピアノ.sf2"))
    assert status == 200 and body.startswith(b"RIFF") and unquote(headers["X-Soundfont-Name"]) == "ピアノ.sf2"


def test_a_tag_edit_without_its_name_is_refused(studio: Studio) -> None:
    status, data = post(studio, "/api/tags/delete", {})
    assert status == 400 and data["error"]["code"] == "BAD_ARGUMENT" and data["error"]["where"] == "tag"


def test_an_unexpected_failure_still_answers(studio: Studio, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(studio_server, "timeline", broken)
    status, body, _ = get(studio, "/api/song")
    assert status == 500 and json.loads(body)["error"]["code"] == "INTERNAL_ERROR"


def test_a_track_takes_a_sound_by_its_numbers_in_the_soundfont_named(studio: Studio) -> None:
    """/api/track with an instrument by numbers and a soundfont, the default one named too, gives that soundfont's sound."""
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
    # The picker sends the content its list was read from: a sound picked from a file replaced since is not taken from
    # the file there now, and nothing changes; picked from the list as it is now, it is taken from that file.
    offered = json.loads(get(studio, "/api/sounds?soundfont=piano/Other.sf2")[1])
    (resources(studio.ws) / "piano" / "Other.sf2").write_bytes(soundfont_file(PRESETS))
    keys = next(t for t in studio_song(studio)["tracks"] if t["track"] == "Keys")
    before = studio.store.latest_revision()
    status, data = post(studio, "/api/track", {"track": keys["id"], "instrument": offered["sounds"][1]["instrument"], "soundfont": "piano/Other.sf2", "sha256": offered["sha256"]})
    assert status == 400 and data["error"]["code"] == "SOUNDFONT_CHANGED" and studio.store.latest_revision() == before
    now = json.loads(get(studio, "/api/sounds?soundfont=piano/Other.sf2")[1])
    status, data = post(studio, "/api/track", {"track": keys["id"], "instrument": {"program": 4}, "soundfont": "piano/Other.sf2", "sha256": now["sha256"]})
    assert status == 200, data
    assert next(t for t in studio_song(studio)["tracks"] if t["track"] == "Keys")["resource"] == {"soundfont": "piano/Other.sf2", "sha256": now["sha256"]}
