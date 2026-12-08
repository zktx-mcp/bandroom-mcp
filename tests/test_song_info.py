"""Title, key and time signature, and where the time signature or key changes (set_song)."""

from __future__ import annotations

from .midi_view import song_file, track
from .test_server import error, payload, tool
from .test_write_tools import empty  # noqa: F401

NOTE = {"pitch": "C4", "dur": "4n", "vel": 80}


def build(song) -> None:
    payload(tool(song, "set_skeleton", {"sections": [{"name": "A", "bars": 2}, {"name": "W", "bars": 2}, {"name": "B", "bars": 2}], "harmony": {"W": "C | G"}}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": "Flute"}))


def test_title_key_and_time_signature(empty) -> None:  # noqa: F811
    build(empty)
    out = payload(tool(empty, "set_song", {"title": "Waltz Inside", "key": "D", "time_sig": "3/4"}))
    assert (out["title"], out["key"], out["time_sig"], out["bars"]) == ("Waltz Inside", "D", "3/4", 6)
    conductor = track(song_file(empty), 0)
    assert [(t, m.numerator, m.denominator) for t, m in conductor if m.type == "time_signature"] == [(0, 3, 4)]
    assert [(t, m.key) for t, m in conductor if m.type == "key_signature"] == [(0, "D")]
    assert [m.name for _, m in conductor if m.type == "track_name"] == ["Waltz Inside"]
    assert error(tool(empty, "set_song", {"key": "D"}))["code"] == "NO_CHANGE"


def test_a_time_signature_change_moves_the_bars_after_it(empty) -> None:  # noqa: F811
    build(empty)  # A 2 bars, W 2 bars, B 2 bars, all 4/4
    out = payload(tool(empty, "set_song", {"meter_changes": [{"bar": 3, "time_sig": "3/4"}, {"bar": 5, "time_sig": "4/4"}], "key_changes": [{"bar": 5, "key": "E"}]}))
    assert out["meter_changes"] == [{"bar": 3, "time_sig": "3/4"}, {"bar": 5, "time_sig": "4/4"}]
    # Section W is in 3/4: its second bar starts 1440 ticks in, and it has three beats.
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "W", "kind": "notes", "notes": [{**NOTE, "at": "2:3:0"}]}, {"section": "B", "kind": "notes", "notes": [{**NOTE, "at": "1:1:0"}]}]}))
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "W", "kind": "notes", "notes": [{**NOTE, "at": "1:4:0"}]}]}))["code"] == "BAD_POSITION"
    midi = song_file(empty)
    conductor, lead = track(midi, 0), track(midi, 1)
    assert [(t, m.numerator, m.denominator) for t, m in conductor if m.type == "time_signature"] == [(0, 4, 4), (3840, 3, 4), (3840 + 2880, 4, 4)]
    assert [(t, m.key) for t, m in conductor if m.type == "key_signature"] == [(0, "Am"), (3840 + 2880, "E")]  # the song was created in A minor
    assert [t for t, m in lead if m.type == "note_on"] == [3840 + 1440 + 960, 3840 + 2880]
    summary = payload(tool(empty, "get_state"))
    assert [s["starts_at_bar"] for s in summary["sections"]] == [1, 3, 5] and summary["key_changes"] == [{"bar": 5, "key": "E"}]
    # The pedal on harmony and the screen's bars follow the 3/4 bars too.
    song = payload(tool(empty, "get_state", {"detail": "notes", "section": "W", "track": "Lead"}))
    assert song["notes"][0][0] == "2:3:0"


def test_changes_that_would_break_the_song_are_refused(empty) -> None:  # noqa: F811
    payload(tool(empty, "set_skeleton", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}], "tempo_map": [{"bar": 3, "beat": 4, "bpm": 90}]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "at": "2:4:0"}]}]}))
    seq = empty["store"].latest_seq()
    # A repeats at bars 1 and 4; changing the meter in only one of them would split one clip two ways.
    repeat = error(tool(empty, "set_song", {"meter_changes": [{"bar": 4, "time_sig": "3/4"}]}))
    assert repeat["code"] == "METER_CONFLICT" and "copy_of" in repeat["hint"]
    # In 3/4 the note on beat 4 of A has nowhere to be.
    clip = error(tool(empty, "set_song", {"time_sig": "3/4"}))
    assert clip["code"] == "METER_CONFLICT" and "Lead" in clip["message"]
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "at": "2:1:0"}]}]}))
    seq = empty["store"].latest_seq()
    tempo = error(tool(empty, "set_song", {"meter_changes": [{"bar": 3, "time_sig": "3/4"}, {"bar": 4, "time_sig": "4/4"}]}))  # B in 3/4: the tempo change on its beat 4
    assert tempo["code"] == "BAD_TEMPO" and "set_tempo" in tempo["hint"]
    for wrong, code in (({"meter_changes": [{"bar": 1, "time_sig": "3/4"}]}, "BAD_METER"), ({"meter_changes": [{"bar": 9, "time_sig": "3/4"}]}, "BAD_METER"),
                        ({"meter_changes": [{"bar": 3, "time_sig": "3/5"}]}, "BAD_TIME_SIG"), ({"key_changes": [{"bar": 3, "key": "H"}]}, "BAD_KEY"),
                        ({"key_changes": [{"bar": 3}]}, "BAD_PAYLOAD")):  # fmt: skip
        assert error(tool(empty, "set_song", wrong))["code"] == code, wrong
    assert empty["store"].latest_seq() == seq  # nothing refused was recorded


def test_a_repeat_with_its_own_meter_needs_its_own_name(empty) -> None:  # noqa: F811
    payload(tool(empty, "set_skeleton", {"sections": [{"name": "A", "bars": 2}, {"name": "A", "bars": 2}]}))
    assert error(tool(empty, "set_song", {"meter_changes": [{"bar": 3, "time_sig": "6/8"}]}))["code"] == "METER_CONFLICT"
    payload(tool(empty, "set_skeleton", {"sections": [{"name": "A", "bars": 2}, {"name": "A2", "bars": 2, "copy_of": "A"}]}))
    payload(tool(empty, "set_song", {"meter_changes": [{"bar": 3, "time_sig": "6/8"}]}))
    # With the meter in place, the structure cannot bring the repeat back across it either.
    err = error(tool(empty, "set_skeleton", {"sections": [{"name": "A", "bars": 2}, {"name": "A2", "bars": 2}, {"name": "A", "bars": 2}]}))
    assert err["code"] == "METER_CONFLICT"


def test_going_back_undoes_a_time_signature_change(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "set_song", {"time_sig": "6/8", "meter_changes": [{"bar": 5, "time_sig": "4/4"}]}))
    assert [w for w in payload(tool(empty, "revert"))["undone"] if w["what"] == "song_set"]
    assert payload(tool(empty, "get_state"))["time_sig"] == "4/4" and payload(tool(empty, "get_state"))["meter_changes"] == []


def test_the_record_takes_only_song_fields(empty) -> None:  # noqa: F811
    import pytest

    from bandroom.errors import BandroomError

    with pytest.raises(BandroomError) as exc:
        empty["store"].append("ai.main", "song_set", {"tempo": 90})
    assert exc.value.code == "BAD_PAYLOAD" and "meter_changes" in exc.value.hint
