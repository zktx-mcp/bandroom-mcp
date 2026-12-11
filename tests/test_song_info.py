"""Title, key and time signature, and where the time signature or key changes (set_song_info)."""

from __future__ import annotations

from .conftest import new_occurrences, error, payload, tool
from .midi_view import exported, track

NOTE = {"pitch": "C4", "duration": "4n", "velocity": 80}


def build(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "W", "bars": 2, "chords": "C | G"}, {"name": "B", "bars": 2}], "occurrences": new_occurrences("A", "W", "B")}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": "Flute"}))


def test_title_key_and_time_signature(empty) -> None:
    build(empty)
    out = payload(tool(empty, "set_song_info", {"title": "Waltz Inside", "key": "D", "time_sig": "3/4"}))
    assert (out["title"], out["key"], out["time_sig"], out["bar_count"]) == ("Waltz Inside", "D", "4/4", 6)
    assert out["starting_values"]["time_sig"] == "3/4"
    conductor = track(exported(empty), 0)
    assert [(t, m.numerator, m.denominator) for t, m in conductor if m.type == "time_signature"] == [(0, 4, 4), (3840, 4, 4), (7680, 4, 4)]
    assert [(t, m.key) for t, m in conductor if m.type == "key_signature"] == [(0, "D"), (3840, "D"), (7680, "D")]
    assert [m.name for _, m in conductor if m.type == "track_name"] == ["Waltz Inside"]
    assert error(tool(empty, "set_song_info", {"key": "D"}))["code"] == "NO_CHANGE"


def test_any_time_signature_a_midi_file_holds_down_to_whole_ticks_is_written(empty) -> None:
    """A numerator up to 255 (one byte) over a denominator up to 128, where a beat is still 15 ticks."""
    build(empty)
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "7/64"}, {"name": "W", "time_sig": "255/128"}]}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "W", "kind": "notes", "notes": [{**NOTE, "position": "1:255:0", "duration": 15}]}]}))
    midi = exported(empty)
    assert [(t, m.numerator, m.denominator) for t, m in track(midi, 0) if m.type == "time_signature"] == [(0, 7, 64), (2 * 7 * 30, 255, 128), (2 * 7 * 30 + 2 * 255 * 15, 4, 4)]
    assert [t for t, m in track(midi, 1) if m.type == "note_on"] == [2 * 7 * 30 + 254 * 15]


def test_a_time_signature_change_moves_the_bars_after_it(empty) -> None:
    build(empty)  # A 2 bars, W 2 bars, B 2 bars, all 4/4
    payload(tool(empty, "set_structure", {"sections": [{"name": "W", "time_sig": "3/4"}, {"name": "B", "key": "E"}]}))
    # Section W is in 3/4: its second bar starts 1440 ticks in, and it has three beats.
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "W", "kind": "notes", "notes": [{**NOTE, "position": "2:3:0"}]}, {"section": "B", "kind": "notes", "notes": [{**NOTE, "position": "1:1:0"}]}]}))
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "W", "kind": "notes", "notes": [{**NOTE, "position": "1:4:0"}]}]}))["code"] == "BAD_POSITION"
    midi = exported(empty)
    conductor, lead = track(midi, 0), track(midi, 1)
    assert [(t, m.numerator, m.denominator) for t, m in conductor if m.type == "time_signature"] == [(0, 4, 4), (3840, 3, 4), (3840 + 2880, 4, 4)]
    assert [(t, m.key) for t, m in conductor if m.type == "key_signature"] == [(0, "Am"), (3840, "Am"), (3840 + 2880, "E")]  # the song was created in A minor
    assert [t for t, m in lead if m.type == "note_on"] == [3840 + 1440 + 960, 3840 + 2880]
    summary = payload(tool(empty, "get_state"))
    assert [(s["section"], s["start_bar"]) for s in summary["occurrences"]] == [("A", 1), ("W", 3), ("B", 5)]
    assert [payload(tool(empty, "get_state", {"detail": "section", "section": name}))["occurrences"][0]["start_bar"] for name in ("A", "W", "B")] == [1, 3, 5]
    # The note reads back at its position in the 3/4 bars.
    notes = payload(tool(empty, "get_state", {"detail": "notes", "section": "W", "track": "Lead"}))
    assert notes["notes"][0][0] == "2:3:0"




def test_invalid_signatures_and_keys_are_refused(empty) -> None:
    build(empty)
    revision = empty["store"].latest_revision()
    for change in ({"bar": 1, "time_sig": "3/4"}, {"bar": 9, "time_sig": "3/4"}, {"bar": 2, "time_sig": "3/5"}):
        assert error(tool(empty, "set_structure", {"sections": [{"name": "W", "time_sig_changes": [change]}]}))["code"] == "BAD_TIME_SIG"
    for change in ({"bar": 2, "key": "H"}, {"bar": 2}):
        assert error(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "W"}, "key_changes": [change]}]}))["code"] == "BAD_KEY"
    assert empty["store"].latest_revision() == revision





def test_an_occurrence_with_its_own_time_signature_uses_a_copy(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A", "A")}))
    first, _ = payload(tool(empty, "get_state"))["occurrences"]
    payload(tool(empty, "set_structure", {"sections": [{"name": "A2", "copy_of": "A", "time_sig": "6/8"}],
        "occurrences": [first, *new_occurrences("A2", "A")]}))
    assert [(tick, msg.numerator, msg.denominator) for tick, msg in track(exported(empty), 0) if msg.type == "time_signature"] == [
        (0, 4, 4), (3840, 6, 8), (3840 + 2 * 1440, 4, 4)
    ]


def test_revert_undoes_a_time_signature_change(empty) -> None:
    build(empty)
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "6/8"}]}))
    assert [w for w in payload(tool(empty, "revert"))["undone"] if w["type"] == "structure_set"]
    assert payload(tool(empty, "get_state"))["time_sig"] == "4/4"


def test_the_record_takes_only_song_fields(empty) -> None:
    import pytest

    from bandroom.errors import BandroomError

    with pytest.raises(BandroomError) as exc:
        empty["store"].append("ai.main", "song_info_set", {"tempo": 90})
    assert exc.value.code == "UNKNOWN_ARGUMENT" and "bpm" in exc.value.hint
