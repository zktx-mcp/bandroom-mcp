"""What a song sets on the synthesizer beyond its notes, controllers and mix, from the tools that set it to the engine
that holds it: a single key's bend, the synthesizer's own settings, the effects of each system, and a drum kit found by
its numbers among two soundfonts. Read back through the performed read and the studio, and beside them through the
independent player (``tests/authority_engine.mjs``) or the song processor's own voices and output
(``song_processor.scene``)."""

from __future__ import annotations

import json

from bandroom.export.exclusive_entries import DRUM_KEY, USER_DRUM_KEY
from bandroom.export.system_exclusive import PART_SETTINGS, XG_PART_SETTINGS, gs_data, reset_system, xg_data

from ..authority_reads import at, bar, held, lane, sound
from ..authority_support import track_row, unpack_rmidi
from .harness import DEFAULT, SOUNDS, Q, ask, bank, close, install, performed, play, project, request, rmidi_file, start, studio, write
from .song_processor import accepted, apart, peak, pool_at, realized, scene


def part_of(song, track):
    """The synthesizer's part of a track on the first port, from 0, by its row in the studio's song."""
    row = track_row(song, track)
    assert row["port"] == 1
    return row["channel"] - 1


async def check_one_key_of_a_chord_bends_alone_wherever_the_song_plays_and_no_file_claims_it():
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty, notes=[{"position": "1:1:0", "pitch": key, "duration": "1n"} for key in (60, 64)],
                    key_bend=[{"pitch": "E4", "shape": "step", "points": [["1:3:0", 2]]}])
        wheels = (await play(empty))[2 * Q]["key_wheels"]
        assert (wheels[60], wheels[64]) == (8192, 16383)
        for view in (await studio(empty), await bar(empty, 1)):
            line = lane(view, "key_bend E4")
            assert (at(line, 2 * Q - 1), at(line, 2 * Q)) == (None, 2)

        _, out, _ = await scene(empty, "key-bend", lambda page: [page.prepare(1, 0), {"supply": True}, {"quanta": 380}])
        notes = accepted(out)

        def tuned(frame, key):
            return sorted(voice["tuningCents"] for voice in pool_at(out, frame) if voice["note"] == notes[key])

        # At 48 kHz and 120 BPM the bend is at frame 48000: played up to it no voice has it, one quantum on each has. A
        # wheel at its end turns the soundfonts' default pitch wheel modulator all the way: 12700 cents by the range's
        # 2 semitones in 128 = 198.4, of which the engine's tuning generator keeps the whole cents.
        before, after = 48_000, 48_128
        assert tuned(before, 60) and tuned(after, 60) == tuned(before, 60)
        assert tuned(before, 64) and tuned(after, 64) == [cents + 198 for cents in tuned(before, 64)]

        assert (await ask(empty, "export_midi"))["not_in_file"] == ["Lead.key_bend"]
        said, file = await rmidi_file(empty)
        assert said["not_in_file"] == ["Lead.key_bend"] and file


async def check_the_synthesizers_own_settings_outlast_a_reset_and_reach_the_sound():
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": "gs_reset"}])
        await ask(empty, "create_track", track="Lead", instrument=73, mix={"reverb": 0})
        await write(empty, notes=[{"position": "1:1:0", "pitch": 64, "duration": "1n"}])

        async def played(name):
            _, out, samples = await scene(empty, name, lambda page: [page.prepare(1, 0), {"supply": True}, {"quanta": 100}])
            (operation, struck), = realized(out, accepted(out)[64])
            assert operation == "attack", name
            return struck["zoneKey"], peak(samples, 0, out["frames"])

        key, level = await played("own-settings-none")
        await ask(empty, "set_song_info", synthesizer={"gain": 0.5})
        halved = await played("own-settings-gain")
        assert key == halved[0] == 64 and level > 0 and close(halved[1], level / 2, rel=0.001)
        await ask(empty, "set_track", track="Lead", synthesizer={"key_shift": 2, "interpolation": "linear"})
        assert (await played("own-settings-key-shift"))[0] == 66

        held = (await performed(empty, 1))["synthesizer_settings"]
        assert held["song"]["gain"] == 0.5 and held["song"]["interpolation"] == "hermite"
        assert held["tracks"] == {"Lead": {"0": {"key_shift": 2, "interpolation": "linear"}}}  # by the part it plays on
        absent = (await ask(empty, "export_midi"))["not_in_file"]
        assert sorted(absent) == ["Lead.synthesizer.interpolation", "Lead.synthesizer.key_shift", "synthesizer.gain"]
        await ask(empty, "set_song_info", synthesizer={"interpolation": "nearest"})  # the one the engine names otherwise
        assert (await performed(empty, 1))["synthesizer_settings"]["song"]["interpolation"] == "nearest"


async def check_xg_effects_run_in_xg_and_an_insertion_effect_plays_on_the_track_it_names():
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": "xg_on"}])
        await ask(empty, "create_track", track="Low", instrument=0)
        await ask(empty, "create_track", track="Lead", instrument=73, port=2, channel=1)  # the same channel as Low's, of the next port
        await write(empty, notes=[{"position": "1:1:0", "pitch": 64, "duration": "1n"}])
        await ask(empty, "set_effects", xg_reverb={"type": "hall1"}, xg_variation={"type": "delay_lcr", "connection": "system"},
                  xg_insertion1={"type": "auto_wah", "track": "Lead"})
        song = (await bar(empty, 1))["synthesizer"]
        assert (song["system"], song["effects run"]) == ("xg", "xg")
        assert (song["xg_reverb type"], song["xg_variation type"], song["xg_variation connection"]) == ("hall1", "delay_lcr", "system")
        assert (song["xg_insertion1 type"], song["xg_insertion1 part"]) == ("auto_wah", 16)

        async def played(name):
            _, out, samples = await scene(empty, name, lambda page: [page.prepare(1, 0), {"supply": True}, {"quanta": 100}])
            assert peak(samples, 0, out["frames"]) > 0, name
            return samples

        through = await played("xg-insertion")
        await ask(empty, "set_effects", xg_insertion1={"track": "Low"})
        assert (await bar(empty, 1))["synthesizer"]["xg_insertion1 part"] == 0
        assert apart(through, await played("xg-insertion-elsewhere"), 0, 100) > 1e-4


async def check_an_effect_holds_what_the_song_sets_until_an_entry_or_a_reset_changes_it():
    async with project() as empty:
        await install(empty)
        await start(empty, 3, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73, gs={"efx": True})
        await write(empty)
        # The engine's own reverb (its character 8, past GS's eight) reaches it, though no file has the message.
        await ask(empty, "set_effects", reverb={"type": "spessa1", "time": 90},
                  gs_insertion={"type": "overdrive", "parameters": {"drive": 90, "amp_type": "two_stack"}, "to_reverb": 20})
        await ask(empty, "set_song_info", system_exclusive=[
            {"section": "A", "bar":2, "effects": {"gs_insertion": {"of_type": "overdrive", "parameters": {"drive": 110}}}}, {"section": "A", "bar":3, "message": "gs_reset"},
        ])
        first, second, third = [(await bar(empty, number))["synthesizer"] for number in (1, 2, 3)]
        assert first["effects run"] == "gs"
        assert [first[f"gs_insertion {name}"] for name in ("type", "drive", "amp_type", "to_reverb")] == ["overdrive", 90, "two_stack", 20]
        assert [second[f"gs_insertion {name}"] for name in ("type", "drive", "amp_type", "to_reverb")] == ["overdrive", 110, "two_stack", 20]
        assert third["gs_insertion type"] == "thru" and third.get("gs_insertion drive") is None
        reverb = [(read["gsReverb character"], read["gsReverb time"]) for read in (first, second, third)]
        assert reverb[:2] == [(8, 90), (8, 90)] and reverb[2][0] == 4  # hall2 again after the reset
        assert (await ask(empty, "export_midi"))["not_in_file"] == ["reverb.type"]


async def check_the_read_gives_what_an_effect_and_the_own_vibrato_run_with_and_apart_from_it_what_was_only_sent():
    async with project() as empty:
        await install(empty)
        await start(empty, 2, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73, gs={"efx": True})
        # NRPN [1, 8] at 96 is 12 Hz to the synthesizer's own vibrato, and starts it with its depth and delay
        await write(empty, parameters=[{"nrpn": [1, 8], "points": [["1:1:0", 96]]}])
        await ask(empty, "set_song_info", synthesizer={"custom_vibrato": True})
        # The type alone brings its own settings. The entry in bar 2 is the amplifier's byte (GS address 40 03 04) with a
        # value past its four: the processor keeps the amplifier it runs.
        await ask(empty, "set_effects", gs_insertion={"type": "overdrive"})
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":2, "data": [65, 16, 66, 18, 64, 3, 4, 4, 53]}])
        view = await bar(empty, 1)
        assert [at(lane(view, f"custom_vibrato {name}"), 0) for name in ("rate", "depth", "delay")] == [12, 50, 0.6]
        first, second = view["synthesizer"], (await bar(empty, 2))["synthesizer"]
        assert first["gs_insertion drive"] == 48 and first["gs_insertion amp_type"] is not None
        assert second["gs_insertion amp_type"] == first["gs_insertion amp_type"]
        assert (first.get("gs_insertion amp_type received"), second["gs_insertion amp_type received"]) == (None, 4)

        await ask(empty, "set_song_info", synthesizer={"effects": False})
        off = (await bar(empty, 1))["synthesizer"]
        assert (off["system"], off["effects run"], off["gs_insertion type"]) == ("gs", "off", "overdrive")


async def check_settings_and_effects_placed_on_a_bar_are_held_from_there_and_come_back_after_a_reset():
    async with project() as empty:
        await install(empty)
        await start(empty, 4, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty, notes=[{"position": "1:1:0", "pitch": 64, "duration": 4 * 4 * Q}], key_bend=[{"pitch": 64, "points": [["1:2:0", 1]]}])
        await ask(empty, "set_track", track="Lead", fine_tuning=-25, gs={"velocity_sense_depth": 80}, system_exclusive=[
            {"section": "A", "bar":2, "settings": {"fine_tuning": 50, "gs": {"velocity_sense_depth": 90}}}, {"section": "A", "bar":4, "settings": {}},
        ])
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":3, "message": "gs_reset"}])
        read = [await bar(empty, number) for number in (1, 2, 3, 4)]
        assert [[round(at(lane(view, name), n * 4 * Q), 6) for name in ("fineTune", "velocitySenseDepth")] for n, view in enumerate(read)] == [
            [-25, 80], [50, 90], [0, 64], [-25, 80]]
        assert at(lane(read[1], "key_bend E4"), 4 * Q) == 1  # a held key's own bend stays through the entry


async def check_random_pan_the_bend_range_octave_tuning_and_own_settings_change_where_an_entry_places_them():
    async with project() as empty:
        await install(empty)
        await start(empty, 3, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73, mix={"pan": 40})
        await write(empty, notes=[{"position": "1:1:0", "pitch": 64, "duration": 3 * 4 * Q}], bend=[{"shape": "step", "points": [["1:1:0", 1]]}])
        tuning = [-14, 99, -100, *[0] * 9]
        await ask(empty, "set_track", track="Lead", system_exclusive=[
            {"section": "A", "bar":2, "settings": {"bend_range": 4, "octave_tuning": tuning, "gs": {"pan": "random"}, "synthesizer": {"gain": 0.5}}}, {"section": "A", "bar":3, "settings": {}},
        ])
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":2, "synthesizer": {"reverb_gain": 0.5}}])
        read = [await bar(empty, number) for number in (1, 2, 3)]
        parts = [held(view) for view in read]
        names = ("bend", "bend range", "pan", "randomPan", "synthesizer gain")
        assert [[part[name] for name in names] for part in parts] == [[1, 2, 40, 0, 1], [1, 4, 40, 1, 0.5], [1, 2, 40, 0, 1]]
        assert [list(part["scale_tuning"]) for part in parts] == [[0] * 12, tuning, [0] * 12]
        assert [view["synthesizer"]["synthesizer reverb_gain"] for view in read] == [1, 0.5, 0.5]
        # What changes is among the bars, not among the settings that hold over the whole song
        settings = (await performed(empty, 1))["synthesizer_settings"]
        assert settings["tracks"] == {} and "reverb_gain" not in settings["song"] and settings["song"]["gain"] == 1


async def check_a_reset_given_as_bytes_is_one_the_engine_takes_and_leaves_it_in_that_system():
    # What the export reads as a reset (``reset_system``) against the receiver: a bend it ends is not sent again where the
    # range changes later, and a pan the part would be given is none in General MIDI 1.
    async with project() as empty:
        await install(empty)
        await start(empty, 3, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73, bend_range=12, mix={"pan": 40})
        await write(empty, notes=[{"position": "1:1:0", "pitch": 64, "duration": 3 * 4 * Q}], bend=[{"points": [["1:1:0", 5]]}],
                    key_bend=[{"pitch": 64, "points": [["1:1:0", -3]]}])
        await ask(empty, "set_track", track="Lead", system_exclusive=[{"section": "A", "bar":3, "settings": {"bend_range": 8, "gs": {"pan": "random"}}}])
        for data in ([126, 16, 9, 1], [126, 127, 9, 2], [126, 16, 9, 3], gs_data((0x40, 0x00, 0x7F), 0x7F), gs_data((0x00, 0x00, 0x7F), 0x00),
                     xg_data((0x00, 0x00, 0x7F), 0x00)):
            await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":2, "data": data}])
            second, third = await bar(empty, 2), await bar(empty, 3)
            assert second["synthesizer"]["system"] == reset_system(data), data
            assert (held(second)["bend"], held(second)["bend range"]) == (0, 2), data
            after = held(third)
            assert (after["bend"], after["bend range"], after.get("key_bend E4"), after.get("randomPan", 0)) == (0, 8, None, reset_system(data) != "gm"), data


async def check_every_setting_kept_by_its_address_is_the_one_the_engine_sets_there():
    # The tables of addresses written by hand (export/system_exclusive.py, exclusive_entries.py) against the receiver:
    # all of a table's settings at once, a controller's each at another value than its neighbours', read back by the
    # engine's own names.
    part = {"poly": False, "assign_mode": "single", "pan": 30, "velocity_sense_depth": 80, "velocity_sense_offset": 70, "cc1_controller": 20, "cc2_controller": 21}
    held_part = {"polyMode": 0, "assignMode": 0, "pan": 30, "velocitySenseDepth": 80, "velocitySenseOffset": 70, "cc1": 20, "cc2": 21}
    scale = [*range(-6, 6)]
    mixed = {"level": 90, "pan": 20, "to_reverb": 30, "to_chorus": 31, "assign_group": 7, "note_off": True, "note_on": False}
    held_mixed = {"level": 90, "pan": 20, "reverbSend": 30, "chorusSend": 31, "assignGroup": 7, "rxNoteOff": 1, "rxNoteOn": 0}
    key, held_key = {"pitch": 4, "to_delay": 32, **mixed}, {"pitchCoarse": 2, "variationSend": 32, **held_mixed}
    setup, held_setup = {"pitch_coarse": 2, "pitch_fine": 5, "to_variation": 32, **mixed}, {"pitchCoarse": 2, "pitchFine": 5, "variationSend": 32, **held_mixed}
    source = {"source_map": 2, "source_program": 3, "source_key": 41}
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        for track, instrument in (("Lead", 73), ("Drums", "drums")):
            await ask(empty, "create_track", track=track, instrument=instrument)
            await write(empty, track)
        for system, reset, table, more, held_more, kit, keys, held_keys in (
            # The wheel's depth on LFO1 is the modulation depth range to the engine, in steps of 5 cents
            ("gs", "gs_reset", PART_SETTINGS, {"scale_tuning": scale, "eq": False, "efx": True, "modulation_to_lfo1_pitch": 20},
             {"scale_tuning": scale, "eqEnabled": 0, "efxAssign": 1, "modulationDepth": 100}, "gs_map", key, held_key),
            ("xg", "xg_on", XG_PART_SETTINGS, {"dry_level": 100}, {"dryLevel": 100}, "xg_setup", setup, held_setup),
        ):
            controls = {name: 1 + n % 24 for n, name in enumerate(table) if "_to_" in name and name not in more}
            given = {**part, **more, **controls}
            assert set(given) == set(table) and set(keys) == set(DRUM_KEY[kit]) and {*key, *source} == set(USER_DRUM_KEY)
            await ask(empty, "set_song_info", system_exclusive=[
                {"section": "A", "bar":1, "message": reset}, {"section": "A", "bar":1, "user_drum_set": {"set": 2, "keys": [{"key": 40, **source, **key}]}}])
            await ask(empty, "set_track", track="Lead", **{system: given})
            await ask(empty, "set_track", track="Drums", system_exclusive=[{"section": "A", "bar":1, "drum_keys": {kit: 1, "keys": [{"key": 40, **keys}]}}])
            view = await bar(empty, 1)
            lead, drums = held(view), held(view, "Drums")
            expected = {**held_part, **held_more, **{f"matrix {name}": value for name, value in controls.items()}}
            assert {name: lead.get(name) for name in expected} == expected
            assert {name: drums.get(f"drum 40 {name}") for name in held_keys} == held_keys
            if system == "gs":
                assert view["synthesizer"]["user_drum_set 2 40 edited"] == {**source, **key}
            await ask(empty, "set_track", track="Lead", unset=[system])


async def check_a_generator_moves_and_is_set_as_the_lookup_says():
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        rows = (await ask(empty, "get_guide", block="generators"))["settings"]
        cutoff, attack = rows["initialFilterFc"], rows["attackVolEnv"]
        await write(empty, parameters=[
            {"nrpn": cutoff["nrpn"], "points": [["1:1:0", 74]]},  # 10 above the sound's own
            {"nrpn": attack["set"]["nrpn"], "points": [["1:1:0", 64 + 100 / 128]]},  # 100 ms
            {"nrpn": cutoff["set"]["nrpn"], "points": [["1:3:0", 0.5]]},  # 64 of its 128 steps of 59 cents from 100 Hz (4335)
        ])
        view = await bar(empty, 1)
        assert at(lane(view, "generator initialFilterFc moved by"), 0) == 10 * cutoff["per_1"]
        assert at(lane(view, "generator attackVolEnv"), 0) == -3986  # 1200 timecents a halving below a second
        assert at(lane(view, "generator initialFilterFc"), 2 * Q) == 4335 + 59 * 64


async def check_a_kit_two_soundfonts_number_alike_is_each_tracks_own_and_a_user_kits_keys_go_by_number():
    # A kit at program 25 in both soundfonts, one at program 40 in the second alone. A track that chose a kit plays it
    # from the soundfont it chose; one whose soundfont has none at its number gets the engine's choice; and a user drum
    # set's keys name no soundfont. What was written never says which: the reads give what the engine selected.
    async with project() as empty:
        folder = await install(empty, (*SOUNDS, ("Main Room", 8, 128), ("Main Dance", 25, 128), ("Main XG Dance", 25, 127)))
        (folder / "Other.sf2").write_bytes(await bank((
            ("Other Kit", 0, 128), ("Other Room", 8, 128), ("Other Dance", 25, 128), ("Other Brush", 40, 128), ("Other XG Dance", 25, 127),
        )))
        await start(empty, 1, bpm=120)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "user_drum_set": {"set": 1, "keys": [
            {"key": 38, "source_program": 25, "source_key": 40}, {"key": 42, "source_program": 40, "source_key": 42},
        ]}}])
        for track, program, chosen in (("Main", 25, {}), ("Other", 25, {"soundfont": "Other.sf2"}), ("Absent", 40, {}), ("Set", 64, {})):
            await ask(empty, "create_track", track=track, instrument={"program": program, "drums": True}, **chosen)
            await write(empty, track, notes=[{"position": f"1:{beat}:0", "pitch": key, "duration": "8n"} for beat, key in enumerate((36, 38, 42), 1)])

        view, song = await bar(empty, 1), await studio(empty)
        selected = {"Main": ("Main Dance", DEFAULT), "Other": ("Other Dance", "Other.sf2"), "Absent": ("Other Brush", "Other.sf2")}
        for track, expected in selected.items():
            row = sound(view, track)
            assert (row["name"], row["soundfont"]) == expected, track
            alone = (await play(empty, channel=part_of(song, track)))[0]["sound"]
            assert (alone["name"], alone["soundfont"]) == expected, track
        own = sound(view, "Set")
        assert own["program"] == 64 and own["drums"] is True and "soundfont" not in own

        struck = (await performed(empty, 1))["user_drum_keys"]
        assert list(struck) == ["Set"]
        assert [(row["position"], row["program"], row["key"], row["sound"]["name"], row["sound"]["soundfont"], row["source_key"]) for row in struck["Set"]] == [
            ("1:1:0", 64, 36, "House Kit", DEFAULT, 36), ("1:2:0", 64, 38, "Main Dance", DEFAULT, 40), ("1:3:0", 64, 42, "Other Brush", "Other.sf2", 42),
        ]

        # A second track plays the same set with its keys moved by two: what it strikes as 36 is the set's 38. It is told
        # for that track alone, once for the two notes, and the page is given the same.
        await ask(empty, "create_track", track="Moved", instrument={"program": 64, "drums": True})
        await ask(empty, "set_track", track="Moved", synthesizer={"key_shift": 2})
        await write(empty, "Moved", notes=[{"position": f"1:{beat}:0", "pitch": 36, "duration": "8n"} for beat in (1, 2)])
        both = (await performed(empty, 1))["user_drum_keys"]
        assert both["Set"] == struck["Set"]
        (key,), row = both["Moved"], track_row(await studio(empty), "Moved")
        assert (key["position"], key["struck"], key["key"], key["sound"]["name"], key["source_key"], key["zones"]) == ("1:1:0", 36, 38, "Main Dance", 40, True)
        assert row["user_drum_keys"] == [{"name": "user drum set 1 key 36 as key 38", "part": row["channel"] - 1, "points": [[0, f"Main Dance key 40 of {DEFAULT}"]]}]

        # In XG a kit is asked for by bank 127. Kits the soundfonts keep at that bank are each track's own, and the RMIDI
        # file, one soundfont, moves one of the two. Kits kept at SF2's drum bank are what the engine falls back to,
        # by program alone, naming no soundfont: the read says which file's kit it took.
        for track in ("Absent", "Set", "Moved"):
            await ask(empty, "delete_track", track=track)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": "xg_on"}])

        async def in_xg(program):
            for track, chosen in (("Main", {}), ("Other", {"soundfont": "Other.sf2"})):
                await ask(empty, "set_track", track=track, instrument={"program": program, "bank": 127, "drums": True}, **chosen)
            view = await bar(empty, 1)
            assert view["synthesizer"]["system"] == "xg"
            return [(row["name"], row["soundfont"], row["drums"]) for row in (sound(view, "Main"), sound(view, "Other"))]

        assert await in_xg(25) == [("Main XG Dance", DEFAULT, True), ("Other XG Dance", "Other.sf2", True)]
        said, file = await rmidi_file(empty)
        moved, = said["moves"]
        assert file and moved["from"] == {"program": 25, "bank": 127, "bank_lsb": 0}
        assert moved["to"]["bank"] == 127 and moved["to"]["program"] != 25
        assert await in_xg(8) == [("Main Room", DEFAULT, True), ("Main Room", DEFAULT, True)]


async def check_a_kit_chosen_by_name_is_its_own_files_in_every_system_and_no_file_claims_one_it_does_not_play():
    # Two files keep a kit at program 8 of SF2's drum bank, which no bank select names. In XG and General MIDI 2 the
    # numbers sent are the same for both, so only the choice itself says whose kit a track plays. A file alone has the
    # numbers and no choice: it plays the kit where they reach one, and is refused with that reason where they do not.
    async with project() as empty:
        folder = await install(empty, (*SOUNDS, ("Main Room", 8, 128)))
        (folder / "Other.sf2").write_bytes(await bank((("Other Kit", 0, 128), ("Other Room", 8, 128))))
        await start(empty, 2, bpm=120)
        await ask(empty, "create_track", track="Air", instrument=73)
        await ask(empty, "create_track", track="Other", instrument="Other Room", soundfont="Other.sf2")
        for track, key in (("Air", 64), ("Other", 38)):
            await write(empty, track, notes=[{"position": "1:1:0", "pitch": key, "duration": "4n"}])

        async def kits(system, tracks):
            """What each of ``tracks`` holds after the reset ``system``, the same from the performed read and the player."""
            await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": system}])
            view, song = await bar(empty, 1), await studio(empty)
            read = [(row["name"], row["soundfont"], row["drums"]) for row in (sound(view, track) for track in tracks)]
            alone = [(await play(empty, channel=part_of(song, track)))[0]["sound"] for track in tracks]
            assert [(row["name"], row["soundfont"]) for row in alone] == [row[:2] for row in read]
            return read

        async def refused():
            status, data, _ = await request(empty, "rmidi")
            why = json.loads(data)["error"]
            assert (status, why["code"]) == (400, "NOT_AVAILABLE") and "bank" in why["message"], why
            return {(row["track"], row["sound"], row["soundfont"]) for row in why["affected"]}

        # The other file is here for a flute alone. Channel 10 is a drum part in XG whatever bank it is sent
        assert await kits("xg_on", ["Other"]) == [("Other Room", "Other.sf2", True)]
        said, file = await rmidi_file(empty)
        assert file and said["moves"] == []

        await ask(empty, "create_track", track="Main", instrument="Main Room")
        await write(empty, "Main", notes=[{"position": "1:1:0", "pitch": 38, "duration": "4n"}])
        both = [("Main Room", DEFAULT, True), ("Other Room", "Other.sf2", True)]
        for track in ("Main", "Other"):
            await ask(empty, "set_track", track=track, system_exclusive=[
                {"section": "A", "bar":2, "settings": {"gs": {"velocity_sense_offset": 70}, "xg": {"velocity_sense_depth": 82}}}])

        async def later(xg=False):
            """What both hold in bar 2, where an entry changed other settings of theirs and named no drum part. Main, on the
            later channel, has the default file's kit, so one selected anew from that file would look the same: that the entry
            sends no drum part is read from its bytes (``tests/test_system_exclusive.py``)."""
            view = await bar(empty, 2)
            for track in ("Main", "Other"):
                assert at(lane(view, "velocitySenseOffset", track), 4 * Q) == 70
                assert not xg or at(lane(view, "velocitySenseDepth", track), 4 * Q) == 82
            return [(row["name"], row["soundfont"], row["drums"]) for row in (sound(view, track) for track in ("Main", "Other"))]

        assert await kits("gs_reset", ["Main", "Other"]) == both == await later()
        assert await kits("xg_on", ["Main", "Other"]) == both == await later(xg=True)
        assert await refused() == {("Main", "Main Room", DEFAULT)}
        assert await kits("gm2_on", ["Main", "Other"]) == both == await later()
        assert await refused() == {("Main", "Main Room", DEFAULT), ("Other", "Other Room", "Other.sf2")}

        # General MIDI 2 ignores the NRPN of a drum's pitch and takes the drum map's: two semitones down, in halves
        await write(empty, "Other", notes=[{"position": "1:1:0", "pitch": 38, "duration": "4n"}], parameters=[{"nrpn": [24, 38], "points": [["1:1:0", 70]]}])
        await ask(empty, "set_track", track="Other", system_exclusive=[{"section": "A", "bar":1, "drum_keys": {"gs_map": 1, "keys": [{"key": 38, "pitch": -4}]}}])
        assert at(lane(await bar(empty, 1), "drum 38 pitchCoarse", "Other"), 0) == -2


async def check_a_file_plays_a_kit_chosen_by_name_where_it_can_and_names_only_the_kits_it_would_lose():
    # What else the file holds decides, and that is more than the tracks play: the receiver's sixteen parts start on
    # program 0, so a song on a soundfont with a piano there has that piano in its file, before any kit at the drum bank.
    async def adds(song, track, instrument, key=38):
        await ask(song, "create_track", track=track, instrument=instrument)
        await write(song, track, notes=[{"position": "1:1:0", "pitch": key, "duration": "4n"}])

    async def lost(song):
        status, data, _ = await request(song, "rmidi")
        why = json.loads(data)["error"]
        assert (status, why["code"]) == (400, "NOT_AVAILABLE"), why
        return [(row["track"], row["sound"]) for row in why["affected"]]

    async with project() as mixed:
        await install(mixed, (*SOUNDS, ("Room", 8, 128)))  # its kit at program 0 is the House Kit
        await start(mixed, 1, bpm=120)
        await ask(mixed, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": "gm2_on"}])
        await adds(mixed, "Drums", "Room")
        assert await lost(mixed) == [("Drums", "Room")]
        await adds(mixed, "Kit", "House Kit")
        assert await lost(mixed) == [("Drums", "Room"), ("Kit", "House Kit")]
        # In XG channel 10 asks for its kit by a drum bank and has it. Another track with the same kit does not.
        await ask(mixed, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": "xg_on"}])
        await ask(mixed, "set_track", track="Kit", instrument="Room")
        await adds(mixed, "Air", 73, key=64)
        assert await lost(mixed) == [("Kit", "Room")]

    # A soundfont of kits alone: the first of them is the file's first sound, and only that one is played.
    async with project() as kits:
        await install(kits, (("Basic", 0, 128), ("Room", 8, 128)))
        await start(kits, 1, bpm=120)
        await ask(kits, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": "gm2_on"}])
        await adds(kits, "Drums", "Basic")
        said, file = await rmidi_file(kits)
        assert (unpack_rmidi(file)[1], said["moves"]) == ({(0, 128): "Basic"}, [])
        await adds(kits, "Kit", "Room")
        assert await lost(kits) == [("Kit", "Room")]


async def check_a_drum_key_reaches_only_tracks_its_answer_names_until_a_reset():
    # The engine keeps one map number for GS's drum maps and XG's drum setups: a key set through one reaches a part put
    # on the same number through the other, and one that starts there. The answer reads what is written: after a reset the
    # performed read alone says whom a key reaches.
    async with project() as empty:
        await install(empty)
        await start(empty, 2, bpm=120)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": "xg_on"}])
        chosen = {"First": {}, "Setup": {"xg": {"part_mode": "drum_setup1"}}, "Map": {"gs": {"drum_map": 2}}, "Own": {"gs": {"drum_map": 1}}}
        for track, settings in chosen.items():
            await ask(empty, "create_track", track=track, instrument="drums", **settings)
            await write(empty, track, notes=[{"position": "1:1:0", "pitch": 38, "duration": "4n"}])
        for writer, kit, number, key, reached in (
            ("Map", "gs_map", 2, 38, ["First", "Setup", "Map"]), ("Setup", "xg_setup", 1, 40, ["First", "Setup", "Map"]), ("Own", "gs_map", 1, 42, ["Own"]),
        ):
            made = await ask(empty, "set_track", track=writer, system_exclusive=[{"section": "A", "bar":2, "drum_keys": {kit: number, "keys": [{"key": key, "note_on": False}]}}])
            view, name = await bar(empty, 2), f"drum {key} rxNoteOn"
            silent = [track for track in chosen if held(view, track).get(name) is not None and at(lane(view, name, track), 4 * Q) == 0]
            assert silent == reached and set(reached) <= set(made["shared_addresses"][f"{kit} {number}"])

    async with project() as empty:
        await install(empty)
        await start(empty, 3, bpm=120)
        for track, number in (("First", 2), ("Writer", 1)):
            await ask(empty, "create_track", track=track, instrument="drums", gs={"drum_map": number})
        await ask(empty, "set_track", track="Writer", system_exclusive=[{"section": "A", "bar":3, "drum_keys": {"gs_map": 1, "keys": [{"key": 38, "note_on": False}]}}])

        async def read():
            """The tracks the answer names, and in bar 3 the map the first track's part holds and its key 38's switch."""
            named = (await ask(empty, "get_state", detail="track", track="Writer"))["shared_addresses"]
            part = held(await bar(empty, 3), "First")
            return named, part.get("drumMap"), part.get("drum 38 rxNoteOn")

        assert await read() == ({"gs_map 1": ["Writer"]}, 2, None)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":2, "message": "gs_reset"}])
        assert await read() == ({"gs_map 1": ["Writer"]}, 1, 0)
