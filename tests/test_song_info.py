"""Title, key and time signature, and where the time signature or key changes (set_song_info)."""

from __future__ import annotations

from .conftest import error, payload, tool
from .midi_view import exported, track

NOTE = {"pitch": "C4", "duration": "4n", "velocity": 80}


def build(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "W", "bars": 2}, {"name": "B", "bars": 2}], "chords": {"W": "C | G"}}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": "Flute"}))


def test_title_key_and_time_signature(empty) -> None:
    build(empty)
    out = payload(tool(empty, "set_song_info", {"title": "Waltz Inside", "key": "D", "time_sig": "3/4"}))
    assert (out["title"], out["key"], out["time_sig"], out["bar_count"]) == ("Waltz Inside", "D", "3/4", 6)
    conductor = track(exported(empty), 0)
    assert [(t, m.numerator, m.denominator) for t, m in conductor if m.type == "time_signature"] == [(0, 3, 4)]
    assert [(t, m.key) for t, m in conductor if m.type == "key_signature"] == [(0, "D")]
    assert [m.name for _, m in conductor if m.type == "track_name"] == ["Waltz Inside"]
    assert error(tool(empty, "set_song_info", {"key": "D"}))["code"] == "NO_CHANGE"


def test_any_time_signature_a_midi_file_holds_down_to_whole_ticks_is_written(empty) -> None:
    """A numerator up to 255 (one byte) over a denominator up to 128, where a beat is still 15 ticks."""
    build(empty)
    payload(tool(empty, "set_song_info", {"time_sig": "7/64", "time_sig_changes": [{"bar": 3, "time_sig": "255/128"}]}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "W", "kind": "notes", "notes": [{**NOTE, "position": "1:255:0", "duration": 15}]}]}))
    midi = exported(empty)
    assert [(t, m.numerator, m.denominator) for t, m in track(midi, 0) if m.type == "time_signature"] == [(0, 7, 64), (2 * 7 * 30, 255, 128)]
    assert [t for t, m in track(midi, 1) if m.type == "note_on"] == [2 * 7 * 30 + 254 * 15]


def test_a_time_signature_change_moves_the_bars_after_it(empty) -> None:
    build(empty)  # A 2 bars, W 2 bars, B 2 bars, all 4/4
    out = payload(tool(empty, "set_song_info", {"time_sig_changes": [{"bar": 3, "time_sig": "3/4"}, {"bar": 5, "time_sig": "4/4"}], "key_changes": [{"bar": 5, "key": "E"}]}))
    assert out["time_sig_changes"] == [{"bar": 3, "time_sig": "3/4"}, {"bar": 5, "time_sig": "4/4"}]
    # Section W is in 3/4: its second bar starts 1440 ticks in, and it has three beats.
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "W", "kind": "notes", "notes": [{**NOTE, "position": "2:3:0"}]}, {"section": "B", "kind": "notes", "notes": [{**NOTE, "position": "1:1:0"}]}]}))
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "W", "kind": "notes", "notes": [{**NOTE, "position": "1:4:0"}]}]}))["code"] == "BAD_POSITION"
    midi = exported(empty)
    conductor, lead = track(midi, 0), track(midi, 1)
    assert [(t, m.numerator, m.denominator) for t, m in conductor if m.type == "time_signature"] == [(0, 4, 4), (3840, 3, 4), (3840 + 2880, 4, 4)]
    assert [(t, m.key) for t, m in conductor if m.type == "key_signature"] == [(0, "Am"), (3840 + 2880, "E")]  # the song was created in A minor
    assert [t for t, m in lead if m.type == "note_on"] == [3840 + 1440 + 960, 3840 + 2880]
    summary = payload(tool(empty, "get_state"))
    assert summary["key_changes"] == [{"bar": 5, "key": "E"}]
    assert [(s["name"], s["start_bar"]) for s in summary["sections"]] == [("A", 1), ("W", 3), ("B", 5)]
    assert [payload(tool(empty, "get_state", {"detail": "section", "section": name}))["start_bars"] for name in ("A", "W", "B")] == [[1], [3], [5]]
    # The note reads back at its position in the 3/4 bars.
    notes = payload(tool(empty, "get_state", {"detail": "notes", "section": "W", "track": "Lead"}))
    assert notes["notes"][0][0] == "2:3:0"


def test_beats_a_time_signature_takes_away_keep_what_sat_on_them(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}], "tempo_map": [{"bar": 3, "beat": 4, "bpm": 90}]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "position": "2:4:0"}]}]}))
    # In 3/4 the note on beat 4 of A and the tempo change on beat 4 of bar 3 have nowhere to be: kept, not played.
    three = payload(tool(empty, "set_song_info", {"time_sig": "3/4"}))
    assert three["not_played"] == ["tempo_map[0] at bar 3", "Lead@A: notes[0]"]
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"] == []
    four = payload(tool(empty, "set_song_info", {"time_sig": "4/4"}))
    assert "not_played" not in four
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"][0][0] == "2:4:0"


def test_changes_that_would_break_the_song_are_refused(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}]}))
    revision = empty["store"].latest_revision()
    # A repeats at bars 1 and 4; changing the time_sig in only one of them would split one clip two ways.
    repeat = error(tool(empty, "set_song_info", {"time_sig_changes": [{"bar": 4, "time_sig": "3/4"}]}))
    assert repeat["code"] == "TIME_SIG_CONFLICT" and "copy_of" in repeat["hint"]
    for wrong, code in (({"time_sig_changes": [{"bar": 1, "time_sig": "3/4"}]}, "BAD_TIME_SIG"), ({"time_sig_changes": [{"bar": 9, "time_sig": "3/4"}]}, "BAD_TIME_SIG"),
                        ({"time_sig_changes": [{"bar": 3, "time_sig": "3/5"}]}, "BAD_TIME_SIG"), ({"key_changes": [{"bar": 3, "key": "H"}]}, "BAD_KEY"),
                        ({"key_changes": [{"bar": 3}]}, "BAD_KEY")):  # fmt: skip
        assert error(tool(empty, "set_song_info", wrong))["code"] == code, wrong
    assert empty["store"].latest_revision() == revision  # nothing refused was recorded


def test_an_occurrence_with_its_own_time_signature_needs_its_own_name(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "A", "bars": 2}]}))
    assert error(tool(empty, "set_song_info", {"time_sig_changes": [{"bar": 3, "time_sig": "6/8"}]}))["code"] == "TIME_SIG_CONFLICT"
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "A2", "bars": 2, "copy_of": "A"}]}))
    payload(tool(empty, "set_song_info", {"time_sig_changes": [{"bar": 3, "time_sig": "6/8"}]}))
    # With the time_sig in place, the structure cannot bring the repeat back across it either.
    err = error(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "A2", "bars": 2}, {"name": "A", "bars": 2}]}))
    assert err["code"] == "TIME_SIG_CONFLICT"


def test_revert_undoes_a_time_signature_change(empty) -> None:
    build(empty)
    payload(tool(empty, "set_song_info", {"time_sig": "6/8", "time_sig_changes": [{"bar": 5, "time_sig": "4/4"}]}))
    assert [w for w in payload(tool(empty, "revert"))["undone"] if w["type"] == "song_info_set"]
    assert payload(tool(empty, "get_state"))["time_sig"] == "4/4" and payload(tool(empty, "get_state"))["time_sig_changes"] == []


def test_the_record_takes_only_song_fields(empty) -> None:
    import pytest

    from bandroom.errors import BandroomError

    with pytest.raises(BandroomError) as exc:
        empty["store"].append("ai.main", "song_info_set", {"tempo": 90})
    assert exc.value.code == "BAD_PAYLOAD" and "time_sig_changes" in exc.value.hint
