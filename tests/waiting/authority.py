"""What the synthesizer engine held, the RMIDI file and the studio's playback, checked against the independent player
(``tests/authority_engine.mjs``) and independent MIDI and RIFF readers: the authority checks that wait on the engine's
run. Those that wait on nothing are the pytest tests of ``tests/test_authority_*.py``."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
from pathlib import Path
from unittest.mock import Mock, patch

from bandroom.core import rmidi
from bandroom.engine import held as engine_held, performance
from bandroom.export.system_exclusive import gs_data

from ..authority_reads import at, bar, bar_rows, check_sound, held, lane, sound
from ..authority_support import chunks, events, lists_without_dmod, soundfont_of, track_row, unpack_rmidi
from ..midi_view import song_bytes
from ..support import chunk, finished, opened, smf
from .harness import (
    BAR, DEFAULT, SOUNDS, Q, ask, bank, download, engine, install, performed, play, project, refusal, request, rmidi_file, start, studio, studio_midi,
    write,
)


def _file(path) -> Path:
    """A path of the project as this computer's file."""
    return Path(str(path))


# --- the engine (tests/test_authority_engine.py) ---------------------------------------------------------------------


async def check_a_curve_without_notes_still_has_distinct_ticks_in_one_audio_block():
    async with project() as empty:
        await install(empty)
        await start(empty, 3, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty, notes=[], controllers=[{"controller": "expression", "shape": "step", "points": [
            ["1:1:0", 40], ["2:1:0", 100], ["2:1:1", 20], ["3:1:0", 105],
        ]}])
        states = await play(empty)
        # At 48 kHz and 120 BPM these ticks are 50 frames apart.
        assert [states[t]["cc"][11] for t in (0, BAR, BAR + 1)] == [40, 100, 20]
        assert states[2 * BAR]["cc"][11] == 105
        for reader in (studio, lambda s: bar(s, 2)):
            view = await reader(empty)
            line = lane(view, "expression")
            for tick in (BAR, BAR + 1):
                assert at(line, tick) == states[tick]["cc"][11]
        assert at(lane(await bar(empty, 3), "expression"), 2 * BAR) == states[2 * BAR]["cc"][11]


async def check_the_pedal_lift_and_the_silent_last_bar_are_observed():
    async with project() as empty:
        await install(empty)
        await ask(empty, "set_structure", sections=[{"name": "A", "bars": 3}, {"name": "B", "bars": 1}], order=["A", "B"])
        await ask(empty, "create_track", track="Lead", instrument=0)
        await write(empty, notes=[{"position": "3:1:0", "pitch": 60, "duration": "1n"}], controllers=[{"controller": "sustain", "points": [["3:1:0", 127]]}])
        await write(empty, section="B", notes=[], controllers=[{"controller": "sustain", "points": [["1:1:0", 0]]}])
        end = 3 * BAR  # the last note ends here and its pedal is lifted; bar 4 is the song's too, and silent
        sent = events(song_bytes(empty), "Lead")
        assert any(t == end and m.type == "control_change" and m.control == 64 and m.value == 0 for t, m in sent)
        states = await play(empty)
        # every message at the pedal's tick is held there, and the song goes on to its End of Track
        assert max(states) == 4 * BAR and states[end]["cc"][64] == 0
        for reader in ("studio", "performed"):
            view = await studio(empty) if reader == "studio" else await bar(empty, 4)
            assert at(lane(view, "sustain"), end) == states[end]["cc"][64], reader


async def check_pressure_bend_pedal_reset_and_system_reads_are_what_the_engine_held():
    async with project() as empty:
        await install(empty)
        await start(empty, 3, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=0)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":2, "message": "gm_on"}])
        await ask(empty, "set_track", track="Lead", mode_messages=[{"section": "A", "bar":3, "message": "reset_all_controllers"}])
        await write(empty, notes=[{"position": f"{n}:1:0", "pitch": 60, "duration": "2n"} for n in (1, 2, 3)],
                    pressure=[{"shape": "step", "points": [["1:1:0", 30], ["1:3:0", 90]]}],
                    bend=[{"shape": "step", "points": [["1:1:0", 0], ["2:1:0", 1.5]]}],
                    controllers=[{"controller": "sustain", "shape": "step", "points": [["1:1:0", 127], ["1:3:0", 0], ["2:1:0", 127]]}])
        states = await play(empty)
        ticks = sorted(states)
        view = await studio(empty)
        bend = [(t, round((states[t]["pitch_wheel"] - 8192) / 8192 * states[t]["bend_range"], 3)) for t in ticks]
        for name, expected in (("pressure", [(t, states[t]["pressure"]) for t in ticks]), ("bend", bend),
                               ("sustain", [(t, states[t]["cc"][64]) for t in ticks])):
            line = lane(view, name)
            assert [at(line, t) for t in ticks] == [value for _, value in expected], name
        assert {at(lane(view, "pressure"), t) for t in (0, 2 * Q)} == {30, 90}  # the reads move where the curve moves
        assert at(lane(view, "bend"), 2 * BAR - 1) == 1.5 and at(lane(view, "bend"), 2 * BAR) == 0  # the reset returns it to rest
        assert at(lane(view, "sustain"), 2 * BAR - 1) == 127 and at(lane(view, "sustain"), 2 * BAR) == 0  # the reset lifts the pedal
        assert all(at(view["systems"], t) == states[t]["system"] for t in ticks)
        assert [system for _, system in view["systems"]] == ["gs", "gm"]  # the engine starts in GS; the message moves it
        assert (await bar(empty, 2))["synthesizer"]["system"] == states[BAR]["system"] == "gm"


async def check_the_studio_shows_every_held_value_the_performed_read_gives():
    # A drum's level set once and held all song, beside an expression that moves, and the master volume lowered in bar 3:
    # the studio and the performed read show one set of values, of the track and of the song, each as a lane; one that
    # never changes has its one point.
    async with project() as empty:
        await install(empty)
        await start(empty, 3, bpm=120)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":3, "data": [127, 127, 4, 1, 0, 64]}])  # master volume
        await ask(empty, "create_track", track="Drums", instrument="drums")
        await write(empty, track="Drums", notes=[{"position": f"{n}:1:0", "pitch": 42, "duration": "8n"} for n in (1, 2, 3)],
                    parameters=[{"nrpn": [26, 42], "points": [["1:1:0", 90]]}],
                    controllers=[{"controller": "expression", "shape": "step", "points": [["1:1:0", 100], ["2:1:0", 60]]}])
        view = await studio(empty)
        lanes = {c["name"]: c["points"] for c in track_row(view, "Drums")["lanes"]}
        assert lanes["drum 42 level"] == [[0, 90]] and len(lanes["expression"]) == 2
        first = await bar(empty, 1)  # the first bar read gives every value
        part, = first["tracks"]["Drums"]["parts"].values()  # of the one part that receives the track's channel
        assert lanes.keys() == part.keys() - {"sound"}
        song = {c["name"]: c["points"] for c in view["synthesizer"]["lanes"]}
        assert len(song["master volume"]) == 2 and len(song["gsReverb level"]) == 1
        assert song.keys() == first["synthesizer"].keys()


# --- the routes (tests/test_authority_routes.py) ---------------------------------------------------------------------


async def check_a_track_whose_clip_no_longer_plays_keeps_its_channel_and_all_it_places_on_the_song():
    async with project() as empty:
        await install(empty)
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty, notes=[], controllers=[{"controller": "expression", "points": [["2:1:0", 51]]}])
        await ask(empty, "set_track", track="Lead", mode_messages=[{"section": "A", "bar":1, "message": "mono_on"}],
                  system_exclusive=[{"section": "A", "bar":1, "data": [125, 7]}])
        await ask(empty, "set_structure", sections=[{"name": "A", "bars": 1}])
        for i in range(15):
            name = f"Strings {i}"
            await ask(empty, "create_track", track=name, instrument=40)
            await write(empty, name)
        messages = [(t, m) for t, m in events(await studio_midi(empty), "Lead") if not m.is_meta]
        assert {(t, m.type) for t, m in messages} == {(0, "sysex"), (0, "control_change"), (0, "program_change")}
        assert {m.channel for _, m in messages if m.type != "sysex"} == {0} and not [m for _, m in messages if m.type == "control_change" and m.control == 11]
        view = await studio(empty)
        row = track_row(view)
        assert (row["port"], row["channel"], row["plays"]) == (1, 1, False)
        assert (row["exclusive_played"], row["mode_messages_played"]) == ([[0, "system_exclusive"]], [[0, ["mono_on"]]])
        # the last of the others is past the first port's channels: none of them took the track's
        assert (track_row(view, "Strings 14")["port"], track_row(view, "Strings 14")["channel"]) == (2, 1)


async def check_all_routes_share_the_file_for_a_single_bank_without_collisions():
    async with project() as empty:
        await install(empty)
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument=40)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": "gm_on"}])
        await ask(empty, "set_track", track="Lead", instrument_changes=[{"section": "A", "bar":2, "instrument": 73}])
        made = await write(empty, notes=[{"position": f"{n}:1:0", "pitch": 60 + n, "duration": 480} for n in (1, 2)])
        latest = await ask(empty, "export_midi")
        assert (latest["path"], latest["revision"]) == (str(empty["ws"].exports_dir / "song.mid"), made["revision"])
        common = _file(empty["ws"].exports_dir / "song.mid").read_bytes()
        messages = events(common, "Lead")
        assert [(t, m.program) for t, m in messages if m.type == "program_change"] == [(0, 40), (BAR, 73)]
        assert [(t, m.note) for t, m in messages if m.type == "note_on"] == [(0, 61), (BAR, 62)]
        assert await download(empty, "song.mid") == common
        assert await studio_midi(empty) == common
        _, file = await rmidi_file(empty)
        midi, headers, _ = unpack_rmidi(file)
        assert midi == common and {headers[40, 0], headers[73, 0]} == {"Solo Bow", "Air Flute"}
        await ask(empty, "set_track", track="Lead", instrument=73)
        past = await ask(empty, "export_midi", at_revision=made["revision"])
        assert past["revision"] == made["revision"] and Path(past["path"]).read_bytes() == common
        assert await download(empty, "song.mid") != common  # the song moved on
        assert _file(empty["ws"].exports_dir / "song.mid").read_bytes() == common  # and the file stays as exported until asked again


async def check_only_the_download_checks_setup_and_silent_changes():
    async with project() as empty:
        folder = await install(empty)
        path = folder / "二.sf2"
        path.write_bytes(await bank((("Second", 40, 0),)))
        title = "Test\nうた"  # what is said of the file ends at its line's end, whatever the names in it hold
        await ask(empty, "set_song_info", title=title)
        await ask(empty, "create_track", track="First", instrument=40)
        await ask(empty, "create_track", track="ピアノ", instrument=40, soundfont=path.name)
        before = await download(empty, "song.mid")
        observe = Mock(wraps=rmidi.performance)
        with patch.object(rmidi, "performance", observe):
            song = await ask(empty, "get_state", detail="song")
            assert song["bar_count"] == 0 and "rmidi" not in song
            observe.assert_not_called()
            assert await refusal(empty, "get_state", detail="performed", bars="1")
            said, file = await rmidi_file(empty)
            midi, headers, _ = unpack_rmidi(file)
            observe.assert_called_once()
            assert said["revision"] == song["revision"] and said["performance"] and said["title"] == title
            move, = said["moves"]
            assert (move["track"], move["soundfont"]) == ("ピアノ", path.name)
            assert (move["tick"], move["from"]["bank"], move["to"]["bank"]) == (0, 0, 1)
            assert headers[40, 0] == "Solo Bow" and headers[40, 1] == "Second"
            assert max(t for t, _ in events(midi)) == 0 and await download(empty, "song.mid") == before
            await start(empty)
            await ask(empty, "set_track", track="First", instrument_changes=[{"section": "A", "bar":2, "instrument": 40, "soundfont": path.name}])
            said, _ = await rmidi_file(empty)
            assert [m["tick"] for m in said["moves"]] == [0, BAR]
            before = await download(empty, "song.mid")
            path.unlink()
            song = await ask(empty, "get_state", detail="song")
            status, data, _ = await request(empty, "rmidi")
            assert song["bar_count"] == 2 and "rmidi" not in song
            assert status == 400 and json.loads(data)["error"]["code"] == "SOUNDFONT_MISSING"
            assert await download(empty, "song.mid") == before


async def check_the_download_keeps_the_source_low_bytes_and_does_not_trim_silent_zones():
    async with project() as empty:
        folder = await install(empty, generators=None)
        path = folder / DEFAULT
        lists = lists_without_dmod(path.read_bytes())
        high = dict(chunks(lists[b"sdta"]))[b"smpl"]
        # Set low bytes in a negative and a positive point of the technical fixture.
        points = len(high) // 2
        low = bytearray(points + points % 2)
        low[3], low[97] = 91, 255
        lists[b"sdta"] = chunk(b"smpl", high) + chunk(b"sm24", bytes(low))
        path.write_bytes(soundfont_of(lists))
        await ask(empty, "create_track", track="Lead", instrument={"program": 40, "bank_lsb": 7})
        _, file = await rmidi_file(empty)
        midi, headers, blocks = unpack_rmidi(file)
        assert headers[40, 0] == "Solo Bow" and midi == await download(empty, "song.mid")
        assert blocks[b"sdta"] == {b"smpl": high, b"sm24": bytes(low)}
        assert blocks[b"pdta"][b"shdr"] == dict(chunks(lists[b"pdta"]))[b"shdr"]
        assert b"DMOD" not in blocks[b"INFO"]
        # A second source uses a different list. Standard defaults remain on the
        # first instrument, while the second needs explicit overrides.
        extra = folder / "Other.sf2"
        extra.write_bytes(await bank((("Other", 73, 0),), generators=None))
        await ask(empty, "create_track", track="Other", instrument=73, soundfont=extra.name)
        _, file = await rmidi_file(empty)
        _, _, mixed = unpack_rmidi(file)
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


async def check_fixed_tone_numbers_keep_the_later_same_tick_selection():
    async with project() as empty:
        folder = await install(empty)
        path = folder / "Wind.sf2"
        path.write_bytes(await bank((("B73", 73, 0),)))
        await start(empty)
        await ask(empty, "create_track", track="First", instrument=40)
        await ask(empty, "create_track", track="Other", instrument=73, soundfont=path.name)
        # The second track addresses the first part after the first track sent its setup. The raw
        # Tone Number needs the first bank's 73, despite there being no such written use.
        tone = gs_data((0x40, 0x11, 0), [0, 73])
        await ask(empty, "set_track", track="Other", system_exclusive=[{"section": "A", "bar":1, "data": tone}])
        _, file = await rmidi_file(empty)
        midi, headers, _ = unpack_rmidi(file)
        assert {headers[40, 0], headers[73, 0], headers[73, 1]} == {"Solo Bow", "Air Flute", "B73"}
        assert [tuple(m.data) for _, m in events(midi, "Other") if m.type == "sysex"] == [tuple(tone)]


async def check_both_fixed_kit_requests_remain_fixed():
    async with project() as empty:
        folder = await install(empty, (*SOUNDS, ("Room A", 8, 128)))
        path = folder / "Second.sf2"
        path.write_bytes(await bank((("Kit B", 0, 128), ("Room B", 8, 128))))
        await start(empty)
        await ask(empty, "create_track", track="First", instrument="drums")
        await ask(empty, "create_track", track="Other", instrument="drums", soundfont=path.name)
        # At bar two each GS part has its own binding, which cannot travel with the two raw messages.
        raw = [gs_data((0x40, block, 0), [0, 8]) for block in (0x10, 0x11)]
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":2, "data": data} for data in raw])
        original = await download(empty, "song.mid")
        assert [tuple(m.data) for t, m in events(original) if t == BAR and m.type == "sysex"] == list(map(tuple, raw))
        status, body, _ = await request(empty, "rmidi")
        assert status == 400
        refused = json.loads(body)["error"]
        assert refused["code"] == "RMIDI_CONFLICT" and "program 8" in refused["message"]
        assert {(s["sound"], s["tick"], s["from"]["program"]) for s in refused["affected"]} == {
            ("Room A", BAR, 8), ("Room B", BAR, 8)}
        assert all("fixed system exclusive" in s["cause"] for s in refused["affected"])
        assert await download(empty, "song.mid") == original


async def check_a_program_move_must_preserve_the_received_key_under_tuning():
    async with project() as empty:
        folder = await install(empty, (*SOUNDS, ("Room A", 8, 128)))
        path = folder / "Second.sf2"
        path.write_bytes(await bank((("Room B", 8, 128),)))
        await start(empty)
        for name, extra in (("First", {}), ("Other", {"soundfont": path.name})):
            await ask(empty, "create_track", track=name, instrument={"drums": True, "program": 8}, **extra)
            await write(empty, name, notes=[{"position": "1:1:0", "pitch": 42, "duration": 60}])
        # Only program 1 would turn received key 42 into key 43.
        tuning = [127, 127, 8, 2, 1, 1, 42, 43, 0, 0]
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "data": tuning}])
        said, file = await rmidi_file(empty)
        midi, headers, _ = unpack_rmidi(file)
        move, = said["moves"]
        assert move["to"]["program"] == 2 and headers[2, 128] == move["sound"]
        assert any(list(m.data) == tuning for _, m in events(midi) if m.type == "sysex")


async def check_a_program_move_must_preserve_the_pitch_of_a_fixed_key():
    # Key 42 of program 1 is tuned to its own pitch, before the note or while it is held. A layer with a fixed key (SF2
    # generator 46) sounds at that key only where its program has no tuning for the received one, so program 1 would
    # change its pitch. A layer that follows the received key sounds the same there.
    moved = {}
    for fixed in (54, None):
        generators = () if fixed is None else ((46, fixed),)
        async with project() as empty:
            folder = await install(empty, (*SOUNDS, ("Room A", 8, 128)), generators)
            path = folder / "Second.sf2"
            path.write_bytes(await bank((("Room B", 8, 128),), generators))
            await start(empty)
            for name, extra in (("First", {}), ("Other", {"soundfont": path.name})):
                await ask(empty, "create_track", track=name, instrument={"drums": True, "program": 8}, **extra)
                await write(empty, name, notes=[{"position": "1:1:0", "pitch": 42, "duration": 2 * BAR}])
            for place in (1, 2):
                await ask(empty, "set_song_info", system_exclusive=[
                    {"section": "A", "bar": place, "key_tuning": {"program": 1, "keys": [{"key": 42, "cents": 0}]}}])
                said, file = await rmidi_file(empty)
                midi, headers, _ = unpack_rmidi(file)
                move, = said["moves"]
                program = move["to"]["program"]
                assert headers[program, 128] == move["sound"]
                assert [m.program for _, m in events(midi, move["track"]) if m.type == "program_change"] == [program]
                moved[fixed, place] = program
    assert moved == {(54, 1): 2, (54, 2): 2, (None, 1): 1, (None, 2): 1}, moved


async def check_a_tuning_after_all_sound_off_keeps_no_earlier_fixed_key():
    # Program 1 is tuned as above in the third bar, after key 42 was let go in the first. All Notes Off leaves what still
    # rings, which the tuning could reach. All Sound Off ends it for good, also with another key played before the tuning.
    async with project() as empty:
        folder = await install(empty, (*SOUNDS, ("Room A", 8, 128)), ((46, 54),))
        path = folder / "Second.sf2"
        path.write_bytes(await bank((("Room B", 8, 128),), ((46, 54),)))
        await start(empty, 3)
        for name, extra in (("First", {}), ("Other", {"soundfont": path.name})):
            await ask(empty, "create_track", track=name, instrument={"drums": True, "program": 8}, **extra)
            await write(empty, name, notes=[{"position": "1:1:0", "pitch": 42, "duration": 60}, {"position": "2:2:0", "pitch": 44, "duration": 60}])
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":3, "key_tuning": {"program": 1, "keys": [{"key": 42, "cents": 0}]}}])
        moved = {}
        for message in ("all_notes_off", "all_sound_off"):
            for name in ("First", "Other"):
                await ask(empty, "set_track", track=name, mode_messages=[{"section": "A", "bar":2, "message": message}])
            said, file = await rmidi_file(empty)
            _, headers, _ = unpack_rmidi(file)
            move, = said["moves"]
            assert headers[move["to"]["program"], 128] == move["sound"]
            moved[message] = move["to"]["program"]
        assert moved == {"all_notes_off": 2, "all_sound_off": 1}, moved


def _shared_by_two_parts(rhythm: int) -> list[dict]:
    """Raw GS messages that let parts 0 and 1 both receive the first channel, ``rhythm`` of them as a drum part."""
    return [{"section": "A", "bar": 1, "data": data} for data in (gs_data((0x40, 0x11 + rhythm, 0x15), [1]), gs_data((0x40, 0x12, 0x02), [0]))]


async def _rmidi_result(session):
    """What Download RMIDI gave: the error's code and the sounds it names, or the reported moves, the embedded bank's
    headers, and the bank and program that the track Lead sends."""
    status, data, _ = await request(session, "rmidi")
    line, _, file = data.partition(b"\n")
    said = json.loads(line)
    if status != 200:
        return said["error"]["code"], {row["sound"] for row in said["error"].get("affected", [])}
    midi, headers, _ = unpack_rmidi(file)
    moves = [(m["track"], m["part"], m["sound"], m["to"]["program"], m["to"]["bank"]) for m in said["moves"]]
    lead = [m for _, m in events(midi, "Lead")]
    sent = [m.value for m in lead if m.type == "control_change" and m.control == 0] + [m.program for m in lead if m.type == "program_change"]
    return moves, headers, sent


async def check_a_shared_selection_moves_the_competing_melody_and_leaves_its_kit():
    # One selection reaches a melodic and a drum part. Its melody needs another bank, as a raw message holds program 40
    # for the first soundfont, which the song has by its other track. Its kit competes with none: the second
    # soundfont's own, or the first's where that has none.
    results, expected = {}, {}
    for own in (True, False):
        for rhythm in (0, 1):
            async with project() as empty:
                folder = await install(empty)
                path = folder / "Second.sf2"
                path.write_bytes(await bank((("Second Bow", 40, 0), *((("Second Kit", 40, 128),) if own else ()))))
                await start(empty)
                await ask(empty, "create_track", track="Kit", instrument="drums")
                await ask(empty, "create_track", track="Lead", instrument=40, soundfont=path.name)
                await write(empty)
                await ask(empty, "set_song_info", system_exclusive=[
                    *_shared_by_two_parts(rhythm), {"section": "A", "bar": 1, "data": gs_data((0x40, 0x13, 0), [0, 40])}])
                results[own, rhythm] = await _rmidi_result(empty)
            kit = "Second Kit" if own else "House Kit"
            expected[own, rhythm] = (
                [("Lead", part, kit if part == rhythm else "Second Bow", 40, 1) for part in (0, 1)],
                {(0, 0): "House Piano", (0, 128): "House Kit", (40, 0): "Solo Bow", (40, 1): "Second Bow", **({(40, 128): kit} if own else {})},
                [1, 40])
    assert results == expected, results


async def check_a_competing_kit_does_not_move_the_melody_that_shares_its_selection():
    # The melody would follow the kit to another program. The other kit moves when it can. Once a raw message holds its
    # number too, there is no file.
    results = {}
    for rhythm in (0, 1):
        async with project() as empty:
            folder = await install(empty, (*SOUNDS, ("Room A", 8, 128)))
            path = folder / "Second.sf2"
            path.write_bytes(await bank((("Second Bow", 8, 0), ("Room B", 8, 128))))
            await start(empty)
            await ask(empty, "create_track", track="Kit", instrument={"drums": True, "program": 8})
            await ask(empty, "create_track", track="Lead", instrument=8, soundfont=path.name)
            await write(empty)
            shared = _shared_by_two_parts(rhythm)
            for held in (False, True):
                raw = [{"section": "A", "bar": 2, "data": gs_data((0x40, 0x10, 0), [0, 8])}] if held else []
                await ask(empty, "set_song_info", system_exclusive=[*shared, *raw])
                results[rhythm, held] = await _rmidi_result(empty)
    served = ([("Kit", 9, "Room A", 1, 0)],
              {(0, 0): "House Piano", (0, 128): "House Kit", (1, 128): "Room A", (8, 0): "Second Bow", (8, 128): "Room B"}, [0, 8])
    refused = ("RMIDI_CONFLICT", {"Room A", "Room B"})
    assert results == {(rhythm, held): refused if held else served for rhythm in (0, 1) for held in (False, True)}, results


async def check_a_bank_move_must_not_change_the_assignable_controller():
    async with project() as empty:
        folder = await install(empty)
        path = folder / "Other.sf2"
        path.write_bytes(await bank((("Other", 40, 0),)))
        await start(empty)
        await ask(empty, "create_track", track="First", instrument=40)
        await ask(empty, "create_track", track="Other", instrument=40, soundfont=path.name)
        await ask(empty, "set_track", track="Other", gs={"cc1_controller": 0, "cc1_to_amplitude": -64})
        await write(empty, "Other")
        said, file = await rmidi_file(empty)
        midi, headers, _ = unpack_rmidi(file)
        move, = said["moves"]
        assert move["track"] == "First" and headers[40, 0] == "Other"
        assert [m.value for _, m in events(midi, "Other") if m.type == "control_change" and m.control == 0] == [0]


async def check_the_download_bank_and_midi_belong_to_one_read():
    async with project() as empty:
        await install(empty)
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument=40)
        original = await write(empty)
        decide = rmidi.performance

        def decided_then_changed(ws, state):
            # Another writer acts between choosing the source performance and opening the banks, once.
            rmidi.performance = decide
            played = decide(ws, state)
            with opened(empty["ws"]) as writer:
                finished(ask(writer, "set_track", track="Lead", instrument=73))
            return played

        with patch.object(rmidi, "performance", decided_then_changed):
            said, file = await rmidi_file(empty)
        data, headers, _ = unpack_rmidi(file)
        chosen, = [m.program for _, m in events(data, "Lead") if m.type == "program_change"]
        assert chosen == 40 and headers[chosen, 0] == "Solo Bow"
        assert said["revision"] == original["revision"] < empty["store"].state["revision"]


async def check_a_track_on_the_next_port_is_played_and_read_on_its_own_channel_there():
    async with project() as empty:
        await install(empty)
        await start(empty)
        for i in range(16):
            await ask(empty, "create_track", track=f"Part {i}", instrument=73 if i == 15 else 40)
            await write(empty, f"Part {i}", controllers=[{"controller": "expression", "points": [["1:1:0", 60 + i]]}])
        for name, port, part, expression, chosen in (("Part 0", 1, 0, 60, "Solo Bow"), ("Part 15", 2, 16, 75, "Air Flute")):
            alone = (await play(empty, channel=part))[0]  # the same channel of its port, on either port
            assert (alone["cc"][11], alone["sound"]["name"]) == (expression, chosen), name
            read = await performed(empty, 1)
            assert read["channels"][name] == [{"port": port, "channel": 1, "part": part}]
            check_sound(bar_rows(read)[1], alone["sound"], name)
            assert at(lane(bar_rows(read)[1], "expression", name), 0) == expression
            row = track_row(await studio(empty), name)
            assert (row["port"], row["channel"], row["receivers"]) == (port, 1, [[0, [part]]])
        # the common file and the RMIDI file say the port, before anything the track sends on it
        common = _file((await ask(empty, "export_midi"))["path"]).read_bytes()
        said, file = await rmidi_file(empty)
        assert said["moves"] == [] and unpack_rmidi(file)[0] == common
        sent = [m for _, m in events(common, "Part 15")]
        place = next(n for n, m in enumerate(sent) if m.type == "midi_port")
        assert sent[place].port == 1 and all(m.is_meta for m in sent[:place])
        assert {m.channel for m in sent if m.type in ("note_on", "program_change", "control_change")} == {0}


async def check_a_part_that_leaves_one_of_a_track_s_channels_for_another_is_told_by_channel():
    # Duo sends to channels 1 and 2 of port 2, whose parts are 16 and 17. From bar 2 the part of channel 2 listens to
    # channel 1: both parts still receive a channel of the track, and what it sends to channel 2 reaches none.
    async with project() as empty:
        await install(empty)
        await start(empty)
        await ask(empty, "create_track", track="Duo", instrument=73, port=2, channel=1, setup_channels=[{"channel": 2}])
        await write(empty, "Duo", notes=[{"position": "1:1:0", "pitch": 60, "duration": "4n"}, {"position": "2:1:0", "pitch": 64, "duration": "4n", "channel": 2}])
        await ask(empty, "set_track", track="Duo", system_exclusive=[{"section": "A", "bar": 2, "data": [65, 16, 66, 18, 64, 18, 2, 0, 44]}])
        before, after = {"port 2 channel 1": [16], "port 2 channel 2": [17]}, {"port 2 channel 1": [16, 17], "port 2 channel 2": []}
        row = track_row(await studio(empty), "Duo")
        assert row["receivers"] == [[0, [16, 17]]] and row["receivers_by_channel"] == [[0, before], [BAR, after]]
        read = bar_rows(await performed(empty, 1, 2))
        assert (read[1]["tracks"]["Duo"]["receivers"], read[1]["tracks"]["Duo"]["receivers_by_channel"]) == ([16, 17], before)
        assert read[2]["tracks"]["Duo"]["receivers_by_channel"] == after and "receivers" not in read[2]["tracks"]["Duo"]


async def check_assigned_sound_and_source_bank_at_tick_zero_are_not_the_requested_numbers():
    async with project() as empty:
        await install(empty)
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument={"program": 73, "bank": 5})
        await write(empty)
        assigned = (await play(empty))[0]["sound"]
        assert assigned == {"program": 73, "bank": 0, "bank_lsb": 0, "name": "Air Flute", "soundfont": DEFAULT}
        assert (await ask(empty, "get_state", detail="track", track="Lead"))["bank"] == 5
        check_sound(await bar(empty, 1), assigned)


async def check_an_instrument_change_is_still_held_when_reading_only_a_later_bar():
    async with project() as empty:
        folder = await install(empty)
        await start(empty, 3)
        extra = "Winds.sf2"
        (folder / extra).write_bytes(await bank((("Bamboo", 73, 0),)))
        await ask(empty, "create_track", track="Lead", instrument=40)
        await ask(empty, "set_track", track="Lead", instrument_changes=[{"section": "A", "bar":2, "instrument": 73, "soundfont": extra}])
        await write(empty, notes=[{"position": f"{n}:1:0", "pitch": 64, "duration": 480} for n in (1, 2, 3)])
        states = await play(empty)
        assert states[0]["sound"]["soundfont"] == DEFAULT
        assert states[BAR]["sound"]["soundfont"] == extra
        assert states[BAR]["sound"] == states[2 * BAR]["sound"]
        check_sound(await bar(empty, 3), states[2 * BAR]["sound"])


async def check_a_program_sent_alone_is_chosen_by_its_number_and_stays_as_written():
    async with project() as empty:
        folder = await install(empty)
        await start(empty, 3)
        await ask(empty, "create_track", track="Lead", instrument=40)
        await write(empty)
        flute = [{"section": "A", "bar": 2, "program": 73}]
        await ask(empty, "set_track", track="Lead", channel_messages=flute)
        states = await play(empty)
        assert states[0]["sound"]["name"] == "Solo Bow" and states[BAR]["sound"]["name"] == "Air Flute"
        check_sound(await bar(empty, 3), states[BAR]["sound"])
        said, file = await rmidi_file(empty)  # the file carries the sound it chose, under the number written
        midi, headers, _ = unpack_rmidi(file)
        assert said["moves"] == [] and (headers[40, 0], headers[73, 0]) == ("Solo Bow", "Air Flute")
        assert [(t, m.program) for t, m in events(midi, "Lead") if m.type == "program_change"] == [(0, 40), (BAR, 73)]
        # A track of another soundfont: the number is looked up in it, and in the default one after a bank select of its own.
        path = folder / "Second.sf2"
        path.write_bytes(await bank((("Second Bow", 40, 0), ("Second Flute", 73, 0))))
        await ask(empty, "create_track", track="Other", instrument=40, soundfont=path.name)
        await write(empty, "Other")
        await ask(empty, "set_track", track="Other", channel_messages=[*flute, {"section": "A", "bar": 3, "controller": 32, "value": 0}, {"section": "A", "bar": 3, "program": 73}])
        states = await play(empty, channel=1)
        for number, name, soundfont in ((1, "Second Bow", path.name), (2, "Second Flute", path.name), (3, "Air Flute", DEFAULT)):
            chosen = states[(number - 1) * BAR]["sound"]
            assert (chosen["name"], chosen["soundfont"]) == (name, soundfont), (number, chosen)
            check_sound(await bar(empty, number), chosen, "Other")


def _lacking(read) -> list[tuple[str, str]]:
    """The tracks a performance or a read says cannot be played, with why: (track, code)."""
    return [(entry["track"], entry["code"]) for entry in (read.lacking if hasattr(read, "lacking") else read["lacking"])]


async def check_replacement_with_the_same_size_and_timestamp_changes_the_bank_evidence():
    # The sound is kept with the content it was chosen from: a file of the same size and time put in its place is found
    # to be another content, in the listing and the bank's id, and the track that plays from it is told it cannot be
    # played (SOUNDFONT_CHANGED) rather than played with what is there now.
    async with project() as empty:
        folder = await install(empty)
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument=73)
        made = await write(empty)
        path = folder / DEFAULT
        first = path.stat()
        listed = (await studio(empty, "soundfonts"))["soundfonts"][0]
        before = (await play(empty))[0]["sound"]
        await studio(empty)
        previous = hashlib.sha256(path.read_bytes()).hexdigest()
        replacement = await bank(tuple(("Sea Flute" if p == 73 else name, p, b) for name, p, b in SOUNDS))
        assert len(replacement) == first.st_size
        path.write_bytes(replacement)
        os.utime(path, ns=(first.st_atime_ns, first.st_mtime_ns))
        again = (await studio(empty, "soundfonts"))["soundfonts"][0]
        assert (await studio(empty, "status"))["revision"] == made["revision"]
        assert previous != hashlib.sha256(replacement).hexdigest()
        assert (before["soundfont"], before["name"]) == (DEFAULT, "Air Flute")
        assert previous in str(listed) and hashlib.sha256(replacement).hexdigest() in str(again)
        assert listed["bank_id"] != again["bank_id"]  # the bank is known by its content
        played = performance(empty["ws"], empty["store"].state)
        assert _lacking(played) == [("Lead", "SOUNDFONT_CHANGED")] and played.banks == ()
        assert _lacking(await performed(empty, 1)) == [("Lead", "SOUNDFONT_CHANGED")]


async def check_download_copies_the_preset_assigned_across_banks_and_refuses_after_replacement():
    async with project() as empty:
        folder = await install(empty)
        await start(empty)
        path = folder / "Wind.sf2"
        path.write_bytes(await bank((("Red Flute", 73, 0),)))
        await ask(empty, "create_track", track="Lead", instrument="Red Flute", soundfont=path.name)
        made = await write(empty)
        original = (await play(empty))[0]["sound"]
        assert original["soundfont"] == path.name
        _, file = await rmidi_file(empty)
        _, before, _ = unpack_rmidi(file)
        assert before[73, 0] == "Red Flute"
        path.write_bytes(await bank((("Soft Bow", 40, 0),)))
        # Another file at the path: the track keeps its sound as chosen, and no other bank's preset at its numbers (the
        # default's Air Flute) plays in its place. The RMIDI file embeds every track's soundfont, so it is refused.
        assert (await ask(empty, "get_state"))["revision"] == made["revision"]
        played = performance(empty["ws"], empty["store"].state)
        assert _lacking(played) == [("Lead", "SOUNDFONT_CHANGED")] and played.banks == ()
        needs = (await engine_held(empty["ws"], empty["store"].state, played)).needs
        assert played.withheld((), needs).code == played.withheld().code == "SOUNDFONT_CHANGED"
        status, data, _ = await request(empty, "rmidi")
        refused = json.loads(data)["error"]
        assert (status, refused["code"]) == (400, "SOUNDFONT_CHANGED"), data[:300]
        assert [entry["track"] for entry in refused["affected"]] == ["Lead"]
        read = await performed(empty, 1)
        assert _lacking(read) == [("Lead", "SOUNDFONT_CHANGED")]
        unplayed = held(bar_rows(read)[1])  # the part holds what else the track sends it, and no sound
        # nobody said Wind.sf2 is a General MIDI soundfont, so its sound at 73 started at no flute's level but at 100
        assert (unplayed["sound"], unplayed["sound_reason"]["code"], unplayed["volume"]) == (None, "SOUNDFONT_CHANGED", 100)


async def check_adding_a_bank_before_the_kit_leaves_the_performance_as_it_was():
    async with project() as empty:
        folder = await install(empty)
        await start(empty)
        kit = "Second.sf2"
        (folder / kit).write_bytes(await bank((("Guest Kit", 0, 128),)))
        await ask(empty, "create_track", track="Kit", instrument="drums", soundfont=kit)
        made = await write(empty, "Kit", notes=[{"position": "1:2:0", "pitch": 38, "duration": 120}],
                           parameters=[{"nrpn": [24, 38], "points": [["1:1:0", 66]]}])
        observed = []
        for added in (False, True):
            if added:  # a soundfont no track names, before the kit's in the folder's order
                (folder / "Other.sf2").write_bytes(await bank((("Other", 10, 0),)))
            assert (await studio(empty, "status"))["revision"] == made["revision"]
            expected = (await play(empty, channel=9))[0]
            assert expected["sound"]["soundfont"] == kit and expected["sound"]["name"] == "Guest Kit"
            pitch = expected["drums"]["38"]["pitch"]
            # held from the start and never changed: the performed read gives it; the studio draws only what changes
            assert at(lane(await bar(empty, 1), "drum 38 pitchCoarse", "Kit"), 0) == pitch
            observed.append(((await studio(empty, "status"))["performance"], expected))
        assert observed[0] == observed[1]  # the bank a use names is known by its content, not by its place in the folder


async def check_the_listing_the_offer_and_the_performance_name_one_bank_for_one_content():
    async with project() as empty:
        folder = await install(empty)
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty)
        listed = next(f for f in (await studio(empty, "soundfonts"))["soundfonts"] if f["soundfont"] == DEFAULT)
        offered = await studio(empty, f"sounds?soundfont={DEFAULT}")
        assert offered["sha256"] == hashlib.sha256((folder / DEFAULT).read_bytes()).hexdigest() == listed["sha256"]
        assert offered["bank_id"] == listed["bank_id"] == sound(await bar(empty, 1))["bank_id"]
        # the studio marks the sound the track plays as the picker marks the sound it offers; the AI's read has no mark
        receiving, = track_row(await studio(empty))["sounds"][0][1]  # the one part that receives the track's channel
        playing = receiving["sound"]
        assert playing["mark"] == next(s["mark"] for s in offered["sounds"] if s["name"] == playing["name"] == "Air Flute")
        assert "mark" not in sound(await bar(empty, 1))
        (folder / DEFAULT).write_bytes(await bank(tuple(("Sea Flute" if p == 73 else name, p, b) for name, p, b in SOUNDS)))
        # the list shown is of content that no longer plays: the listing names the new content, and the track, kept with
        # the content it was chosen from, is told it cannot be played
        relisted = next(f for f in (await studio(empty, "soundfonts"))["soundfonts"] if f["soundfont"] == DEFAULT)
        assert relisted["bank_id"] != offered["bank_id"]
        read = await performed(empty, 1)
        assert _lacking(read) == [("Lead", "SOUNDFONT_CHANGED")] and held(bar_rows(read)[1])["sound"] is None


# --- time (tests/test_authority_time.py) -----------------------------------------------------------------------------


async def check_a_section_plays_what_is_written_in_it_wherever_the_order_puts_it():
    async with project() as empty:
        await install(empty)
        await ask(empty, "set_structure", sections=[{"name": "Verse", "bars": 1}], order=["Verse"])
        await ask(empty, "create_track", track="Lead", instrument=40)
        await write(empty, section="Verse", controllers=[{"controller": "expression", "points": [["1:1:0", 45]]}])
        await ask(empty, "set_structure", sections=[{"name": "Verse 2", "copy_of": "Verse", "tempo_map": [{"bar": 1, "bpm": 80}], "key_changes": [{"bar": 1, "key": "A"}]}],
                  order=["Verse", "Verse 2"])
        await ask(empty, "set_song_info", bpm=112, key="F")
        edit = await write(empty, section="Verse", controllers=[{"controller": "expression", "points": [["1:1:0", 83]]}])
        states = await play(empty)
        result = await performed(empty, 1, 2)
        assert result["revision"] == edit["revision"]
        rows = bar_rows(result)
        assert list(rows) == [1, 2]
        for number, name, bpm, key, level in [(1, "Verse", 112, "F", 83), (2, "Verse 2", 80, "A", 45)]:
            row = rows[number]
            tick = (number - 1) * BAR
            assert (row["section"], row["section_bar"], row["tempo"], row["key"]) == (name, 1, bpm, key)
            # a later bar of a read gives only what differs: the bar read alone gives every value
            assert at(lane(await bar(empty, number), "expression"), tick) == states[tick]["cc"][11] == level
        await ask(empty, "set_structure", order=["Verse 2"])
        remaining = await bar(empty, 1)
        assert (remaining["section"], remaining["tempo"], remaining["key"]) == ("Verse 2", 80, "A")
        assert at(lane(remaining, "expression"), 0) == 45


async def check_rmidi_import_preserves_dls_lsb_offset_and_original_bank():
    async with project() as song:
        folder = await install(song)
        bank_data = base64.b64decode(await engine(make=[["Basic", 2, 0], ["Variation", 2, 0, 3]], dls=True))
        data = smf("", "00 B0 00 01 00 20 03 00 C0 02 00 90 3c 40 7f 80 3c 40")
        source = folder.parent / "choices.rmi"
        source.write_bytes(chunk(b"RIFF", b"RMID" + chunk(b"data", data) + bank_data + chunk(b"JUNK", b"123")))
        preview = await ask(song, "import_midi", path=str(source), preview=True)
        assert preview["track_count"] == 1 and not list(folder.rglob("*.dls"))
        made = await ask(song, "import_midi", path=str(source))
        font = made["soundfont"]
        assert (folder / font).read_bytes() == bank_data
        listed = await ask(song, "get_sounds", soundfont=font, program=2, keys=True)
        assert {s["name"]: s.get("bank_lsb", 0) for s in listed["sounds"] if s["keys"]} == {"Basic": 0, "Variation": 3}
        track = await ask(song, "get_state", detail="track", track="Track 2")
        assert (track["instrument_name"], track["bank"], track["bank_lsb"], track["resource"]["bank_offset"]) == ("Variation", 1, 3, 1)
        received = (await engine_held(song["ws"], song["store"].state)).selections[-1]
        assert received.sound["name"] == (await play(song))[0]["sound"]["name"] == "Variation"
        assert received.request["bank_lsb"] == 3
        assert await studio_midi(song) == data
        said, packed = await rmidi_file(song)
        assert said["moves"] == [] and packed == source.read_bytes()

        # With another bank already the default, Core can choose the right file but a different LSB.
        await ask(song, "create_work", file="Overlay.bandroom")
        await ask(song, "open_work", file="Overlay.bandroom")
        await ask(song, "get_state")
        await start(song, bars=1)
        await ask(song, "create_track", track="Base", instrument=0, channel=2)
        await ask(song, "import_midi", path=str(source), tempo="song")
        difference, = (await performed(song, 1))["soundfont_differences"]
        assert difference["requested"] == difference["selected"] == font
        assert difference["requested_lsb"] == 3
        assert difference["selected_lsb"] == (await play(song))[0]["sound"]["bank_lsb"] == 0


async def check_embedded_sf2_hash_reuse_dbnk_and_combined_standalone_bank():
    async with project() as song:
        folder = await install(song)
        bank_data = await bank((("Piano", 0, 0), ("First", 40, 0), ("Second", 40, 2), ("Kit", 0, 128)))
        (folder / "custom").mkdir()
        (folder / "custom" / "Reused.sf2").write_bytes(bank_data)
        data = smf("", "00 B0 00 02 00 20 00 00 C0 28 00 90 3c 40 78 80 3c 40")
        source = folder.parent / "embedded.rmi"
        extra = chunk(b"ICMT", b"Example\0")
        info = chunk(b"LIST", b"INFO" + chunk(b"DBNK", b"\x02\x00") + extra)
        source.write_bytes(chunk(b"RIFF", b"RMID" + chunk(b"data", data) + info + bank_data))
        made = await ask(song, "import_midi", path=str(source))
        assert made["soundfont"] == "custom/Reused.sf2" and not (folder / "imported").exists()
        written = await ask(song, "get_state", detail="track", track="Track 2")
        assert written["instrument_name"] == (await play(song))[0]["sound"]["name"] == "First"
        assert written["resource"]["bank_offset"] == 2
        assert (await rmidi_file(song))[1] == source.read_bytes()
        await ask(song, "create_track", track="Other", instrument=40)
        await write(song, "Other", notes=[{"position": "1:1:0", "pitch": 64, "duration": 60}])
        said, mixed = await rmidi_file(song)
        assert "error" not in said and extra in mixed
        midi, headers, _ = unpack_rmidi(mixed)
        assert {"First", "Solo Bow"} <= set(headers.values())
        assert not said["moves"] and midi == await studio_midi(song)


async def check_a_later_patterns_opening_mix_reaches_the_receiver_and_rmidi():
    async with project() as song:
        folder = await install(song)
        first = "00 B0 00 00 00 20 00 00 C0 28 00 90 3c 40 60 80 3c 40"
        second = "00 B0 00 00 00 20 00 00 C0 49 00 90 3e 50 60 80 3e 40"
        path = folder.parent / "patterns.mid"
        path.write_bytes(smf(first, second, fmt=2, ppq=96))
        await ask(song, "import_midi", path=str(path))
        target = track_row(await studio(song), "Track 2")["id"]
        await studio(song, "mix", {"tracks": {str(target): {"volume": 40}}})
        view = await studio(song)
        messages = view["playback"]["schedule"]["messages"]
        assert [(m["origin"], m["tick"]) for m in messages if m["data"] == [0xB0, 7, 40]] == [(target, 480)]
        _, download = await rmidi_file(song)
        assert unpack_rmidi(download)[0] == await studio_midi(song)
