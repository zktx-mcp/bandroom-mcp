"""The studio's time map against an independent reading of the exported file's tempo. What the engine held over time
is checked where the engine runs (``tests/waiting/authority.py``); the studio's reads here are made without an engine
run (``conftest.engine_not_run``)."""

from __future__ import annotations

import re

import pytest

from .authority_reads import breakpoint_rows
from .authority_support import BAR, Q, ask, events, install, start, studio
from .conftest import registered_tools
from .midi_view import song_bytes

pytestmark = pytest.mark.usefixtures("engine_not_run")


def midi_clock(data):
    """Integrate the file's piecewise-constant tempo using integer tick-microseconds."""
    clock = {}
    last = elapsed = 0
    rate = None
    for tick, msg in events(data):
        if msg.type not in ("set_tempo", "end_of_track"):
            continue
        if tick > last:
            elapsed += (tick - last) * rate
        if msg.type == "set_tempo":
            rate = msg.tempo
        clock[tick] = (elapsed / (Q * 1_000_000), 60_000_000 / rate)
        last = tick
    return clock


@pytest.fixture
def arrival(empty):
    install(empty)
    start(empty, 3, bpm=120)
    ask(empty, "set_structure", occurrence_settings=[{"occurrence": {"last": "A"}, "tempo_map": [
        {"bar": 3, "bpm": 60, "ramp": True}, {"bar": 3, "bpm": 90},
    ]}])
    return empty


@pytest.mark.parametrize("bars", [3, 2], ids=["jump", "cut_at_arrival"])
def test_the_page_receives_timed_breakpoints_through_the_end(arrival, bars):
    empty = arrival
    if bars == 2:
        ask(empty, "set_structure", sections=[{"name": "A", "bars": 2}])
    clock = midi_clock(song_bytes(empty))
    end = bars * BAR
    assert max(clock) == end
    assert clock[2 * BAR][1] == pytest.approx(90 if bars == 3 else 60)
    assert ask(empty, "get_state")["seconds"] == pytest.approx(clock[end][0], abs=0.05)
    timeline = studio(empty)
    points = list(breakpoint_rows(timeline))
    assert [p[0] for p in points] == sorted(p[0] for p in points)
    actual = {tick: (seconds, bpm) for tick, seconds, bpm in points}
    assert clock.keys() <= actual.keys() and max(actual) == end
    for tick, (seconds, bpm) in clock.items():
        assert actual[tick][0] == pytest.approx(seconds, abs=0.0005)
        if tick != end:
            assert actual[tick][1] == pytest.approx(bpm, abs=0.01)


def test_the_performed_read_and_when_to_check_it_are_discoverable(empty):
    state = next(t for t in registered_tools(empty) if t["name"] == "get_state")
    assert "performed" in state["description"] and "bars" in state["inputSchema"]["properties"]
    guide = ask(empty, "get_guide")
    pages = [ask(empty, "get_guide", topic=topic)["text"] for topic in guide["topics"]]
    directions = "\n".join(section.lower() for page in pages for section in re.split(r"\n## ", page)
                           if "performed" in section.lower())
    for topic in (r"get_state", r"bars", r"shared|every occurrence|all occurrences|same clip", r"\blast\b",
                  r"starting|initial|defaults?|fallback", r"transition|seam", r"kept|retained|past the end|not_played"):
        assert re.search(topic, directions), f"Missing guidance for {topic} in the performed read topics"
