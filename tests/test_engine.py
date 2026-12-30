"""What the synthesizer holds, as a read projects it. The engine's run itself, against an independent player, and the
time it is given are checked where the engine runs (``tests/waiting/engine.py``)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from bandroom.core import views
from bandroom.core.destinations import Destination
from bandroom.core.held import Held, HeldSeries, Selection, _typed_values, series
from bandroom.export.effect_types import XG_VARIATION
from bandroom.export.system_exclusive import CONTROL_DESTINATIONS, CONTROL_SOURCES


def test_no_recorded_selection_and_a_recorded_selection_that_found_no_preset_are_told_apart():
    # A projection check. Only a recorded miss carries the request. Neither empty result has a picker mark.
    part = {"receives": 0, "rhythmic": False, "controllers": [0] * 128, "bend": 0, "bend_range": 2, "pressure": 0,
            "key_pressures": [0] * 128, "parameters": {}, "custom_vibrato": {}, "scale_tuning": [0] * 12,
            "matrix": {"depths": [0] * len(CONTROL_SOURCES) * len(CONTROL_DESTINATIONS), "system": "gs"}}
    asked = {"program": 5, "bank": 3, "bank_lsb": 0, "drums": False}
    found_none = Selection(0, 0, 1, "program", None, asked, "gs", None, None, None, None)
    played = series(Held(1, "found none", (), ({}, {0: part, 1: {**part, "receives": 1}}), [], (found_none,)))
    for channel, reason in enumerate([
        {"code": "not_recorded"},
        {"code": "no_preset", "requested": {"program": 5, "bank": 3, "bank_lsb": 0, "drum_bank": False}},
    ]):
        row = views._track_rows(played, *sends_to(channel))
        assert row["sounds"] == [[0, [{"part": channel, "sound": None, "sound_reason": reason}]]]
        assert "receivers_by_channel" not in row  # one channel: its receivers say it
        assert played.sound_fields(channel, [(0, 1)]) == {"sound": [(0, None)], "sound_reason": [(0, reason)]}


def sends_to(*channels: int) -> tuple[Any, Any]:
    """What ``views`` reads of the build for a track that sends to these channels of port 1: each its own part."""
    return SimpleNamespace(part=lambda to: to.channel), SimpleNamespace(reaches=tuple(Destination(1, channel) for channel in channels))


def test_a_part_that_moves_between_a_track_s_channels_is_told_though_the_same_parts_receive_them():
    # A projection check: part 1 leaves channel 2 for channel 1, and the parts that receive one of the two stay both.
    played = HeldSeries(Held(1, "moved between channels"), {}, {}, {}, {0: [(0, 0)], 1: [(0, 1), (480, 0)]}, {}, {}, 960)
    row = views._track_rows(played, *sends_to(0, 1))
    assert row["receivers"] == [[0, [0, 1]]]
    assert row["receivers_by_channel"] == [[0, {"port 1 channel 1": [0], "port 1 channel 2": [1]}], [480, {"port 1 channel 1": [0, 1], "port 1 channel 2": []}]]


def test_the_part_an_effect_plays_on_is_told_also_where_the_engine_starts_it_there():
    # A projection check: a part the engine holds from the start is as much where the effect plays as one the song names.
    held = {"xg_insertion1 part": [(0, 127)], "xg_insertion2 part": [(0, "off")], "xg_insertion3 part": [(0, 127), (480, 3)]}
    start = {name: points[0][1] for name, points in held.items()}
    played = HeldSeries(Held(1, "effects"), held, {}, {}, {}, start, {}, 960)
    assert played.shown() == {name: held[name] for name in ("xg_insertion1 part", "xg_insertion3 part")}


def test_a_variation_effect_plays_on_a_part_only_while_it_is_connected_as_an_insertion():
    # A projection check: connected as a system effect it keeps the number of a part, and none goes through it.
    block = {"type": -1, "runs": -1, "params": [], "return": 64, "pan": 64, "sendToReverb": 0, "sendToChorus": 0, "partNumber": 3}
    told = {mode: _typed_values(XG_VARIATION, {**block, "insertionMode": mode}, 16)["xg_variation part"] for mode in (True, False)}
    assert told == {True: 3, False: "off"}
