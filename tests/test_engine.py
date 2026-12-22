"""The server's engine run: what the synthesizer holds over a studio performance, read from the vendored engine."""

from __future__ import annotations

import json
import subprocess

import bandroom.engine
from bandroom.core import exports, views
from bandroom.core.held import Held, Selection, series
from bandroom.engine import held

from .authority_reads import bar, bar_rows, performed, sound
from .authority_support import BAR, DEFAULT, SOUNDS, Q, ask, install, play, request, start, studio, track_row, write
from .conftest import error, tool


def test_the_run_reads_what_an_independent_player_reads_at_each_dispatched_tick(empty, monkeypatch):
    monkeypatch.setattr("bandroom.engine._RUNS", {})  # no run of this performance kept from another test
    runs = []
    engine_run = bandroom.engine._run
    monkeypatch.setattr("bandroom.engine._run", lambda *args: runs.append(args) or engine_run(*args))
    install(empty)
    start(empty, 2)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty, notes=[{"position": "1:1:0", "pitch": 60, "duration": "2n"}],
          controllers=[{"controller": "expression", "shape": "step", "points": [["1:1:0", 40], ["1:3:0", 90], ["2:1:0", 20]]}])
    run = held(empty["ws"], empty["store"].state)
    states = play(empty)  # the same studio performance, through a player of the tests' own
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
    use = run.uses[first.index]
    assert (first.tick, first.cause, use.track, use.change, use.instrument) == (0, "program", lead["id"], None, lead["instrument"])
    again = held(empty["ws"], empty["store"].state)
    assert len(runs) == 1 and again.performance == run.performance and again.groups == run.groups  # one run per performance


def test_a_song_without_notes_is_read_to_its_end_and_without_a_performance_the_run_says_why(empty):
    install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=73, mix={"volume": 72})
    quiet = held(empty["ws"], empty["store"].state)
    # nothing sounds, and the song still sends its setup and its End of Track: the run reads them
    assert quiet.performance is not None and quiet.unavailable is None
    end, _, parts = quiet.groups[-1]
    assert end == 2 * BAR and int(parts[0]["controllers"][7]) == 72
    for i in range(16):
        ask(empty, "create_track", track=f"Part {i}", instrument=40)
        write(empty, f"Part {i}")
    refused = held(empty["ws"], empty["store"].state)
    assert refused.performance is None and refused.unavailable["code"] == "TOO_MANY_TRACKS" and not refused.groups


def test_a_kit_at_an_xg_drum_bank_is_a_drum_kit_to_the_reads_and_found_by_its_bank(empty, monkeypatch):
    # A soundfont the engine reads as XG keeps a kit at bank 120, outside its GM/GS drum bank (128). A pitched track
    # asks for that bank: the selection is a drum kit to the engine, which both reads say, while the copy and the
    # sound picker find it at bank 120, not among the soundfont's drum bank.
    monkeypatch.setattr("bandroom.engine._RUNS", {})
    install(empty, (*SOUNDS, ("Native Kit", 0, 120)))
    start(empty)
    ask(empty, "create_track", track="Lead", instrument={"program": 0, "bank": 120})
    write(empty)
    run = held(empty["ws"], empty["store"].state)
    made = [s for s in run.selections if s.part == 0 and s.index >= 0][-1]
    assert (made.sound["name"], made.sound["bank"], made.sound["drums"], made.sound["drum_kit"]) == ("Native Kit", 120, False, True)
    assert (made.request["program"], made.request["bank"], made.test) == (0, 120, "exact")
    read = sound(bar(empty, 1))
    assert (read["name"], read["bank"], read["drums"], read["drum_bank"]) == ("Native Kit", 120, True, False)  # role and locator
    shown = track_row(studio(empty))["sounds"][0][1][0]["sound"]
    offered = studio(empty, f"sounds?soundfont={DEFAULT}")
    native, = [s for s in offered["sounds"] if s["name"] == "Native Kit"]
    # the studio marks it as the picker offers it, and both find it where the file keeps it: the default soundfont's
    # content, program 0 at bank 120, not among the drum kits (the mark's locator, read whole and not as text)
    assert (shown["drums"], shown["drum_bank"]) == (True, False) and shown["mark"] == native["mark"]
    assert json.loads(native["mark"]) == [DEFAULT, offered["sha256"], "Native Kit", 0, False, 120]


def test_a_performed_read_gives_the_engine_the_time_left_in_its_call_and_the_studio_its_own(empty, monkeypatch):
    # The run's process boundary is stood in for: it notes the time it is given and runs out of it at once.
    monkeypatch.setattr("bandroom.engine._RUNS", {})
    install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty)
    given = []

    def out_of_time(command, *, timeout, **options):
        given.append(timeout)
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(bandroom.engine, "_node", lambda why=None: "node")
    monkeypatch.setattr(bandroom.engine.subprocess, "run", out_of_time)
    for _ in range(2):  # a run that failed is not kept: the next read runs it again, in its own call's time
        read = performed(empty, 1)
        assert read["held_unavailable"]["code"] == "ENGINE_FAILED" and list(bar_rows(read)) == [1]  # the bar still told
    assert len(given) == 2 and all(0 < seconds <= exports.CALL_SECONDS - exports.ASK_MARGIN for seconds in given)
    held(empty["ws"], empty["store"].state)  # the studio's run, which no tool call bounds
    assert given[2] == bandroom.engine.TIMEOUT_S
    monkeypatch.setattr(exports, "CALL_SECONDS", exports.ASK_MARGIN)  # no time left in the call for the engine
    read = performed(empty, 1)
    assert read["held_unavailable"]["code"] == "ENGINE_FAILED" and list(bar_rows(read)) == [1] and len(given) == 3  # none started
    assert request(empty, "listening", {"allowed": True, "project": list(empty["store"].log_file)})[0] == 200
    assert error(tool(empty, "listen", {"bars": "1"}))["code"] == "ENGINE_FAILED" and len(given) == 3  # nor for listen


def test_no_recorded_selection_and_a_recorded_selection_that_found_no_preset_are_told_apart():
    # A projection check. Only a recorded miss carries the request. Neither empty result has a picker mark.
    part = {"receives": 0, "rhythmic": False, "controllers": [0] * 128, "bend": 0, "bend_range": 2, "pressure": 0,
            "key_pressures": [0] * 128, "parameters": {}}
    asked = {"program": 5, "bank": 3, "bank_lsb": 0, "drums": False}
    found_none = Selection(0, 0, 1, "program", None, asked, "gs", None, None, None, None)
    played = series(Held(1, "found none", (), ({}, {0: part, 1: {**part, "receives": 1}}), [], (found_none,)))
    for channel, reason in enumerate([
        {"code": "not_recorded"},
        {"code": "no_preset", "requested": {"program": 5, "bank": 3, "bank_lsb": 0, "drum_bank": False}},
    ]):
        row = views._track_rows(played, channel)
        assert row["sounds"] == [[0, [{"part": channel, "sound": None, "sound_reason": reason}]]]
        assert played.sound_fields(channel, [(0, 1)]) == {"sound": [(0, None)], "sound_reason": [(0, reason)]}


def test_a_performed_read_decides_each_track_s_held_series_once_however_many_bars_it_gives(empty, monkeypatch):
    install(empty)
    start(empty, 4)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty, controllers=[{"controller": "expression", "points": [["1:1:0", 40], ["3:1:0", 90]]}])
    decided = []
    decide = views.track_held
    monkeypatch.setattr(views, "track_held", lambda played, channel: decided.append(channel) or decide(played, channel))
    one = performed(empty, 1)
    assert len(decided) == 1  # the read's one track
    whole = performed(empty, 1, 4)
    assert len(decided) == 2 and bar_rows(whole)[1] == bar_rows(one)[1]
