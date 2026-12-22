"""One build for every route, and the revision each route's bytes belong to."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
from pathlib import Path
from unittest.mock import Mock

from bandroom import engine as engine_module
from bandroom.core import rmidi
from bandroom.engine import held as engine_held, performance
from bandroom.export.smf import export_bytes
from bandroom.export.system_exclusive import gs_data
from bandroom.soundfont import soundfont_folder
from bandroom.studio import server as studio_server

from .authority_reads import at, bar, bar_rows, check_sound, check_unavailable, lane, performed, sound
from .authority_support import BAR, DEFAULT, SOUNDS, Q, ask, bank, chunks, download, events, install, play, request, start, studio, studio_midi, track_row, unpack_rmidi, write
from .conftest import chunk, error, new_occurrences, opened, tool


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
    latest = ask(empty, "export_midi")
    assert (latest["path"], latest["revision"]) == (str(empty["ws"].common_mid), made["revision"])
    common = empty["ws"].common_mid.read_bytes()
    messages = events(common, "Lead")
    assert [(t, m.program) for t, m in messages if m.type == "program_change"] == [(0, 40), (BAR, 73)]
    assert [(t, m.note) for t, m in messages if m.type == "note_on"] == [(0, 61), (BAR, 62)]
    assert download(empty, "song.mid") == common
    assert studio_midi(empty) == common
    midi, headers, _ = unpack_rmidi(studio(empty, "rmidi"))
    assert midi == common and {headers[40, 0], headers[73, 0]} == {"Solo Bow", "Air Flute"}
    ask(empty, "set_track", track="Lead", instrument=73)
    past = ask(empty, "export_midi", at_revision=made["revision"])
    assert past["revision"] == made["revision"] and Path(past["path"]).read_bytes() == common
    assert download(empty, "song.mid") != common  # the song moved on
    assert empty["ws"].common_mid.read_bytes() == common  # and the file stays as exported until asked again


def test_only_the_download_checks_setup_and_silent_changes(empty, monkeypatch):
    folder = install(empty)
    path = folder / "Second.sf2"
    path.write_bytes(bank((("Second", 40, 0),)))
    ask(empty, "create_track", track="First", instrument=40)
    ask(empty, "create_track", track="Other", instrument=40, soundfont=path.name)
    before = download(empty, "song.mid")
    observe = Mock(wraps=rmidi.performance)
    monkeypatch.setattr(rmidi, "performance", observe)
    song = ask(empty, "get_state", detail="song")
    assert song["bar_count"] == 0 and "rmidi" not in song
    observe.assert_not_called()
    assert error(tool(empty, "get_state", {"detail": "performed", "bars": "1"}))
    file = studio(empty, "rmidi")
    midi, headers, _ = unpack_rmidi(file)
    observe.assert_called_once()
    assert file["revision"] == song["revision"] and file["performance"]
    move, = file["moves"]
    assert (move["track"], move["tick"], move["from"]["bank"], move["to"]["bank"]) == ("Other", 0, 0, 1)
    assert headers[40, 0] == "Solo Bow" and headers[40, 1] == "Second"
    assert max(t for t, _ in events(midi)) == 0 and download(empty, "song.mid") == before
    start(empty)
    ask(empty, "set_track", track="First", instrument_changes=[{"bar": 2, "instrument": 40, "soundfont": path.name}])
    moves = studio(empty, "rmidi")["moves"]
    assert [m["tick"] for m in moves] == [0, BAR]
    before = download(empty, "song.mid")
    path.unlink()
    song = ask(empty, "get_state", detail="song")
    status, data, _ = request(empty, "rmidi")
    assert song["bar_count"] == 2 and "rmidi" not in song
    assert status == 400 and json.loads(data)["error"]["code"] == "SOUNDFONT_MISSING"
    assert download(empty, "song.mid") == before


def test_the_download_keeps_the_source_low_bytes_and_does_not_trim_silent_zones(empty):
    folder = install(empty, generators=None)
    path = folder / DEFAULT
    source = path.read_bytes()
    (_, file), = chunks(source)
    lists = {block[:4]: block[4:] for kind, block in chunks(file[4:]) if kind == b"LIST"}
    high = dict(chunks(lists[b"sdta"]))[b"smpl"]
    # Set low bytes in a negative and a positive point of the technical fixture.
    points = len(high) // 2
    low = bytearray(points + points % 2)
    low[3], low[97] = 91, 255
    lists[b"sdta"] = chunk(b"smpl", high) + chunk(b"sm24", bytes(low))
    lists[b"INFO"] = b"".join(chunk(k, v) for k, v in chunks(lists[b"INFO"]) if k != b"DMOD")
    path.write_bytes(chunk(b"RIFF", b"sfbk" + b"".join(chunk(b"LIST", name + block) for name, block in lists.items())))
    ask(empty, "create_track", track="Lead", instrument={"program": 40, "bank_lsb": 7})
    midi, headers, blocks = unpack_rmidi(studio(empty, "rmidi"))
    assert headers[40, 0] == "Solo Bow" and midi == download(empty, "song.mid")
    assert blocks[b"sdta"] == {b"smpl": high, b"sm24": bytes(low)}
    assert blocks[b"pdta"][b"shdr"] == dict(chunks(lists[b"pdta"]))[b"shdr"]
    assert b"DMOD" not in blocks[b"INFO"]
    # A second source uses a different list. Standard defaults remain on the
    # first instrument, while the second needs explicit overrides.
    extra = folder / "Other.sf2"
    extra.write_bytes(bank((("Other", 73, 0),), generators=None))
    ask(empty, "create_track", track="Other", instrument=73, soundfont=extra.name)
    _, _, mixed = unpack_rmidi(studio(empty, "rmidi"))
    assert b"DMOD" not in mixed[b"INFO"]
    # Walk actual bag boundaries. A reader can hide an empty global by ignoring it.
    pdta = mixed[b"pdta"]
    for header, size, offset, bag in ((b"phdr", 38, 24, b"pbag"), (b"inst", 22, 20, b"ibag")):
        indices = [struct.unpack_from("<H", pdta[header], i + offset)[0] for i in range(0, len(pdta[header]), size)]
        bags = list(struct.iter_unpack("<HH", pdta[bag]))
        assert indices[0] == 0 and indices[-1] == len(bags) - 1
        assert all(a < b for a, b in zip(indices, indices[1:]))
        assert all(g <= h and m <= n and (g, m) != (h, n) for (g, m), (h, n) in zip(bags, bags[1:]))
        if bag == b"ibag":
            # The second source needs global overrides but no global generators.
            assert any(bags[i][0] == bags[i + 1][0] and bags[i][1] < bags[i + 1][1] for i in indices[:-1])
    # SF2 §§8.4.2 and 8.4.3: note velocity to cutoff, pressure to vibrato.
    mods = set(struct.iter_unpack("<HHhHH", mixed[b"pdta"][b"imod"][:-10]))
    assert {(0x102, 8, 0, 0, 0), (13, 6, 0, 0, 0)} <= mods


def test_fixed_tone_numbers_keep_the_later_same_tick_selection(empty):
    folder = install(empty)
    path = folder / "Wind.sf2"
    path.write_bytes(bank((("B73", 73, 0),)))
    start(empty)
    ask(empty, "create_track", track="First", instrument=40)
    ask(empty, "create_track", track="Other", instrument=73, soundfont=path.name)
    # The second track addresses the first part after the first track sent its setup. The raw
    # Tone Number needs the first bank's 73, despite there being no such written use.
    tone = gs_data((0x40, 0x11, 0), [0, 73])
    ask(empty, "set_track", track="Other", system_exclusive=[{"bar": 1, "data": tone}])
    midi, headers, _ = unpack_rmidi(studio(empty, "rmidi"))
    assert {headers[40, 0], headers[73, 0], headers[73, 1]} == {"Solo Bow", "Air Flute", "B73"}
    assert [tuple(m.data) for _, m in events(midi, "Other") if m.type == "sysex"] == [tuple(tone)]


def test_both_fixed_kit_requests_remain_fixed(empty):
    folder = install(empty, (*SOUNDS, ("Room A", 8, 128)))
    path = folder / "Second.sf2"
    path.write_bytes(bank((("Kit B", 0, 128), ("Room B", 8, 128))))
    start(empty)
    ask(empty, "create_track", track="First", instrument="drums")
    ask(empty, "create_track", track="Other", instrument="drums", soundfont=path.name)
    # At bar two each GS part has its own binding, which cannot travel with the two raw messages.
    raw = [gs_data((0x40, block, 0), [0, 8]) for block in (0x10, 0x11)]
    ask(empty, "set_song_info", system_exclusive=[{"bar": 2, "data": data} for data in raw])
    original = download(empty, "song.mid")
    assert [tuple(m.data) for t, m in events(original) if t == BAR and m.type == "sysex"] == list(map(tuple, raw))
    status, body, _ = request(empty, "rmidi")
    assert status == 400
    refused = json.loads(body)["error"]
    assert refused["code"] == "RMIDI_CONFLICT" and "program 8" in refused["message"]
    assert {(s["sound"], s["tick"], s["from"]["program"]) for s in refused["affected"]} == {
        ("Room A", BAR, 8), ("Room B", BAR, 8)}
    assert all("fixed system exclusive" in s["cause"] for s in refused["affected"])
    assert download(empty, "song.mid") == original


def test_a_program_move_must_preserve_the_received_key_under_tuning(empty):
    folder = install(empty, (*SOUNDS, ("Room A", 8, 128)))
    path = folder / "Second.sf2"
    path.write_bytes(bank((("Room B", 8, 128),)))
    start(empty)
    for name, extra in (("First", {}), ("Other", {"soundfont": path.name})):
        ask(empty, "create_track", track=name, instrument={"drums": True, "program": 8}, **extra)
        write(empty, name, notes=[{"position": "1:1:0", "pitch": 42, "duration": 60}])
    # Only program 1 would turn received key 42 into key 43.
    tuning = [127, 127, 8, 2, 1, 1, 42, 43, 0, 0]
    ask(empty, "set_song_info", system_exclusive=[{"bar": 1, "data": tuning}])
    file = studio(empty, "rmidi")
    midi, headers, _ = unpack_rmidi(file)
    move, = file["moves"]
    assert move["to"]["program"] == 2 and headers[2, 128] == move["sound"]
    assert any(list(m.data) == tuning for _, m in events(midi) if m.type == "sysex")


def test_a_bank_move_must_not_change_the_assignable_controller(empty):
    folder = install(empty)
    path = folder / "Other.sf2"
    path.write_bytes(bank((("Other", 40, 0),)))
    start(empty)
    ask(empty, "create_track", track="First", instrument=40)
    ask(empty, "create_track", track="Other", instrument=40, soundfont=path.name)
    ask(empty, "set_track", track="Other", gs={"cc1_controller": 0, "cc1_to_amplitude": -64})
    write(empty, "Other")
    file = studio(empty, "rmidi")
    midi, headers, _ = unpack_rmidi(file)
    move, = file["moves"]
    assert move["track"] == "First" and headers[40, 0] == "Other"
    assert [m.value for _, m in events(midi, "Other") if m.type == "control_change" and m.control == 0] == [0]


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


def test_the_download_bank_and_midi_belong_to_one_read(empty, monkeypatch):
    install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=40)
    original = write(empty)
    decide = rmidi.performance

    def decided_then_changed(ws, state):
        # Another writer acts between choosing the source performance and opening the banks.
        monkeypatch.setattr(rmidi, "performance", decide)
        played = decide(ws, state)
        with opened(empty["ws"]) as writer:
            ask(writer, "set_track", track="Lead", instrument=73)
        return played
    monkeypatch.setattr(rmidi, "performance", decided_then_changed)
    result = studio(empty, "rmidi")
    data, headers, _ = unpack_rmidi(result)
    chosen, = [m.program for _, m in events(data, "Lead") if m.type == "program_change"]
    assert chosen == 40 and headers[chosen, 0] == "Solo Bow"
    assert result["revision"] == original["revision"] < empty["store"].state["revision"]


def test_only_sections_that_send_notes_or_automation_are_listed(empty):
    install(empty)
    ask(empty, "set_structure", sections=[{"name": name, "bars": 1} for name in ("A", "B")],
        occurrences=new_occurrences("A", "B"))
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty, notes=[])
    write(empty, section="B", notes=[], controllers=[{"controller": "expression", "points": [["1:1:0", 51]]}])
    sent = events(download(empty, "song.mid"), "Lead")
    assert any(t == BAR and m.type == "control_change" and m.control == 11 and m.value == 51 for t, m in sent)
    assert ask(empty, "get_state", detail="track", track="Lead")["sections"] == ["B"]


def test_a_refused_build_leaves_writing_readable_without_reusing_the_old_performance(empty):
    install(empty)
    start(empty)
    for i in range(16):
        name = f"Part {i}"
        ask(empty, "create_track", track=name, instrument=40)
        if i == 0:  # what a track sends besides notes
            ask(empty, "set_track", track=name, mode_messages=[{"bar": 1, "message": "mono_on"}], system_exclusive=[{"bar": 1, "data": [125, 7]}])
        if i == 15:
            assert play(empty)  # the preceding song really can be performed
            sent = track_row(studio(empty), "Part 0")
            assert (sent["exclusive_played"], sent["mode_messages_played"]) == ([[0, "system_exclusive"]], [[0, ["mono_on"]]])
        result = write(empty, name)
    assert "export_warning" not in result
    assert error(tool(empty, "export_midi"))["code"] == "TOO_MANY_TRACKS" and not empty["ws"].common_mid.exists()
    assert ask(empty, "get_state", detail="clip", track="Part 15", section="A")["clip"]["notes"]
    view = studio(empty)
    assert view["revision"] == result["revision"] and len(view["tracks"]) == 16
    assert view["sending_error"]["code"] == "TOO_MANY_TRACKS"
    # a song that cannot be sent sends nothing: no track is shown sending its exclusive or mode messages
    assert [(row["exclusive_played"], row["mode_messages_played"]) for row in view["tracks"]] == [([], [])] * 16
    check_unavailable(view)
    read = performed(empty, 1)
    check_unavailable(read)
    # the bar asked for, and the refusal that stopped the build as the reason
    assert list(bar_rows(read)) == [1] and read["held_unavailable"]["code"] == view["sending_error"]["code"] == "TOO_MANY_TRACKS"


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
    states = play(empty)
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
    assert listed["bank_id"] != again["bank_id"]  # the bank is known by its content
    check_sound(bar(empty, 1), after)


def test_download_copies_the_preset_assigned_across_banks_after_replacement(empty):
    folder = install(empty)
    start(empty)
    path = folder / "Wind.sf2"
    path.write_bytes(bank((("Red Flute", 73, 0),)))
    ask(empty, "create_track", track="Lead", instrument="Red Flute", soundfont=path.name)
    made = write(empty)
    original = play(empty)[0]["sound"]
    assert original["soundfont"] == path.name
    _, before, _ = unpack_rmidi(studio(empty, "rmidi"))
    assert before[73, 0] == "Red Flute"
    path.write_bytes(bank((("Soft Bow", 40, 0),)))
    expected = play(empty)[0]["sound"]
    assert expected["soundfont"] == DEFAULT and expected["name"] != original["name"]
    assert ask(empty, "get_state")["revision"] == made["revision"]
    _, after, _ = unpack_rmidi(studio(empty, "rmidi"))
    assert after[expected["program"], expected["bank"]] == expected["name"]
    check_sound(bar(empty, 1), expected)


def test_applying_an_offer_reads_the_current_file_by_path_and_numbers(empty):
    folder = install(empty)
    path = folder / "Second.sf2"
    path.write_bytes(bank((("Before", 40, 0),)))
    ask(empty, "create_track", track="Lead", instrument=73)
    track = track_row(studio(empty))["id"]
    offer = studio(empty, "sounds?soundfont=Second.sf2")
    chosen, = offer["sounds"]
    path.write_bytes(bank((("After", 40, 0),)))
    result = studio(empty, "track", {"track": track, "instrument": chosen["instrument"], "soundfont": offer["soundfont"]})
    assert result["instrument_name"] == "After"
    assert ask(empty, "get_state", detail="track", track="Lead")["instrument"] == result["instrument"]
    assert chosen["mark"] != studio(empty, "sounds?soundfont=Second.sf2")["sounds"][0]["mark"]


def test_adding_a_bank_before_the_kit_leaves_the_performance_as_it_was(empty):
    folder = install(empty)
    start(empty)
    kit = "Second.sf2"
    (folder / kit).write_bytes(bank((("Guest Kit", 0, 128),)))
    ask(empty, "create_track", track="Kit", instrument="drums", soundfont=kit)
    made = write(empty, "Kit", notes=[{"position": "1:2:0", "pitch": 38, "duration": 120}],
                 parameters=[{"nrpn": [24, 38], "points": [["1:1:0", 66]]}])
    observed = []
    for added in (False, True):
        if added:  # a soundfont no track names, before the kit's in the folder's order
            (folder / "Other.sf2").write_bytes(bank((("Other", 10, 0),)))
        assert studio(empty, "status")["revision"] == made["revision"]
        expected = play(empty, channel=9)[0]
        assert expected["sound"]["soundfont"] == kit and expected["sound"]["name"] == "Guest Kit"
        pitch = expected["drums"]["38"]["pitch"]
        # held from the start and never changed: the performed read gives it; the studio draws only what changes
        assert at(lane(bar(empty, 1), "drum 38 pitchCoarse", "Kit"), 0) == pitch
        observed.append((studio(empty, "status")["performance"], expected))
    assert observed[0] == observed[1]  # the bank a use names is known by its content, not by its place in the folder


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
    receiving, = track_row(studio(empty))["sounds"][0][1]  # the one part that receives the track's channel
    playing = receiving["sound"]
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
    assert (run.performance, run.banks, run.unavailable["code"]) == (played.id, played.banks, "SOUNDFONT_CHANGED") and not run.groups


def test_each_sent_note_and_lane_value_keeps_where_it_was_written(empty):
    # Notes written out of time order with a twin, one of them past where the section is later shortened to one
    # repeated bar (kept, not played), and a curve whose points are written out of order, two of them at one tick. Each
    # message the build sends names what was written by its place in the clip, whatever is left out, sorted, repeated or
    # written in another order: a note by its index in the clip's notes and its pass; a curve's value by the curve's
    # place, the pass and the section tick its value was read at, and the written point it is or moves from. None of it
    # is in the bytes, the performance's identity or what the page is given.
    install(empty)
    start(empty, 2, bpm=120)
    ask(empty, "create_track", track="Lead", instrument=40)
    note = lambda position, velocity: {"position": position, "pitch": 60, "velocity": velocity, "duration": 120}
    notes = [note("2:1:0", 37), note("1:2:0", 99), note("1:1:0", 37), note("1:2:0", 99)]
    curve = [{"controller": "expression", "points": [["1:3:0", 70], ["1:1:0", 40], ["1:3:0", 90]]}]
    write(empty, notes=notes, controllers=curve)

    def sent():
        """The build's notes by tick, each as (occurrence, pass, note index), and its expression values by tick."""
        built = export_bytes(empty["store"].state)
        starts, expression = {}, {}
        for m in built.schedule:
            if m.data[0] & 0xF0 == 0x90:
                kind, *row = m.source
                assert kind == "note"
                starts.setdefault(m.tick, []).append(tuple(row))
            elif m.data[0] & 0xF0 == 0xB0 and m.data[1] == 11:
                expression[m.tick] = m.source
        (occurrence, _, _), = starts[0]
        return built, occurrence, {tick: sorted(rows) for tick, rows in starts.items()}, expression

    def value(occurrence, pass_, tick, point, by="point"):
        """A curve value's source: the expression curve, first in the clip's controllers, read on a pass at a section
        tick from a written point."""
        return ("curve", occurrence, "controller", 11, ("controllers", 0, None), (by, pass_, tick, point))

    _, o, starts, expression = sent()
    assert starts == {0: [(o, 1, 2)], Q: [(o, 1, 1), (o, 1, 3)], BAR: [(o, 1, 0)]}
    # the first point is the second written, a filled step names the point it moves from, and of the two written at
    # beat 3 the last written is sent
    assert [expression[tick] for tick in (0, Q, 2 * Q)] == [value(o, 1, 0, 1), value(o, 1, Q, 1, "fill"), value(o, 1, 2 * Q, 2)]

    ask(empty, "set_structure", sections=[{"name": "A", "bars": 1, "bpm": 120}],
        occurrence_settings=[{"occurrence": {"last": "A"}, "repeat_bars": {"from_bar": 1, "to_bar": 1, "count": 2}}])
    retained, o, starts, expression = sent()
    # the note past the shortened section is kept and not played; the others keep their written places on both passes
    assert starts == {0: [(o, 1, 2)], Q: [(o, 1, 1), (o, 1, 3)], BAR: [(o, 2, 2)], BAR + Q: [(o, 2, 1), (o, 2, 3)]}
    # the second pass reads the same section ticks again: the same written points, at their section ticks, on pass 2
    assert [expression[BAR + tick] for tick in (0, Q, 2 * Q)] == [value(o, 2, 0, 1), value(o, 2, Q, 1, "fill"), value(o, 2, 2 * Q, 2)]
    kept = performance(empty["ws"], empty["store"].state)

    write(empty, notes=notes[::-1], controllers=curve)
    reordered, o, starts, _ = sent()
    # the same notes in another written order: the same bytes and performance, each message naming its note's new place
    assert starts == {0: [(o, 1, 1)], Q: [(o, 1, 0), (o, 1, 2)], BAR: [(o, 2, 1)], BAR + Q: [(o, 2, 0), (o, 2, 2)]}
    played = performance(empty["ws"], empty["store"].state)
    assert reordered.data == retained.data and played.id == kept.id
    assert all("source" not in row for row in played.rows())
