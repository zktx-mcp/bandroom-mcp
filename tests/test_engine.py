"""The server's engine run: what the synthesizer holds over a studio performance, read from the vendored engine."""

from __future__ import annotations

import bandroom.engine
from bandroom.engine import held

from .authority_support import BAR, Q, ask, install, play, start, write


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
    states = play(empty)  # the same studio MIDI and banks, through a player of the tests' own
    assert run.unavailable is None and run.revision == empty["store"].state["revision"]
    assert [tick for tick, _, _ in run.ticks] == sorted(states)
    for tick, _, channels in run.ticks:
        lead = channels[0]
        assert [value >> 7 for value in lead["midiControllers"][:128]] == states[tick]["cc"], tick
        preset = lead["preset"]
        assert (preset["name"], preset["program"], preset["bankMSB"]) == (states[tick]["sound"]["name"], states[tick]["sound"]["program"], states[tick]["sound"]["bank"])
        assert preset["bank"] == run.banks[0].id  # the bank it came from, known by its content
    assert {tick: channels[0]["midiControllers"][11] >> 7 for tick, _, channels in run.ticks if tick in (0, 2 * Q, BAR)} == {0: 40, 2 * Q: 90, BAR: 20}
    again = held(empty["ws"], empty["store"].state)
    assert len(runs) == 1 and again.performance == run.performance and again.ticks == run.ticks  # one run per performance


def test_without_a_performance_the_run_says_why(empty):
    install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=73, mix={"volume": 72})
    quiet = held(empty["ws"], empty["store"].state)
    assert quiet.performance is not None and quiet.unavailable["code"] == "NOTHING_DISPATCHED" and not quiet.ticks
    for i in range(16):
        ask(empty, "create_track", track=f"Part {i}", instrument=40)
        write(empty, f"Part {i}")
    refused = held(empty["ws"], empty["store"].state)
    assert refused.performance is None and refused.unavailable["code"] == "TOO_MANY_TRACKS" and not refused.ticks
