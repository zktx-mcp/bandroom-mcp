"""One build for every route, and the revision each route's bytes belong to."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path

from bandroom import engine as engine_module
from bandroom.core import exports
from bandroom.engine import held as engine_held, performance
from bandroom.soundfont import soundfont_folder
from bandroom.studio import server as studio_server

from .authority_reads import at, bar, check_sound, check_unavailable, lane, performed, sound
from .authority_support import BAR, DEFAULT, SOUNDS, ask, bank, download, events, install, play, request, start, studio, studio_midi, track_row, write
from .conftest import error, new_occurrences, opened, tool


def test_a_track_giving_up_its_channel_only_shows_what_can_still_be_sent(empty):
    install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty, notes=[], controllers=[{"controller": "expression", "points": [["2:1:0", 51]]}])
    ask(empty, "set_track", track="Lead", mode_messages=[{"bar": 1, "message": "mono_on"}],
        system_exclusive=[{"bar": 1, "data": [125, 7]}])
    ask(empty, "set_structure", sections=[{"name": "A", "bars": 1}])
    for i in range(15):
        name = f"Strings {i}"
        ask(empty, "create_track", track=name, instrument=40)
        write(empty, name)
    messages = events(studio_midi(empty), "Lead")
    assert [(t, m.type) for t, m in messages if not m.is_meta] == [(0, "sysex")]
    row = track_row(studio(empty))
    assert row["channel"] is None and not row["plays"]
    assert row["exclusive_played"] == [[0, "system_exclusive"]]
    assert not row["mode_messages_played"] and not row["lanes"]


def test_all_routes_share_the_file_for_a_single_bank_without_collisions(empty):
    install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=40)
    ask(empty, "set_song_info", system_exclusive=[{"bar": 1, "message": "gm_on"}])
    ask(empty, "set_track", track="Lead", instrument_changes=[{"bar": 2, "instrument": 73}])
    made = write(empty, notes=[{"position": f"{n}:1:0", "pitch": 60 + n, "duration": 480} for n in (1, 2)])
    common = empty["ws"].common_mid.read_bytes()
    messages = events(common, "Lead")
    assert [(t, m.program) for t, m in messages if m.type == "program_change"] == [(0, 40), (BAR, 73)]
    assert [(t, m.note) for t, m in messages if m.type == "note_on"] == [(0, 61), (BAR, 62)]
    assert download(empty, "song.mid") == common
    assert studio_midi(empty) == common
    assert base64.b64decode(studio(empty, "rmidi")["midi"]) == common  # the RMIDI route: its MIDI comes with its plan
    ask(empty, "set_track", track="Lead", instrument=73)
    past = ask(empty, "export_midi", at_revision=made["revision"])
    assert past["revision"] == made["revision"] and Path(past["path"]).read_bytes() == common
    assert empty["ws"].common_mid.read_bytes() != common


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


def test_the_download_plan_and_midi_belong_to_one_read(empty, monkeypatch):
    install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=40)
    original = write(empty)
    build = exports.export_bytes

    def built_then_changed(state, **route):  # another process changes the song between the MIDI and the sounds
        monkeypatch.setattr(exports, "export_bytes", build)
        built = build(state, **route)
        with opened(empty["ws"]) as writer:
            ask(writer, "set_track", track="Lead", instrument=73)
        return built
    monkeypatch.setattr(exports, "export_bytes", built_then_changed)
    plan = studio(empty, "rmidi")
    data = base64.b64decode(plan["midi"])  # one read gives the plan and its MIDI: a second read would select 73
    # The copy described by this plan has to be selected by its own bytes.
    chosen, = [m.program for _, m in events(data, "Lead") if m.type == "program_change"]
    source, = plan["sounds"]
    assert source["preset"]["program"] == 40 and source["to_program"] == chosen
    assert plan["revision"] == original["revision"]


def test_only_sections_that_send_notes_or_automation_are_listed(empty):
    install(empty)
    ask(empty, "set_structure", sections=[{"name": name, "bars": 1} for name in ("A", "B")],
        occurrences=new_occurrences("A", "B"))
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty, notes=[])
    write(empty, section="B", notes=[], controllers=[{"controller": "expression", "points": [["1:1:0", 51]]}])
    sent = events(empty["ws"].common_mid.read_bytes(), "Lead")
    assert any(t == BAR and m.type == "control_change" and m.control == 11 and m.value == 51 for t, m in sent)
    assert ask(empty, "get_state", detail="track", track="Lead")["sections"] == ["B"]


def test_a_refused_build_leaves_writing_readable_without_reusing_the_old_performance(empty):
    install(empty)
    start(empty)
    for i in range(16):
        name = f"Part {i}"
        ask(empty, "create_track", track=name, instrument=40)
        if i == 15:
            assert play(empty)  # the preceding song really can be performed
            studio(empty)
        result = write(empty, name)
    assert result["export_warning"]["code"] == "TOO_MANY_TRACKS"
    assert error(tool(empty, "export_midi"))["code"] == "TOO_MANY_TRACKS"
    assert ask(empty, "get_state", detail="clip", track="Part 15", section="A")["clip"]["notes"]
    view = studio(empty)
    assert view["revision"] == result["revision"] and len(view["tracks"]) == 16
    check_unavailable(view)
    check_unavailable(performed(empty, 1))


def test_assigned_sound_and_source_bank_at_tick_zero_are_not_the_requested_numbers(empty):
    install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument={"program": 73, "bank": 5})
    write(empty)
    assigned = play(empty)[0]["sound"]
    assert assigned == {"program": 73, "bank": 0, "bank_lsb": 0, "name": "Air Flute", "soundfont": DEFAULT}
    assert ask(empty, "get_state", detail="track", track="Lead")["bank"] == 5
    check_sound(bar(empty, 1), assigned)


def test_an_instrument_change_is_still_held_when_reading_only_a_later_bar(empty):
    folder = install(empty)
    start(empty, 3)
    extra = "Winds.sf2"
    (folder / extra).write_bytes(bank((("Bamboo", 73, 0),)))
    ask(empty, "create_track", track="Lead", instrument=40)
    ask(empty, "set_track", track="Lead", instrument_changes=[{"bar": 2, "instrument": 73, "soundfont": extra}])
    write(empty, notes=[{"position": f"{n}:1:0", "pitch": 64, "duration": 480} for n in (1, 2, 3)])
    states = play(empty, extra={extra: 1})
    assert states[0]["sound"]["soundfont"] == DEFAULT
    assert states[BAR]["sound"]["soundfont"] == extra
    assert states[BAR]["sound"] == states[2 * BAR]["sound"]
    check_sound(bar(empty, 3), states[2 * BAR]["sound"])


def test_replacement_with_the_same_size_and_timestamp_changes_the_bank_evidence(empty):
    folder = install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=73)
    made = write(empty)
    path = folder / DEFAULT
    first = path.stat()
    listed = studio(empty, "soundfonts")["soundfonts"][0]
    before = play(empty)[0]["sound"]
    studio(empty)
    previous = hashlib.sha256(path.read_bytes()).hexdigest()
    replacement = bank(tuple(("Sea Flute" if p == 73 else name, p, b) for name, p, b in SOUNDS))
    assert len(replacement) == first.st_size
    path.write_bytes(replacement)
    os.utime(path, ns=(first.st_atime_ns, first.st_mtime_ns))
    again = studio(empty, "soundfonts")["soundfonts"][0]
    assert studio(empty, "status")["revision"] == made["revision"]
    assert previous != hashlib.sha256(replacement).hexdigest()
    after = play(empty)[0]["sound"]
    assert before != after
    assert previous in str(listed) and hashlib.sha256(replacement).hexdigest() in str(again)
    assert listed["bank_lsb"] == again["bank_lsb"] == 0
    check_sound(bar(empty, 1), after)


def test_download_copies_the_preset_assigned_across_banks_after_replacement(empty):
    folder = install(empty)
    start(empty)
    path = folder / "Wind.sf2"
    path.write_bytes(bank((("Red Flute", 73, 0),)))
    ask(empty, "create_track", track="Lead", instrument="Red Flute", soundfont=path.name)
    made = write(empty)
    original = play(empty, extra={path.name: 1})[0]["sound"]
    assert original["soundfont"] == path.name
    studio(empty, "rmidi")  # a download before replacing the bank
    path.write_bytes(bank((("Soft Bow", 40, 0),)))
    expected = play(empty, extra={path.name: 1})[0]["sound"]
    assert expected["soundfont"] == DEFAULT and expected["name"] != original["name"]
    assert ask(empty, "get_state")["revision"] == made["revision"]
    chosen, = studio(empty, "rmidi")["sounds"]
    copied = (chosen["bank"]["soundfont"], chosen["preset"]["bankMSB"], chosen["preset"]["program"])
    assert copied == (expected["soundfont"], expected["bank"], expected["program"]), (chosen, expected)
    check_sound(bar(empty, 1), expected)


def test_adding_a_bank_before_the_kit_changes_the_performance_without_an_edit(empty):
    folder = install(empty)
    start(empty)
    kit = "Second.sf2"
    (folder / kit).write_bytes(bank((("Guest Kit", 0, 128),)))
    ask(empty, "create_track", track="Kit", instrument="drums", soundfont=kit)
    made = write(empty, "Kit", notes=[{"position": "1:2:0", "pitch": 38, "duration": 120}],
                 parameters=[{"nrpn": [24, 38], "points": [["1:1:0", 66]]}])
    observed = []
    for lsb in (1, 2):
        if lsb == 2:
            (folder / "Other.sf2").write_bytes(bank((("Other", 10, 0),)))
        listing = studio(empty, "soundfonts")["soundfonts"]
        assert next(f["bank_lsb"] for f in listing if f["soundfont"] == kit) == lsb
        assert studio(empty, "status")["revision"] == made["revision"]
        expected = play(empty, channel=9, extra={kit: lsb})[0]
        assert expected["sound"]["soundfont"] == kit and expected["sound"]["bank_lsb"] == lsb
        pitch = expected["drums"]["38"]["pitch"]
        observed.append(pitch)
        # held from the start and never changed: the performed read gives it; the studio draws only what changes
        assert at(lane(bar(empty, 1), "drum 38 pitchCoarse", "Kit"), 0) == pitch
    assert observed[0] != observed[1]


def test_the_listing_the_offer_and_the_performance_name_one_bank_for_one_content(empty):
    folder = install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty)
    listed = next(f for f in studio(empty, "soundfonts")["soundfonts"] if f["soundfont"] == DEFAULT)
    offered = studio(empty, f"sounds?soundfont={DEFAULT}")
    assert offered["sha256"] == hashlib.sha256((folder / DEFAULT).read_bytes()).hexdigest() == listed["sha256"]
    assert offered["bank_id"] == listed["bank_id"] == sound(bar(empty, 1))["bank_id"]
    # the studio marks the sound the track plays as the picker marks the sound it offers; the AI's read has no mark
    playing = track_row(studio(empty))["sounds"][0][1]
    assert playing["mark"] == next(s["mark"] for s in offered["sounds"] if s["name"] == playing["name"] == "Air Flute")
    assert "mark" not in sound(bar(empty, 1))
    (folder / DEFAULT).write_bytes(bank(tuple(("Sea Flute" if p == 73 else name, p, b) for name, p, b in SOUNDS)))
    assert sound(bar(empty, 1))["bank_id"] != offered["bank_id"]  # the list shown is of content that no longer plays


def test_a_soundfont_moved_away_after_the_folder_was_seen_is_refused_as_missing(empty, monkeypatch):
    folder = install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty)
    found, moved = folder / DEFAULT, empty["ws"].root / DEFAULT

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
    assert studio(empty, "status")["performance"] is None  # no performance, rather than a failed poll
    moved.rename(found)
    assert studio(empty)["playback"]["unavailable"]["code"] == "SOUNDFONT_MISSING"


def test_a_soundfont_row_and_its_content_are_of_one_state_of_the_file(empty, monkeypatch):
    folder = install(empty)
    before, after = (folder / DEFAULT).read_bytes(), bank((*SOUNDS, ("Night Kit", 8, 128)))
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
    (folder / DEFAULT).write_bytes(bank(tuple(("Sea Flute" if p == 73 else name, p, b) for name, p, b in SOUNDS)))
    run = engine_held(ws, state, played)
    assert (run.performance, run.banks, run.unavailable["code"]) == (played.id, played.banks, "SOUNDFONT_CHANGED") and not run.ticks
