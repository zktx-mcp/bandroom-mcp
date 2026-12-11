"""Tempo over time: sudden and gradual changes, from the tool to the MIDI and the studio's data."""

from __future__ import annotations

import mido
import pytest

from bandroom.core import views
from bandroom.core.layout import song_layout
from bandroom.export.tempo import tempo_points

from .conftest import new_occurrences, error, payload, tool
from .midi_view import exported, tempos, track


BAR = 1920  # 4/4 at 480 ticks per quarter note


def write_tempo(session, tempo_map, *, section="A"):
    return tool(session, "set_structure", {"occurrence_settings": [{"occurrence": {"last": section}, "tempo_map": tempo_map}]})


def read_tempo(session):
    return payload(tool(session, "get_state", {"detail": "section", "section": "A"}))["occurrence_settings"][0]["tempo_map"]


def build(song, bars=8) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": bars, "chords": "C | G"}], "occurrences": new_occurrences("A")}))


def test_a_song_without_changes_keeps_its_one_tempo(empty) -> None:
    build(empty)
    assert tempo_points(empty["store"].state, song_layout(empty["store"].state)) == [(0, 96)]
    summary = payload(tool(empty, "get_state"))
    assert summary["bpm"] == 96 and summary["seconds"] == 20.0  # 8 bars of 4 beats at 96 bpm


def test_sudden_and_gradual_changes(empty) -> None:
    build(empty)
    payload(write_tempo(empty, [{"bar": 7, "beat": 3, "bpm": 120}, {"bar": 5, "bpm": 96}, {"bar": 7, "bpm": 60, "ramp": True}]))
    assert read_tempo(empty) == [{"bar": 5, "bpm": 96}, {"bar": 7, "bpm": 60, "ramp": True}, {"bar": 7, "beat": 3, "bpm": 120}]
    changes = tempos(exported(empty))
    assert changes[0] == (0, 96.0) and not any(0 < tick <= 4 * BAR for tick, _ in changes)
    slowing = [(t, b) for t, b in changes if 4 * BAR < t < 6 * BAR]
    assert len(slowing) == 2 * BAR // 120 - 1  # a step every 120 ticks between the two changes
    assert [b for _, b in slowing] == sorted((b for _, b in slowing), reverse=True) and slowing[0][1] < 96 and slowing[-1][1] > 60
    assert (6 * BAR, 60.0) in changes
    assert changes[-1] == (6 * BAR + 960, 120.0)  # a jump on beat 3, no steps before it
    assert payload(tool(empty, "get_state"))["seconds"] > 20.0  # slower in the middle, so longer than at one tempo


def test_tempo_changes_leave_the_structure_alone(empty) -> None:
    build(empty)
    payload(write_tempo(empty, [{"bar": 1, "bpm": 72}, {"bar": 3, "bpm": 80}]))
    state = empty["store"].state
    assert state["structure"]["sections"]["A"]["bars"] == 8
    assert state["structure"]["sections"]["A"]["chords"] == "C | G"
    # A change on bar 1 is the starting tempo everywhere it is reported.
    assert tempo_points(state, song_layout(state))[0] == (0, 72) and payload(tool(empty, "join"))["song"]["bpm"] == 72
    payload(write_tempo(empty, []))
    assert payload(tool(empty, "get_state"))["bpm"] == 96


def test_occurrence_tempo_tells_what_it_keeps_but_does_not_play(empty) -> None:
    build(empty, bars=4)
    payload(write_tempo(empty, [{"bar": 4, "bpm": 96}]))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))  # bar 4 is gone; its change is kept
    done = payload(write_tempo(empty, [{"bar": 1, "bpm": 72}]))
    assert done["not_played"] == ["occurrence_settings[last=A]: tempo_map[1]"]


def test_the_studio_gets_the_same_tempo_points_as_the_midi(empty) -> None:
    build(empty)
    payload(write_tempo(empty, [{"bar": 3, "bpm": 96}, {"bar": 5, "bpm": 48, "ramp": True}]))
    song = views.timeline(empty["store"].state)
    in_midi = tempos(exported(empty))
    assert [tick for tick, _ in song["tempo_points"]] == [tick for tick, _ in in_midi]
    assert song["tempo_points"][0] == [0, mido.bpm2tempo(96)] and song["tempo_points"][-1] == [4 * BAR, mido.bpm2tempo(48)]


def test_any_tempo_a_midi_file_holds_is_written(empty) -> None:
    """From the slowest a set-tempo event holds (16,777,215 microseconds a quarter note) to the fastest (one)."""
    build(empty)
    slowest = 60_000_000 / 0xFFFFFF
    payload(write_tempo(empty, [{"bar": 2, "bpm": slowest}, {"bar": 3, "bpm": 1000}, {"bar": 4, "bpm": 60_000_000}]))
    held = [(t, m.tempo) for t, m in track(exported(empty), 0) if m.type == "set_tempo"]
    assert held == [(0, 625_000), (BAR, 0xFFFFFF), (2 * BAR, 60_000), (3 * BAR, 1)]


@pytest.mark.parametrize(
    ("tempo_map", "where"),
    [
        ([{"bar": 9, "bpm": 80}], "tempo_map[0].bar"),
        ([{"bar": 2, "beat": 5, "bpm": 80}], "tempo_map[0].beat"),
        ([{"bar": 2, "bpm": 3.5}], "tempo_map[0].bpm"),  # slower than a MIDI file can hold
        ([{"bar": 2, "bpm": 0}], "tempo_map[0].bpm"),
        ([{"bar": 2, "bpm": 60_000_001}], "tempo_map[0].bpm"),  # faster than one microsecond a quarter note
        ([{"bar": 3, "bpm": 80}, {"bar": 3, "bpm": 90}], "tempo_map[1]"),

        ([{"bar": 2, "bpm": 80, "ramp": "slowly"}], "tempo_map[0].ramp"),
        ([{"bar": 2, "bpm": 80, "curve": "ease"}], "curve"),
    ],
)
def test_wrong_tempo_changes_are_refused(empty, tempo_map, where) -> None:
    build(empty)
    revision = empty["store"].latest_revision()
    err = error(write_tempo(empty, tempo_map))
    assert err["code"] == ("UNKNOWN_ARGUMENT" if where == "curve" else "BAD_TEMPO") and err["where"].endswith(where)
    assert empty["store"].latest_revision() == revision


def test_tempo_needs_a_structure(empty) -> None:
    assert error(write_tempo(empty, [{"bar": 1, "bpm": 80}]))["code"] == "BAD_PAYLOAD"
