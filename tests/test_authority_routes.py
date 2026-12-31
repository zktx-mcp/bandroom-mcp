"""One build for every route, and the revision each route's bytes belong to. What the engine held, the RMIDI file and
the independent player are checked where the engine runs (``tests/waiting/authority.py``); the studio's reads here are
made without an engine run (``conftest.engine_not_run``)."""

from __future__ import annotations

import base64
import hashlib
import json

import pytest

from bandroom import engine as engine_module
from bandroom.dsl.parse import TICK_ORDER
from bandroom.engine import held as engine_held, performance
from bandroom.export.smf import export_bytes
from bandroom.soundfont import soundfont_folder
from bandroom.studio import server as studio_server

from .authority_support import BAR, DEFAULT, SOUNDS, Q, ask, download, events, install, request, start, studio, track_row, write
from .conftest import finished, opened, soundfont_file

pytestmark = pytest.mark.usefixtures("engine_not_run")


def test_the_picture_and_the_playback_belong_to_one_read(empty, monkeypatch):
    install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=40)
    original = write(empty)
    decide = studio_server.performance

    def decided_then_changed(ws, state):  # another process changes the song while the answer is being made
        monkeypatch.setattr(studio_server, "performance", decide)
        played = decide(ws, state)
        with opened(empty["ws"]) as writer:
            ask(writer, "set_track", track="Lead", instrument=73)
        return played
    monkeypatch.setattr(studio_server, "performance", decided_then_changed)
    song = studio(empty)
    played = song["playback"]
    program, = [m.program for _, m in events(base64.b64decode(played["midi"]), "Lead") if m.type == "program_change"]
    # The page draws and plays from one answer: a second read for the picture would see the change.
    assert played["revision"] == song["revision"] == original["revision"] and track_row(song)["program"] == program == 40


def test_only_sections_that_send_notes_or_automation_are_listed(empty):
    install(empty)
    ask(empty, "set_structure", sections=[{"name": name, "bars": 1} for name in ("A", "B")], order=["A", "B"])
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty, notes=[])
    write(empty, section="B", notes=[], controllers=[{"controller": "expression", "points": [["1:1:0", 51]]}])
    sent = events(download(empty, "song.mid"), "Lead")
    assert any(t == BAR and m.type == "control_change" and m.control == 11 and m.value == 51 for t, m in sent)
    assert ask(empty, "get_state", detail="track", track="Lead")["sections"] == ["B"]


def test_applying_an_offer_takes_the_sound_from_the_file_it_was_offered_from(empty):
    """What the picker sends for a sound it lists (its numbers, the soundfont, and the content the list was read from:
    ``sounds.js`` apply) is that sound, as the tools read it too; a file put at that path later is another offer, marked
    apart. Refusing an offer of a file replaced since is ``test_studio``'s."""
    folder = install(empty)
    path = folder / "Second.sf2"
    path.write_bytes(soundfont_file([("Before", 40, 0)]))
    ask(empty, "create_track", track="Lead", instrument=73)
    track = track_row(studio(empty))["id"]
    offer = studio(empty, "sounds?soundfont=Second.sf2")
    chosen, = offer["sounds"]
    result = studio(empty, "track", {"track": track, "instrument": chosen["instrument"], "soundfont": offer["soundfont"], "sha256": offer["sha256"]})
    assert result["instrument_name"] == "Before"
    assert ask(empty, "get_state", detail="track", track="Lead")["instrument"] == result["instrument"]
    path.write_bytes(soundfont_file([("After", 40, 0)]))
    assert chosen["mark"] != studio(empty, "sounds?soundfont=Second.sf2")["sounds"][0]["mark"]


def test_a_picker_offer_cannot_change_a_starting_instrument_the_track_now_skips(empty):
    install(empty)
    ask(empty, "create_track", track="Lead", instrument=40)
    track = track_row(studio(empty))["id"]
    offer = studio(empty, "sounds")
    flute, = [s for s in offer["sounds"] if s["program"] == 73]
    pick = {"track": track, "instrument": flute["instrument"], "soundfont": offer["soundfont"], "sha256": offer["sha256"]}
    saved = ask(empty, "set_track", track="Lead", instrument_at_start=False)
    status, data, _ = request(empty, "track", pick)
    assert status == 400 and "starting instrument" in json.loads(data)["error"]["message"]
    song = studio(empty)
    assert song["revision"] == saved["revision"] and track_row(song)["program"] == 40
    assert track_row(song)["instrument_at_start"] is False
    ask(empty, "set_track", track="Lead", instrument_at_start=True)
    assert studio(empty, "track", pick)["instrument_name"] == "Flute"


def test_a_soundfont_moved_away_after_the_folder_was_seen_is_refused_as_missing(empty, monkeypatch):
    folder = install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty)
    found, moved = folder / DEFAULT, folder.parent / DEFAULT

    def seen_then_moved(ws):
        seen = soundfont_folder(ws)
        if found.exists():
            found.rename(moved)  # the person moves the file away once the folder has been looked at
        return seen

    monkeypatch.setattr(studio_server, "soundfont_folder", seen_then_moved)
    monkeypatch.setattr(engine_module, "soundfont_folder", seen_then_moved)
    for path in ("soundfonts", f"sounds?soundfont={DEFAULT}", "sounds"):
        status, data, _ = request(empty, path)
        refused = json.loads(data)["error"]
        assert (status, refused["code"], refused["where"]) == (400, "SOUNDFONT_MISSING", "soundfont"), (path, data[:300])
        assert repr(DEFAULT) in refused["message"]
        moved.rename(found)
    # the status still answers: the performance of the song as it can be played now, in which the track's soundfont is
    # missing, rather than a failed poll
    assert isinstance(studio(empty, "status")["performance"], str)
    moved.rename(found)
    playback = studio(empty)["playback"]
    assert playback["unavailable"]["code"] == "SOUNDFONT_MISSING" and playback["performance"]


def test_a_soundfont_row_and_its_content_are_of_one_state_of_the_file(empty, monkeypatch):
    folder = install(empty, general_midi=False)  # nobody said anything of a soundfont, so the listing itself reads no content
    before, after =(folder / DEFAULT).read_bytes(), soundfont_file([*SOUNDS, ("Night Kit", 8, 128)])
    listing = studio_server.soundfont_list

    def listed_then_replaced(ws, seen):
        rows = listing(ws, seen)
        if (folder / DEFAULT).read_bytes() == before:
            (folder / DEFAULT).write_bytes(after)  # the person replaces the file once its row has been read
        return rows

    monkeypatch.setattr(studio_server, "soundfont_list", listed_then_replaced)
    status, data, _ = request(empty, "soundfonts")
    refused = json.loads(data)["error"]
    assert (status, refused["code"], refused["where"]) == (400, "SOUNDFONT_CHANGED", "soundfont"), data[:300]
    row = studio(empty, "soundfonts")["soundfonts"][0]  # asked again: every field of the file as it is then
    assert (row["sha256"], row["size"], row["drum_kits"]) == (hashlib.sha256(after).hexdigest(), len(after), 2)
    assert len(after) != len(before)


def test_an_uncached_run_refuses_a_soundfont_replaced_after_the_decision(empty, monkeypatch):
    monkeypatch.setattr("bandroom.engine._RUNS", {})  # no run of this performance kept from another test
    folder = install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty)
    ws, state = empty["ws"], empty["store"].state
    played = performance(ws, state)
    (folder / DEFAULT).write_bytes(soundfont_file([("Sea Flute" if p == 73 else name, p, b) for name, p, b in SOUNDS]))
    run = finished(engine_held(ws, state, played))  # refused before the engine is started: nothing to wait on
    assert (run.performance, run.banks, run.unavailable["code"]) == (played.id, played.banks, "SOUNDFONT_CHANGED") and not run.groups


def test_each_sent_note_and_lane_value_keeps_where_it_was_written(empty):
    # Notes written out of time order with a twin, one of them past where the section is later shortened to one bar
    # (kept, not played), and a curve whose points are written out of order, two of them at one tick. Each message the
    # build sends names what was written by its section and its place in the clip, whatever is left out, sorted, copied or
    # written in another order: a note by its index in the clip's notes; a curve's value by the curve's place, the section
    # tick its value was read at, and the written point it is or moves from. None of it is in the bytes, the performance's
    # identity or what the page is given.
    install(empty)
    start(empty, 2, bpm=120)
    ask(empty, "create_track", track="Lead", instrument=40)
    note = lambda position, velocity: {"position": position, "pitch": 60, "velocity": velocity, "duration": 120}
    notes = [note("2:1:0", 37), note("1:2:0", 99), note("1:1:0", 37), note("1:2:0", 99)]
    curve = [{"controller": "expression", "points": [["1:3:0", 70], ["1:1:0", 40], ["1:3:0", 90]]}]
    write(empty, notes=notes, controllers=curve)

    def sent():
        """The build's notes by tick, each as (section id, note index), and the last expression value at each tick."""
        built = export_bytes(empty["store"].state)
        starts, expression = {}, {}
        for m in built.schedule:
            if m.data[0] & 0xF0 == 0x90:
                kind, *row = m.source
                assert kind == "note"
                starts.setdefault(m.tick, []).append(tuple(row))
            elif m.data[0] & 0xF0 == 0xB0 and m.data[1] == 11:
                expression[m.tick] = m.source
        return built, {tick: sorted(rows) for tick, rows in starts.items()}, expression

    def value(section, tick, point, by="point"):
        """A curve value's source: the expression curve, first in the clip's controllers, read at a section tick from a
        written point."""
        return ("curve", section, "controller", 11, ("controllers", 0, None), (by, tick, point, TICK_ORDER, False))

    a = empty["store"].state["structure"]["sections"]["A"]["id"]
    _, starts, expression = sent()
    assert starts == {0: [(a, 2)], Q: [(a, 1), (a, 3)], BAR: [(a, 0)]}
    # the first point is the second written, a filled step names the point it moves from, and of the two written at
    # beat 3 the last written is sent last
    assert [expression[tick] for tick in (0, Q, 2 * Q)] == [value(a, 0, 1), value(a, Q, 1, "fill"), value(a, 2 * Q, 2)]

    ask(empty, "set_structure", sections=[{"name": "A", "bars": 1}])
    ask(empty, "set_structure", sections=[{"name": "A2", "copy_of": "A"}], order=["A", "A2"])
    b = empty["store"].state["structure"]["sections"]["A2"]["id"]
    retained, starts, expression = sent()
    # the note past the shortened section is kept and not played; the others keep their written places, the copy's its own
    assert starts == {0: [(a, 2)], Q: [(a, 1), (a, 3)], BAR: [(b, 2)], BAR + Q: [(b, 1), (b, 3)]}
    assert [expression[BAR + tick] for tick in (0, Q, 2 * Q)] == [value(b, 0, 1), value(b, Q, 1, "fill"), value(b, 2 * Q, 2)]
    kept = performance(empty["ws"], empty["store"].state)

    write(empty, notes=notes[::-1], controllers=curve)
    reordered, starts, _ = sent()
    # the same notes in another written order: the same bytes and performance, each message naming its note's new place
    assert starts == {0: [(a, 1)], Q: [(a, 0), (a, 2)], BAR: [(b, 2)], BAR + Q: [(b, 1), (b, 3)]}
    played = performance(empty["ws"], empty["store"].state)
    assert reordered.data == retained.data and played.id == kept.id
    assert all("source" not in row for row in played.rows())
