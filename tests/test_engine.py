"""What the synthesizer holds, as a read projects it. The engine's run itself, against an independent player, and the
time it is given are checked where the engine runs (``tests/waiting/engine.py``)."""

from __future__ import annotations

from bandroom.core import views
from bandroom.core.held import Held, Selection, series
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
        row = views._track_rows(played, channel)
        assert row["sounds"] == [[0, [{"part": channel, "sound": None, "sound_reason": reason}]]]
        assert played.sound_fields(channel, [(0, 1)]) == {"sound": [(0, None)], "sound_reason": [(0, reason)]}
