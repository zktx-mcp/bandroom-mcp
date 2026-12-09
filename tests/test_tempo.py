"""Tempo over time: sudden and gradual changes, from the tool to the MIDI and the studio's data."""

from __future__ import annotations

import io

import mido
import pytest

from bandroom.core import views
from bandroom.export.smf import export_bytes
from bandroom.core.layout import song_layout
from bandroom.export.tempo import tempo_points

from .test_server import error, payload, tool
from .test_write_tools import empty  # noqa: F401

BAR = 1920  # 4/4 at 480 ticks per quarter note


def build(song, bars=8) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": bars}], "chords": {"A": "C | G"}}))


def midi_tempos(song) -> list[tuple[int, float]]:
    midi = mido.MidiFile(file=io.BytesIO(export_bytes(song["store"].state).data), charset="utf-8")
    tick, out = 0, []
    for message in midi.tracks[0]:
        tick += message.time
        if message.type == "set_tempo":
            out.append((tick, round(mido.tempo2bpm(message.tempo), 2)))
    return out


def test_a_song_without_changes_keeps_its_one_tempo(empty) -> None:  # noqa: F811
    build(empty)
    assert tempo_points(empty["store"].state, song_layout(empty["store"].state)) == [(0, 96)]
    summary = payload(tool(empty, "get_state"))
    assert summary["bpm"] == 96 and summary["seconds"] == 20.0  # 8 bars of 4 beats at 96 bpm


def test_sudden_and_gradual_changes(empty) -> None:  # noqa: F811
    build(empty)
    made = payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 5, "bpm": 96}, {"bar": 7, "bpm": 60, "ramp": True}, {"bar": 7, "beat": 3, "bpm": 120}]}))
    assert made["tempo_map"] == [{"bar": 5, "bpm": 96}, {"bar": 7, "bpm": 60, "ramp": True}, {"bar": 7, "beat": 3, "bpm": 120}]
    tempos = midi_tempos(empty)
    assert tempos[0] == (0, 96.0) and (4 * BAR, 96.0) in tempos
    slowing = [(t, b) for t, b in tempos if 4 * BAR < t < 6 * BAR]
    assert len(slowing) == 2 * BAR // 120 - 1  # a step every 120 ticks between the two changes
    assert [b for _, b in slowing] == sorted((b for _, b in slowing), reverse=True) and slowing[0][1] < 96 and slowing[-1][1] > 60
    assert (6 * BAR, 60.0) in tempos
    assert tempos[-1] == (6 * BAR + 960, 120.0)  # a jump on beat 3, no steps before it
    assert made["seconds"] > 20.0  # slower in the middle, so longer than at one tempo


def test_tempo_changes_leave_the_structure_alone(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 1, "bpm": 72}, {"bar": 3, "bpm": 80}]}))
    state = empty["store"].state
    assert state["structure"]["sections"] == [{"name": "A", "bars": 8}] and state["structure"]["chords"] == {"A": "C | G"}
    # A change on bar 1 is the starting tempo everywhere it is reported.
    assert tempo_points(state, song_layout(state))[0] == (0, 72) and payload(tool(empty, "join"))["song"]["bpm"] == 72
    assert payload(tool(empty, "set_tempo", {"tempo_map": []}))["bpm"] == 96


def test_the_studio_gets_the_same_tempo_points_as_the_midi(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 96}, {"bar": 5, "bpm": 48, "ramp": True}]}))
    song = views.timeline(empty["store"].state)
    in_midi = midi_tempos(empty)
    assert [tick for tick, _ in song["tempo_points"]] == [tick for tick, _ in in_midi]
    assert song["tempo_points"][0] == [0, mido.bpm2tempo(96)] and song["tempo_points"][-1] == [4 * BAR, mido.bpm2tempo(48)]


@pytest.mark.parametrize(
    ("tempo_map", "where"),
    [
        ([{"bar": 9, "bpm": 80}], "tempo_map[0].bar"),
        ([{"bar": 2, "beat": 5, "bpm": 80}], "tempo_map[0].beat"),
        ([{"bar": 2, "bpm": 10}], "tempo_map[0].bpm"),
        ([{"bar": 3, "bpm": 80}, {"bar": 3, "bpm": 90}], "tempo_map[1]"),
        ([{"bar": 3, "beat": 3, "bpm": 80}, {"bar": 3, "beat": 2, "bpm": 90}], "tempo_map[1]"),
        ([{"bar": 2, "bpm": 80, "ramp": "slowly"}], "tempo_map[0].ramp"),
        ([{"bar": 2, "bpm": 80, "curve": "ease"}], "tempo_map[0]"),
    ],
)
def test_wrong_tempo_changes_are_refused(empty, tempo_map, where) -> None:  # noqa: F811
    build(empty)
    revision = empty["store"].latest_revision()
    err = error(tool(empty, "set_tempo", {"tempo_map": tempo_map}))
    assert (err["code"], err["where"]) == ("BAD_TEMPO", where)
    assert empty["store"].latest_revision() == revision


def test_tempo_needs_a_structure(empty) -> None:  # noqa: F811
    assert error(tool(empty, "set_tempo", {"tempo_map": [{"bar": 1, "bpm": 80}]}))["code"] == "NO_STRUCTURE"
