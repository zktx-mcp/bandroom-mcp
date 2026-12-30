"""The server's engine run, where the engine runs: what the synthesizer holds over a studio performance, read from the
vendored engine, against the tests' own player of it, and the time each run is given. A projection of what was read
alone is the pytest test of ``tests/test_engine.py``."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import bandroom.engine as engine
from bandroom import host
from bandroom.core import exports, views

from ..authority_reads import bar, bar_rows, check_unavailable, sound
from ..support import error
from .harness import BAR, DEFAULT, Q, SOUNDS, ask, bank, install, performed, play, project, refusal, start, studio, tool, write


@contextmanager
def replaced(owner: Any, name: str, value: Any) -> Iterator[None]:
    """``owner.name`` is ``value`` while inside, and what it was after."""
    before = getattr(owner, name)
    setattr(owner, name, value)
    try:
        yield
    finally:
        setattr(owner, name, before)


def out_of_time(given: list[float | None]) -> Any:
    """The engine run's process boundary (``host.run``) stood in for: it notes the time it is given in ``given`` and runs
    out of it at once."""

    async def run(argv, *, input=b"", timeout=None, env=None, cwd=None):
        given.append(timeout)
        return host.Ran(None, "SIGTERM", True, b"", "")

    return run


async def check_the_run_reads_what_an_independent_player_reads_at_each_dispatched_tick():
    runs = []
    engine_run = engine._run

    async def counted(*args):
        runs.append(args)
        return await engine_run(*args)

    async with project() as empty:
        with replaced(engine, "_RUNS", {}), replaced(engine, "_run", counted):  # no run of this performance kept from another check
            await install(empty)
            await start(empty, 2)
            await ask(empty, "create_track", track="Lead", instrument=73)
            await write(empty, notes=[{"position": "1:1:0", "pitch": 60, "duration": "2n"}],
                        controllers=[{"controller": "expression", "shape": "step", "points": [["1:1:0", 40], ["1:3:0", 90], ["2:1:0", 20]]}])
            run = await engine.held(empty["ws"], empty["store"].state)
            states = await play(empty)  # the same studio performance, through a player of the tests' own
            assert run.unavailable is None and run.revision == empty["store"].state["revision"]
            assert [tick for tick, _, _ in run.groups] == sorted(states)
            for tick, _, parts in run.groups:
                assert [int(value) for value in parts[0]["controllers"]] == states[tick]["cc"], tick  # MSB, the LSB a fraction
                made = [s for s in run.selections if s.part == 0 and s.tick <= tick][-1].sound  # the part's last selection
                assert (made["name"], made["program"], made["bank"]) == (states[tick]["sound"]["name"], states[tick]["sound"]["program"], states[tick]["sound"]["bank"])
                assert made["bank_id"] == run.banks[0].id  # the bank it came from, known by its content
            assert {tick: int(parts[0]["controllers"][11]) for tick, _, parts in run.groups if tick in (0, 2 * Q, BAR)} == {0: 40, 2 * Q: 90, BAR: 20}
            # the selection is recorded at the message that made it: the program change of the track's own instrument use
            first = next(s for s in run.selections if s.part == 0 and s.index >= 0)
            lead = empty["store"].state["tracks"]["Lead"]
            use = engine.performance(empty["ws"], empty["store"].state).schedule[first.index].use
            assert (first.tick, first.cause, use.track, use.change, use.instrument) == (0, "program", lead["id"], None, lead["instrument"])
            again = await engine.held(empty["ws"], empty["store"].state)
            assert len(runs) == 1 and again.performance == run.performance and again.groups == run.groups  # one run per performance


async def check_a_song_without_notes_is_read_to_its_end():
    async with project() as empty:
        await install(empty)
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument=73, mix={"volume": 72})
        quiet = await engine.held(empty["ws"], empty["store"].state)
        # nothing sounds, and the song still sends its setup and its End of Track: the run reads them
        assert quiet.performance is not None and quiet.unavailable is None
        end, _, parts = quiet.groups[-1]
        assert end == 2 * BAR and int(parts[0]["controllers"][7]) == 72


async def check_notes_on_a_shared_channel_need_the_sound_the_other_track_selects_there():
    # Echo sends no instrument of its own and plays on Grand's channel, so its notes need Grand's sound. With that
    # soundfont gone the playback is withheld while either track is on, and a mute of the track that selects it alone
    # frees nothing.
    async with project() as empty:
        with replaced(engine, "_RUNS", {}):
            folder = await install(empty)
            (folder / "Other.sf2").write_bytes(await bank())
            await start(empty)
            await ask(empty, "create_track", track="Lead", instrument=73)
            await ask(empty, "create_track", track="Grand", instrument=0, soundfont="Other.sf2", port=2, channel=3)
            await ask(empty, "create_track", track="Echo", instrument=0, port=2, channel=3, instrument_at_start=False)
            for track in ("Lead", "Grand", "Echo"):
                await write(empty, track)
            (folder / "Other.sf2").unlink()
            state = empty["store"].state
            grand, echo = (state["tracks"][name]["id"] for name in ("Grand", "Echo"))
            played = engine.performance(empty["ws"], state)
            run = await engine.held(empty["ws"], state, played)
            assert run.unavailable is None and run.needs == {(0, grand), (0, echo)}
            refused = played.withheld([grand], run.needs)
            assert (refused.code, refused.affected[0]["track"], refused.affected[0]["needed_by"]) == ("SOUNDFONT_MISSING", "Grand", ["Echo"])
            assert played.withheld([grand, echo], run.needs) is None  # Lead plays alone
            rows = {row["track"]: row for row in (await studio(empty))["tracks"]}
            assert {name: [entry["needed"] for entry in row.get("lacking", [])] for name, row in rows.items()} == {"Lead": [], "Grand": [True], "Echo": [True]}


async def check_a_read_that_fails_names_no_track_for_a_lost_sound_and_plays_nothing_in_part():
    # Only the engine's run tells whose notes need Grand's lost sound: here Echo's alone, on Grand's channel. Without a
    # run nothing says so, and a mute of the track that selects the sound is taken for nothing more than that: Play and
    # listen are refused until the read succeeds or every instrument track is off. A song that lacks no sound plays
    # whether or not the read succeeds.
    async with project() as empty:
        with replaced(engine, "_RUNS", {}):
            folder = await install(empty)
            (folder / "Other.sf2").write_bytes(await bank())
            await start(empty)
            await ask(empty, "create_track", track="Grand", instrument=0, soundfont="Other.sf2", port=2, channel=3)
            await ask(empty, "create_track", track="Echo", instrument=0, port=2, channel=3, instrument_at_start=False)
            await ask(empty, "create_track", track="Clean", instrument=73, port=1, channel=1)
            await write(empty, "Echo", notes=[{"position": "1:1:0", "pitch": 60, "duration": "4n"}, {"position": "2:1:0", "pitch": 60, "duration": "4n", "port": 1, "channel": 1}])
            made = host.run

            async def held_fails(argv, **given):  # the reader's run alone, not the audio's
                return await (made if "audio" in argv else out_of_time([]))(argv, **given)

            with replaced(host, "run", held_fails):
                assert (await studio(empty))["playback"]["schedule"]  # no sound is missing: only the read failed
            (folder / "Other.sf2").unlink()
            ids = {name: track["id"] for name, track in empty["store"].state["tracks"].items()}

            async def mute(tracks: list[str], muted: bool) -> None:
                await studio(empty, "mute", {"project": empty["store"].shown, "tracks": [ids[name] for name in tracks], "muted": muted})

            await mute(["Grand"], True)
            with replaced(host, "run", held_fails):
                song = await studio(empty)
                refused = song["playback"]["unavailable"]
                assert (refused["code"], refused["affected"][0]["track"], refused["affected"][0]["needed_by"]) == ("SOUNDFONT_MISSING", "Grand", None)
                assert "not known" in refused["message"] and [[entry["needed"] for entry in row.get("lacking", [])] for row in song["tracks"]] == [[None], [], []]
                assert (await performed(empty, 1))["lacking"][0]["needed_by"] is None
                assert error(await tool(empty, "listen", {"bars": "1-2"}))["code"] == "SOUNDFONT_MISSING"
                await mute(["Echo", "Clean"], True)
                assert (await studio(empty))["playback"]["schedule"]  # no instrument track is left that could need it
                await mute(["Echo", "Clean"], False)
            read = (await studio(empty))["playback"]["unavailable"]  # the read succeeds, and says whose notes they are
            assert read["affected"][0]["needed_by"] == ["Echo"]
            await mute(["Echo"], True)
            assert (await studio(empty))["playback"]["schedule"]


async def check_a_lost_sound_moved_to_another_place_is_another_performance():
    # Setup sends the same numbers twice, once as raw messages and once as a change to a lost sound, and the two change
    # places: the file's bytes stay, and which of them asks for the lost sound does not. Echo's note in bar 1 needs it
    # only afterwards, so what was read of the first performance is not taken for the second.
    async with project() as empty:
        with replaced(engine, "_RUNS", {}):
            folder = await install(empty)
            (folder / "Other.sf2").write_bytes(await bank())
            await start(empty)
            await ask(empty, "create_track", track="Setup", instrument=40, port=2, channel=2)
            await ask(empty, "create_track", track="Echo", instrument=0, port=2, channel=2, instrument_at_start=False)
            await write(empty, "Echo")

            def raw(number: int) -> list[dict[str, Any]]:
                return [{"section": "A", "bar": number, **item} for item in ({"controller": 0, "value": 0}, {"controller": 32, "value": 0}, {"program": 0})]

            change = {"section": "A", "bar": 2, "instrument": 0, "soundfont": "Other.sf2", "midi_instrument_name": ""}
            kept, = (await ask(empty, "set_track", track="Setup", instrument_changes=[change], channel_messages=raw(1)))["instrument_changes"]
            (folder / "Other.sf2").unlink()
            first = engine.performance(empty["ws"], empty["store"].state)
            assert (await engine.held(empty["ws"], empty["store"].state, first)).needs == frozenset()
            await ask(empty, "set_track", track="Setup", instrument_changes=[{**kept, "bar": 1}], channel_messages=raw(2))
            second = engine.performance(empty["ws"], empty["store"].state)
            assert first.midi == second.midi and first.id != second.id
            echo = empty["store"].state["tracks"]["Echo"]["id"]
            assert (await engine.held(empty["ws"], empty["store"].state, second)).needs == {(0, echo)}
            assert (await studio(empty))["playback"]["unavailable"]["affected"][0]["needed_by"] == ["Echo"]


async def check_a_program_change_alone_stays_in_the_lost_bank_until_another_bank_is_selected():
    # Grand's soundfont is gone and its one note is in bar 2, after a program change of its own there. The program change
    # alone chooses in the bank selected last, which is the lost one, so the note still needs it. With a bank select of
    # its own before it, the note plays from the default soundfont, no note needs the lost sound, and the song plays.
    # Late changes to the lost soundfont after its last note, so it needs nothing of it either way.
    async with project() as empty:
        with replaced(engine, "_RUNS", {}):
            folder = await install(empty)
            (folder / "Other.sf2").write_bytes(await bank())
            await start(empty)
            await ask(empty, "create_track", track="Lead", instrument=73)
            await ask(empty, "create_track", track="Grand", instrument=0, soundfont="Other.sf2")
            await write(empty)
            await write(empty, "Grand", notes=[{"position": "2:1:0", "pitch": 60, "duration": "4n"}])
            await ask(empty, "create_track", track="Late", instrument=73)
            await write(empty, "Late")
            await ask(empty, "set_track", track="Late", instrument_changes=[{"section": "A", "bar": 2, "instrument": "House Piano", "soundfont": "Other.sf2"}])
            (folder / "Other.sf2").unlink()
            grand = empty["store"].state["tracks"]["Grand"]["id"]
            program = {"section": "A", "bar": 2, "program": 40}
            for messages, needs in (([program], {(0, grand)}), ([{"section": "A", "bar": 2, "controller": 32, "value": 0}, program], set())):
                await ask(empty, "set_track", track="Grand", channel_messages=messages)
                played = engine.performance(empty["ws"], empty["store"].state)
                run = await engine.held(empty["ws"], empty["store"].state, played)
                assert [entry["track"] for entry in played.lacking] == ["Grand", "Late"]
                assert run.unavailable is None and run.needs == needs, messages
                assert (played.withheld([], run.needs) is None) == (not needs)
                made = [s for s in run.selections if s.part == 1][-1]
                assert (made.tick, made.lacking) == (BAR, 0 if needs else None)
            assert made.sound["name"] == "Solo Bow"


async def check_a_kit_at_an_xg_drum_bank_is_a_drum_kit_to_the_reads_and_found_by_its_bank():
    # A soundfont the engine reads as XG keeps a kit at bank 120, outside its GM/GS drum bank (128). A pitched track
    # asks for that bank: the selection is a drum kit to the engine, which both reads say, while the copy and the
    # sound picker find it at bank 120, not among the soundfont's drum bank.
    async with project() as empty:
        with replaced(engine, "_RUNS", {}):
            await install(empty, (*SOUNDS, ("Native Kit", 0, 120)))
            await start(empty)
            await ask(empty, "create_track", track="Lead", instrument={"program": 0, "bank": 120})
            await write(empty)
            run = await engine.held(empty["ws"], empty["store"].state)
            made = [s for s in run.selections if s.part == 0 and s.index >= 0][-1]
            assert (made.sound["name"], made.sound["bank"], made.sound["drums"], made.sound["drum_kit"]) == ("Native Kit", 120, False, True)
            assert (made.request["program"], made.request["bank"], made.test) == (0, 120, "exact")
            read = sound(await bar(empty, 1))
            assert (read["name"], read["bank"], read["drums"], read["drum_bank"]) == ("Native Kit", 120, True, False)  # role and locator
            shown = [row for row in (await studio(empty))["tracks"] if row["track"] == "Lead"][0]["sounds"][0][1][0]["sound"]
            offered = await studio(empty, f"sounds?soundfont={DEFAULT}")
            native, = [s for s in offered["sounds"] if s["name"] == "Native Kit"]
            # the studio marks it as the picker offers it, and both find it where the file keeps it: the default soundfont's
            # content, program 0 at bank 120, not among the drum kits (the mark's locator, read whole and not as text)
            assert (shown["drums"], shown["drum_bank"]) == (True, False) and shown["mark"] == native["mark"]
            assert json.loads(native["mark"]) == [DEFAULT, offered["sha256"], "Native Kit", 0, False, 120]


async def check_a_track_whose_soundfont_is_gone_is_told_on_its_row_whether_or_not_the_engine_runs():
    # The track's row in the studio's song says why it cannot be played: no sound of its own is held, and the rest of what
    # it sends is. The track whose soundfont is there is held as ever, and the playback is refused while the first is on.
    # An engine run that fails is another matter: it holds nothing of either, and the track that cannot be played is
    # still told, on its row and in the performed read.
    async with project() as empty:
        with replaced(engine, "_RUNS", {}):
            folder = await install(empty)
            (folder / "piano").mkdir()
            (folder / "piano" / "Other.sf2").write_bytes(await bank())
            await start(empty)
            await ask(empty, "create_track", track="Lead", instrument=73)
            await ask(empty, "create_track", track="Grand", instrument=0, soundfont="piano/Other.sf2")
            await write(empty)
            await write(empty, "Grand")
            (folder / "piano" / "Other.sf2").unlink()
            song = await studio(empty)
            rows = {row["track"]: row for row in song["tracks"]}
            assert [entry["code"] for entry in rows["Grand"]["lacking"]] == ["SOUNDFONT_MISSING"]
            assert rows["Grand"]["receivers"] == [[0, [1]]] and rows["Grand"]["lanes"]
            assert [(tick, made["part"], made["sound"], made["sound_reason"]["code"]) for tick, (made,) in rows["Grand"]["sounds"]] == [(0, 1, None, "SOUNDFONT_MISSING")]
            assert "lacking" not in rows["Lead"] and rows["Lead"]["lanes"]
            assert song["held_unavailable"] is None and song["playback"]["unavailable"]["code"] == "SOUNDFONT_MISSING"

            engine._RUNS.clear()  # the run made above is not used again: the next read runs the engine, which fails
            with replaced(host, "run", out_of_time([])):
                song = await studio(empty)
                read = await performed(empty, 1)
            rows = {row["track"]: row for row in song["tracks"]}
            assert song["held_unavailable"]["code"] == read["held_unavailable"]["code"] == "ENGINE_FAILED"
            check_unavailable(song)
            check_unavailable(read)
            assert [entry["code"] for entry in rows["Grand"]["lacking"]] == ["SOUNDFONT_MISSING"] and not rows["Lead"]["lanes"]
            assert [(entry["track"], entry["code"], entry["needed_by"]) for entry in read["lacking"]] == [("Grand", "SOUNDFONT_MISSING", None)]
            assert song["playback"]["unavailable"]["code"] == "SOUNDFONT_MISSING"  # the performance is as it was


async def check_a_performed_read_gives_the_engine_the_time_left_in_its_call_and_the_studio_its_own():
    given: list[float | None] = []  # the time each run is given (``out_of_time``)
    async with project() as empty:
        with replaced(engine, "_RUNS", {}):
            await install(empty)
            await start(empty)
            await ask(empty, "create_track", track="Lead", instrument=73)
            await write(empty)
            with replaced(host, "run", out_of_time(given)):
                for _ in range(2):  # a run that failed is not kept: the next read runs it again, in its own call's time
                    read = await performed(empty, 1)
                    assert read["held_unavailable"]["code"] == "ENGINE_FAILED" and list(bar_rows(read)) == [1]  # the bar still told
                assert len(given) == 2 and all(0 < seconds <= exports.CALL_SECONDS - exports.ASK_MARGIN for seconds in given)
                await engine.held(empty["ws"], empty["store"].state)  # the studio's run, which no tool call bounds
                assert given[2] == engine.TIMEOUT_S
                with replaced(exports, "CALL_SECONDS", exports.ASK_MARGIN):  # no time left in the call for the engine
                    read = await performed(empty, 1)
                    assert read["held_unavailable"]["code"] == "ENGINE_FAILED" and list(bar_rows(read)) == [1] and len(given) == 3  # none started
                    # the common audio output takes no call's time: its run is given its own bound, the studio's time and the
                    # seconds it renders from the song's start (to the end of bar 2, not bar 2's own length); one that has not
                    # ended by then is told as such
                    assert error(await tool(empty, "listen", {"bars": "2"}))["code"] == "ENGINE_FAILED"
                    heard = views.heard_bars(empty["store"].state, "2")
                    assert heard["start"] > 0 and given[3] == engine.TIMEOUT_S + heard["end"]


async def check_a_performed_read_decides_each_track_s_held_series_once_however_many_bars_it_gives():
    decided = []
    decide = views.track_held

    def counted(played, channel):
        decided.append(channel)
        return decide(played, channel)

    async with project() as empty:
        await install(empty)
        await start(empty, 4)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty, controllers=[{"controller": "expression", "points": [["1:1:0", 40], ["3:1:0", 90]]}])
        with replaced(views, "track_held", counted):
            one = await performed(empty, 1)
            assert len(decided) == 1  # the read's one track
            whole = await performed(empty, 1, 4)
            assert len(decided) == 2 and bar_rows(whole)[1] == bar_rows(one)[1]


async def check_expression_is_written_from_what_the_engine_holds_for_the_guide_and_stays_when_the_guide_changes():
    # What a vocal track takes from its guide is what the engine holds for the guide's notes, once: a controller's steps
    # as steps, a key's own bend before the channel's, and each note's velocity. A later curve on the guide changes none
    # of it, and when the engine cannot be run, what would have been read is refused and nothing is written.
    notes = [{"position": "1:1:0", "pitch": 60, "duration": "2n", "velocity": 50}, {"position": "1:3:0", "pitch": 62, "duration": "2n", "velocity": 100}]
    automation = {"bend": [{"shape": "step", "points": [["1:1:0", 1], ["1:3:0", -1]]}], "key_bend": [{"pitch": 62, "shape": "step", "points": [["1:3:0", 0.5]]}]}
    swell = {"from_guide": {"source": "expression", "map": [[0, -240], [100, 0], [127, 40]]}}
    async with project() as empty:
        await install(empty)
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty, notes=notes, controllers=[{"controller": "expression", "shape": "step", "points": [["1:1:0", 40], ["1:2:0", 90], ["1:3:0", 20]]}], **automation)
        await ask(empty, "create_track", track="Verse", kind="vocal")
        melody = (await ask(empty, "get_state", detail="melody", track="Lead"))["melody"]
        await ask(empty, "write_lyrics", track="Verse", text="la la", fit={"track": "Lead", "melody": melody, "syllables": [[3, [1]], [5, [2]]]})
        accent = {"from_guide": {"source": "velocity", "map": [[1, -90], [90, 0], [127, 30]]}}
        await ask(empty, "write_expression", track="Verse", melody=melody, notes=[{"from": 1, "to": 2, "dyn": swell, "bend": {"from_guide": "bend"}, "accent": accent}])
        written = [[1, "1:1:0", {"dyn": [[Q - 1, -144], [Q, -24]], "bend": 100, "accent": -40}], [2, "1:3:0", {"dyn": -192, "bend": 50, "accent": 8}]]
        assert (await ask(empty, "get_state", detail="lyrics", track="Verse"))["expression"]["notes"] == written
        await write(empty, notes=notes, controllers=[{"controller": "expression", "points": [["1:1:0", 100]]}])
        assert (await ask(empty, "get_state", detail="lyrics", track="Verse"))["expression"]["notes"] == written
        before = empty["store"].latest_revision()
        with replaced(engine, "_RUNS", {}), replaced(host, "run", out_of_time([])):
            told = await refusal(empty, "write_expression", track="Verse", melody=melody, notes=[{"notes": 1, "dyn": swell}])
        assert (told["code"], told["where"]) == ("BAD_EXPRESSION", "notes[0].dyn") and empty["store"].latest_revision() == before
