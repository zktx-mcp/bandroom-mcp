"""The MIDI check and a soundfont's playable keys where the engine runs: what the receiver decided of the song's notes and
controllers, told at the written items, and the keys the chosen sounds have zones for. What the messages alone tell is the
pytest test of ``tests/test_midi_checks.py``."""

from __future__ import annotations

import bandroom.engine as engine
from bandroom import host
from bandroom.core.checks import BY_ENGINE, BY_MESSAGES

from .engine import out_of_time, replaced
from .harness import DEFAULT, ask, bank, install, project, refusal, start, write

RANGE = ((43, 84 << 8 | 36),)  # the bank's keys: C2 to C6 (SF2 keyRange)


async def two_sections(session) -> None:
    """A and B of two bars each, and a flute with nothing written."""
    await ask(session, "set_structure", sections=[{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], order=["A", "B"])
    await ask(session, "create_track", track="Lead", instrument=73)


async def check_each_decision_of_the_synthesizer_is_told_at_the_item_it_comes_from():
    async with project() as empty:
        await install(empty, generators=RANGE)
        await two_sections(empty)
        await write(empty, notes=[
            {"position": "1:1:0", "pitch": 96, "duration": "4n"},  # above the sound's keys
            {"position": "1:2:0", "pitch": 72, "duration": "2n"},  # all notes off in its middle
            {"position": "2:4:0", "pitch": 60, "duration": 960},  # held a beat into B
        ])
        await write(empty, section="B", notes=[],
                    controllers=[{"controller": "expression", "shape": "step", "points": [["1:1:0", 40], ["1:1:240", 60]]}],
                    key_pressure=[{"pitch": 64, "shape": "step", "points": [["2:2:0", 50], ["2:2:240", 70]]}])
        await ask(empty, "set_track", track="Lead", mode_messages=[{"section": "A", "bar": 1, "beat": 3, "message": "all_notes_off"}], channel_messages=[
            *({"section": "A", "bar": 2, "controller": number, "value": 0} for number in (101, 100)), {"section": "B", "bar": 2, "controller": 6, "value": 12},
            *({"section": "B", "bar": 2, "beat": 2, "controller": number, "value": 127} for number in (101, 100)), {"section": "B", "bar": 2, "beat": 2, "controller": 6, "value": 1},
        ])
        told = await ask(empty, "check_midi")
        found = {kind: finding["found"] for kind, finding in told["findings"].items()}
        assert set(found) == set(BY_ENGINE) - {"soundfont"} and "not_checked" not in told and "lacking" not in told
        assert told["checked"] == [*BY_MESSAGES, *BY_ENGINE]

        silent, = found["silent"]
        assert (silent["at"], silent["why"], silent["looked_up"]["preset"], silent["looked_up"]["key"]) == ("1:1:0", "no_zone", "Air Flute", 96)
        ended, = found["ended_early"]
        assert (ended["at"], ended["why"], ended["by"]["at"], ended["by"]["item"]["in"]) == ("1:2:0", "allNotesOff", "1:3:0", "mode_messages")
        reached, = found["reaches_held_note"]  # the curve once, at its first value, with how many of its values do
        assert (reached["at"], reached["item"]["section"], [note["at"] for note in reached["held"]], reached["messages"]) == ("3:1:0", "B", ["2:4:0"], 2)
        unheld, = found["no_key_held"]
        assert (unheld["at"], unheld["item"]["in"], unheld["messages"]) == ("4:2:0", "key_pressure", 2)
        apart, nothing = found["data_entry"]
        assert (apart["at"], apart["parameter"], apart["changed"], [one["at"] for one in apart["selected_by"]]) == ("4:1:0", "RPN 0/0", True, ["2:1:0", "2:1:0"])
        assert (nothing["at"], nothing["parameter"], nothing["changed"]) == ("4:2:0", None, False) and "selected_by" not in nothing
        assert {row["part"] for rows in found.values() for row in rows} == {0}

        assert set((await ask(empty, "check_midi", bars="1"))["findings"]) == {"silent", "ended_early"}
        await ask(empty, "patch_midi", edits=[{"delete": silent["item"]}])  # the item it names is the one to edit
        assert "silent" not in (await ask(empty, "check_midi"))["findings"]


async def check_ordinary_playing_is_no_finding():
    # A pedal holds the notes past their note-offs and the key is struck again under it, and a curve moves with its own
    # section's notes: nothing the synthesizer decides there differs from what is written.
    async with project() as empty:
        await install(empty, generators=RANGE)
        await two_sections(empty)
        for section in ("A", "B"):
            await write(empty, section=section, notes=[{"position": at, "pitch": 60, "duration": "4n"} for at in ("1:1:0", "1:2:0", "2:1:0")], controllers=[
                {"controller": "sustain", "shape": "step", "points": [["1:1:0", 127], ["2:3:0", 0]]}, {"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 100]]},
            ], key_pressure=[{"pitch": 60, "points": [["1:1:0", 30], ["2:1:240", 80]]}])  # its first value is sent before the note that takes it
        told = await ask(empty, "check_midi")
        assert told["findings"] == {} and "not_checked" not in told


async def check_a_note_is_told_as_ended_early_by_where_it_is_written_to_end():
    # All notes off lets go of a key the pedal holds on, so its note ends with the pedal: after the note's written end it is
    # no finding, before it one, whatever the synthesizer names as the reason.
    async with project() as empty:
        await install(empty, generators=RANGE)
        await two_sections(empty)
        await ask(empty, "set_track", track="Lead", mode_messages=[{"section": "A", "bar": 1, "beat": 4, "message": "all_notes_off"}])
        for lifted, early in (("2:4:0", []), ("2:1:0", [("1:3:0", "2:1:0", "controllers")])):  # the note is written to end at 2:2:0
            await write(empty, notes=[{"position": "1:3:0", "pitch": 60, "duration": 1440}],
                        controllers=[{"controller": "sustain", "shape": "step", "points": [["1:1:0", 127], [lifted, 0]]}])
            found = (await ask(empty, "check_midi"))["findings"]
            assert set(found) == ({"ended_early"} if early else set()), lifted
            assert [(row["at"], row["by"]["at"], row["by"]["item"]["in"]) for row in found.get("ended_early", {"found": []})["found"]] == early


async def check_a_note_another_track_ends_is_found_where_it_ends_and_where_it_starts():
    # Each track where it does something, and both where the note is cut; not the other track in the bar only the note is in.
    async with project() as empty:
        await install(empty, generators=RANGE)
        await two_sections(empty)
        await ask(empty, "create_track", track="Control", instrument=73, channel=1, instrument_at_start=False)
        await write(empty, notes=[{"position": "2:4:0", "pitch": 60, "duration": 1440}])
        await ask(empty, "set_track", track="Control", mode_messages=[{"section": "B", "bar": 1, "beat": 2, "message": "all_sound_off"}])
        for track, bars, told in (("Lead", "2", 1), ("Lead", "3", 1), ("Control", "2", 0), ("Control", "3", 1), ("Lead", "4", 0), ("Control", "4", 0)):
            found = (await ask(empty, "check_midi", track=track, bars=bars))["findings"]
            assert len(found.get("ended_early", {"found": []})["found"]) == told, (track, bars)
            assert not told or [(row["at"], row["by"]["at"]) for row in found["ended_early"]["found"]] == [("2:4:0", "3:2:0")]


async def check_a_message_that_changes_nothing_is_not_told_as_a_change():
    # A pedal holds a note whose own note-off has come when all notes off arrives: it was not ended early. A reset of
    # controllers that all stand at what it sets, and an increment of no parameter, leave the held note's part as it was.
    async with project() as empty:
        await install(empty, generators=RANGE)
        await two_sections(empty)
        await write(empty, notes=[{"position": "1:1:0", "pitch": 60, "duration": "4n"}], controllers=[{"controller": "sustain", "shape": "step", "points": [["1:1:0", 127], ["2:1:0", 0]]}])
        await ask(empty, "set_track", track="Lead", mode_messages=[{"section": "A", "bar": 1, "beat": 3, "message": "all_notes_off"}])
        assert (await ask(empty, "check_midi"))["findings"] == {}

        await write(empty, notes=[{"position": "2:4:0", "pitch": 60, "duration": 960}])
        there = {"section": "B", "bar": 1}
        await ask(empty, "set_track", track="Lead", mode_messages=[{**there, "message": "reset_all_controllers"}], channel_messages=[{**there, "controller": 96, "value": 0}])
        step, = (found := (await ask(empty, "check_midi"))["findings"])["data_entry"]["found"]
        assert set(found) == {"data_entry"} and (step["at"], step["parameter"], step["step"], step["changed"]) == ("3:1:0", None, True, False)


async def check_data_entry_is_told_with_the_selection_it_takes_wherever_that_stands():
    # Nothing is sent between the selection and the values: one follows it in the same section, one in the next.
    async with project() as empty:
        await install(empty, generators=RANGE)
        await two_sections(empty)
        await ask(empty, "set_track", track="Lead", channel_messages=[
            {"section": "A", "bar": 1, "controller": 99, "value": 1}, {"section": "A", "bar": 1, "controller": 98, "value": 8}, {"section": "A", "bar": 1, "controller": 6, "value": 60},
            {"section": "A", "bar": 2, "controller": 6, "value": 70}, {"section": "B", "bar": 1, "controller": 6, "value": 80},
        ])
        rows = (await ask(empty, "check_midi"))["findings"]["data_entry"]["found"]  # not the value beside its selection
        assert [(row["at"], row["parameter"], {one["at"] for one in row["selected_by"]}) for row in rows] == [("2:1:0", "NRPN 1/8", {"1:1:0"}), ("3:1:0", "NRPN 1/8", {"1:1:0"})]


async def check_drum_values_reach_only_the_held_rhythm_key():
    async with project() as empty:
        await install(empty)
        await two_sections(empty)
        await ask(empty, "create_track", track="Kit", instrument="drums")
        for track in ("Lead", "Kit"):
            await write(empty, track, notes=[{"position": "2:4:0", "pitch": 38, "duration": 1440}])
            await ask(empty, "set_track", track=track, channel_messages=[
                {"section": "B", "bar": 1, "tick": tick, "controller": number, "value": value}
                for tick, number, value in [(0, 99, 26), (0, 98, 38), (0, 6, 55), (12, 6, 55), (24, 98, 42), (36, 6, 55), (48, 98, 38), (60, 6, 70)]])
        await ask(empty, "create_track", track="Bus", channel=10, instrument=73, instrument_at_start=False)
        await write(empty, "Bus", section="B", notes=[], parameters=[{"nrpn": [26, 38], "points": [["1:1:80", 80]]}])
        found = (await ask(empty, "check_midi"))["findings"]
        assert [(row["at"], row["part"]) for row in found["reaches_held_note"]["found"]] == [("3:1:0", 9), ("3:1:60", 9), ("3:1:80", 9)]
        assert [(row["at"], row["changed"]) for row in found["data_entry"]["found"] if row["part"] == 9] == [("3:1:12", False), ("3:1:36", True), ("3:1:60", True)]


async def check_parameter_sources_expire_when_the_receiver_resets():
    for reset in ("reset_all_controllers", "gs_reset", None):
        async with project() as empty:
            await install(empty)
            await two_sections(empty)
            await ask(empty, "set_track", track="Lead", bend_range=12)
            await ask(empty, "create_track", track="Bus", channel=1, instrument=73, instrument_at_start=False)
            if reset == "gs_reset":
                await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar": 2, "message": reset}])
            elif reset:
                await ask(empty, "set_track", track="Lead", mode_messages=[{"section": "A", "bar": 2, "message": reset}])
            await ask(empty, "set_track", track="Bus", channel_messages=[
                {"section": "B", "bar": 1, "tick": tick, "controller": number, "value": value}
                for tick, number, value in [(0, 6, 3), (12, 100, 5), (24, 6, 5), (36, 101, 0), (48, 6, 7)]])
            rows = (await ask(empty, "check_midi", bars="3"))["findings"]["data_entry"]["found"]
            assert [row["parameter"] for row in rows] == [None, "RPN 127/5", "RPN 0/5"]
            sources = [[one["at"] for one in row.get("selected_by", [])] for row in rows]
            assert sources == ([[], ["3:1:12"]] if reset else [["1:1:0", "1:1:0"], ["1:1:0", "3:1:12"]]) + [["3:1:36", "3:1:12"]]
            if reset:
                assert "data_entry" not in (await ask(empty, "check_midi", track="Lead", bars="3"))["findings"]


async def check_the_bars_asked_and_first_reach_every_occurrence():
    async with project() as empty:
        await install(empty, generators=RANGE)
        await start(empty, 4)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty, notes=[{"position": f"4:{1 + n // 8}:{n % 8 * 60}", "pitch": 96, "duration": 30} for n in range(25)],
                    key_pressure=[{"pitch": 64, "shape": "step", "points": [["2:1:0", 50], ["3:1:0", 70]]}])
        whole, = (await ask(empty, "check_midi"))["findings"]["no_key_held"]["found"]
        third, = (await ask(empty, "check_midi", bars="3"))["findings"]["no_key_held"]["found"]
        assert [(row["at"], row["messages"]) for row in (whole, third)] == [("2:1:0", 2), ("3:1:0", 1)]
        silent = (await ask(empty, "check_midi"))["findings"]["silent"]
        rest = (await ask(empty, "check_midi", first=silent["next"]))["findings"]["silent"]
        assert (silent["count"], rest["count"], len(silent["found"]) + len(rest["found"])) == (25, 25, 25) and "next" not in rest
        assert len({row["at"] for row in (*silent["found"], *rest["found"])}) == 25


async def check_a_silent_note_tells_the_key_its_sound_was_looked_up_with():
    async with project() as empty:
        await install(empty, generators=RANGE)
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument=73, coarse_tuning=12)
        # below the sound's keys as written and inside them an octave up; the other way round
        await write(empty, notes=[{"position": "1:1:0", "pitch": 34, "duration": "4n"}, {"position": "1:2:0", "pitch": 74, "duration": "4n"}])
        silent, = (await ask(empty, "check_midi"))["findings"]["silent"]["found"]
        assert (silent["at"], silent["why"], silent["looked_up"]["key"]) == ("1:2:0", "no_zone", 86)


async def check_a_lost_soundfont_and_a_failed_run_are_told_apart():
    async with project() as empty:
        folder = await install(empty)
        (folder / "Other.sf2").write_bytes(await bank())
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await ask(empty, "create_track", track="Grand", instrument=0, soundfont="Other.sf2")
        for track in ("Lead", "Grand"):
            await write(empty, track)
        (folder / "Other.sf2").unlink()
        told = await ask(empty, "check_midi")
        assert [(row["track"], row["code"]) for row in told["lacking"]] == [("Grand", "SOUNDFONT_MISSING")]
        assert [(row["item"]["track"], row["why"], row["sound_of"]) for row in told["findings"]["silent"]["found"]] == [("Grand", "soundfont", "Grand")]
        lead = await ask(empty, "check_midi", track="Lead")
        assert lead["findings"] == {} and "lacking" not in lead

        with replaced(engine, "_CHECKED", {}), replaced(host, "run", out_of_time([])):
            failed = await ask(empty, "check_midi")
        assert (failed["not_checked"]["kinds"], failed["not_checked"]["why"]["code"]) == (list(BY_ENGINE), "ENGINE_FAILED")
        assert failed["checked"] == list(BY_MESSAGES) and failed["findings"] == {}


async def check_the_keys_of_a_sound_are_those_the_engine_finds_zones_for():
    async with project() as empty:
        await install(empty, generators=RANGE)
        flute, = (await ask(empty, "get_sounds", program=73, keys=True))["sounds"]
        assert flute == {"name": "Air Flute", "program": 73, "bank": 0, "general_midi": "Flute", "keys": [{"from": "C2", "to": "C6"}]}
        house = {sound["name"]: sound["keys"] for sound in (await ask(empty, "get_sounds", search="House", keys=True))["sounds"]}
        assert house == {"House Piano": [{"from": "C2", "to": "C6"}], "House Kit": [{"from": 36, "to": 84}]}  # a kit's keys by number
        assert "keys" not in (await ask(empty, "get_sounds", program=73))["sounds"][0]
        with replaced(host, "run", out_of_time([])):
            failed = await refusal(empty, "get_sounds", program=73, keys=True)
        assert failed["code"] == "ENGINE_FAILED" and f"the keys of {DEFAULT}" in failed["message"] and "song" not in failed["message"]  # no song was run
