"""Written graphs and the parts of them that play."""

from __future__ import annotations

import io
from fractions import Fraction
from pathlib import Path

import mido
import pytest

from .midi_view import song_bytes
from .conftest import (
    error,
    new_occurrences,
    opened,
    payload,
    post,
    serving,
    studio_song,
    tool,
)

Q = 480
BAR = 4 * Q
STEP = Q // 4
NOTE = {"position": "1:1:0", "pitch": 60, "duration": "4n"}
LAST = {"last": "A"}


def call(s, name, **args):
    return payload(tool(s, name, args))


def start(s, bars, *, order=("A",), **fields):
    sections = [{"name": "A", "bars": bars, **fields}]
    if "B" in order:
        sections.append({"name": "B", "bars": 1})
    return call(s, "set_structure", sections=sections, occurrences=new_occurrences(*order))["occurrences"]


def resize(s, **fields):
    return call(s, "set_structure", sections=[{"name": "A", **fields}])


def settings(s, selector=LAST, **fields):
    return call(s, "set_structure", occurrence_settings=[{"occurrence": selector, **fields}])


def repeat(first, last, **counts):
    return {"from_bar": first, "to_bar": last, **counts}


def section(s):
    return call(s, "get_state", detail="section", section="A")


def read_settings(s, selector=LAST):
    return next(row for row in section(s)["occurrence_settings"] if row["occurrence"] == selector)


def lead(s, instrument="Violin"):
    return call(s, "create_track", track="Lead", instrument=instrument)


def write(s, notes=(), *, track="Lead", **fields):
    clip = {"section": "A", "kind": "notes", "notes": list(notes), **fields}
    return call(s, "write_clips", track=track, clips=[clip])


def expression(*points):
    return [{"controller": "expression", "points": list(points)}]


def clip(s):
    return call(s, "get_state", detail="clip", section="A", track="Lead")


# Read tracks separately. Iterating a MidiFile itself would convert delta times to seconds. The song as it is now is
# read as an export writes it; an earlier revision is exported with export_midi, and its file is then removed, so the
# next export of that revision writes a new one rather than asking to replace it.
def midi(s, revision=None):
    if revision is None:
        file = mido.MidiFile(file=io.BytesIO(song_bytes(s)), charset="utf8")
    else:
        path = Path(call(s, "export_midi", at_revision=revision)["path"])
        file = mido.MidiFile(path, charset="utf8")
        path.unlink()
    assert file.type == 1 and file.ticks_per_beat == Q
    tracks = {}
    for i, track in enumerate(file.tracks):
        events = tracks[track.name if i else None] = []
        tick = 0
        for message in track:
            tick += message.time
            events.append((tick, message))
        assert events[-1][1].type == "end_of_track"
    return tracks


def tempos(file):
    return [(t, m.tempo) for t, m in file[None] if m.type == "set_tempo"]


def keys(file):
    return [(t, m.key) for t, m in file[None] if m.type == "key_signature"]


def cc(file, number, track="Lead"):
    return [(t, m.value) for t, m in file[track] if m.type == "control_change" and m.control == number]


def at(events, tick):
    for t, value in reversed(events):
        if t <= tick:
            return value
    pytest.fail(f"No value at tick {tick} in {events}")


def us(bpm):
    return round(60_000_000 / bpm)


def linear(first, last, elapsed, duration):
    return first + (last - first) * Fraction(elapsed, duration)


def ramp(first, last, duration, through):
    """SMF FF 51 holds the reciprocal of the interpolated BPM."""
    return [(t, us(linear(first, last, t, duration))) for t in range(0, through + 1, STEP)]


# The section is shared. A repeat and an ending belong to the selected occurrence.
def test_written_and_played_lengths_survive_replay_and_round_trip(empty):
    a, b, c = start(empty, 5, order=("A", "B", "A"))
    row = {"occurrence": {"id": a["id"]}, "repeat_bars": repeat(1, 2, count=3), "appended_bars": {"bars": 3}}
    call(empty, "set_structure", occurrence_settings=[row])
    cut = call(empty, "set_structure", sections=[{"name": "A", "bars": 3}], occurrence_settings=[{
        "occurrence": row["occurrence"], "repeat_bars": repeat(1, 2, count=2), "appended_bars": {"bars": 1},
    }])
    expected = [{**a, "bars": 6}, {**b, "start_bar": 7}, {**c, "start_bar": 8, "bars": 3}]
    assert cut["occurrences"] == expected
    with opened(empty["ws"]) as fresh:
        summary = call(fresh, "get_state")
        assert summary["occurrences"] == expected and summary["bar_count"] == 10
        detail = section(fresh)
        assert (detail["bars"], detail["written_bars"]) == (3, 5)
        [saved] = detail["occurrence_settings"]
        assert saved == {
            "occurrence": row["occurrence"],
            "repeat_bars": repeat(1, 2, count=2, written_count=3),
            "appended_bars": {"bars": 1, "written_bars": 3, "time_sig": "4/4"},
        }
        stored = fresh["store"].state["structure"]
        assert stored["sections"]["A"]["written_bars"] == 5 and stored["occurrence_settings"] == [saved]
        same = {"sections": [{"name": "A", "bars": 3, "written_bars": 5}], "occurrence_settings": [saved]}
        assert error(tool(fresh, "set_structure", same))["code"] == "NO_CHANGE"
        assert call(fresh, "get_state")["revision"] == cut["revision"]


def test_one_bound_moves_the_other_only_when_they_cross(empty):
    start(empty, 4, written_bars=6)
    settings(empty, repeat_bars=repeat(1, 1, count=2, written_count=4), appended_bars={"bars": 1, "written_bars": 3})

    def check(played, written):
        for data in (section(empty), empty["store"].state["structure"]["sections"]["A"]):
            assert data["bars"] == played[0]
            if played[0] == written[0]:
                assert "written_bars" not in data
            else:
                assert data["written_bars"] == written[0]
        row = read_settings(empty)
        for field, name, i in (("repeat_bars", "count", 1), ("appended_bars", "bars", 2)):
            assert row[field][name] == played[i]
            if written[i] == played[i]:
                assert f"written_{name}" not in row[field]
            else:
                assert row[field][f"written_{name}"] == written[i]
        assert call(empty, "get_state")["bar_count"] == sum(played) - 1

    check((4, 2, 1), (6, 4, 3))
    resize(empty, bars=5)
    settings(empty, repeat_bars=repeat(1, 1, count=3), appended_bars={"bars": 2})
    check((5, 3, 2), (6, 4, 3))
    resize(empty, written_bars=7)
    settings(empty, repeat_bars=repeat(1, 1, written_count=5), appended_bars={"written_bars": 4})
    check((5, 3, 2), (7, 5, 4))
    resize(empty, written_bars=3)
    settings(empty, repeat_bars=repeat(1, 1, written_count=2), appended_bars={"written_bars": 1})
    check((3, 2, 1), (3, 2, 1))
    resize(empty, bars=6)
    settings(empty, repeat_bars=repeat(1, 1, count=4), appended_bars={"bars": 3})
    check((6, 4, 3), (6, 4, 3))


@pytest.mark.parametrize("bad", [
    {"sections": [{"name": "A", "bars": 4, "written_bars": 3}]},
    {"occurrence_settings": [{"occurrence": LAST, "repeat_bars": repeat(1, 2, count=3, written_count=2)}]},
    {"occurrence_settings": [{"occurrence": LAST, "appended_bars": {"bars": 2, "written_bars": 1}}]},
], ids=["section", "repeat", "ending"])
def test_explicit_play_range_outside_the_written_form_is_refused_atomically(empty, bad):
    start(empty, 2)
    before = call(empty, "get_state")
    refused = error(tool(empty, "set_structure", bad))
    assert refused["code"] not in {"UNKNOWN_ARGUMENT", "INTERNAL_ERROR"} and refused["hint"]
    assert call(empty, "get_state") == before


@pytest.mark.usefixtures("engine_not_run")  # what the synthesizer holds of the cut curve: tests/waiting/curves.py
def test_a_stored_meter_change_dates_both_targets_past_the_end(empty):
    start(empty, 4, bpm=120, time_sig_changes=[{"bar": 3, "time_sig": "3/4"}])
    settings(empty, tempo_map=[{"bar": 4, "bpm": 54, "ramp": True}])
    lead(empty)
    points = [["4:1:0", 106], ["1:1:0", 40]]
    write(empty, [{**NOTE, "duration": 12 * Q}], controllers=expression(*points),
          pressure={"shape": "smooth", "points": [["1:1:0", 40], ["4:1:0", 106]]})
    target = (4 + 4 + 3) * Q
    full = midi(empty)
    assert at(tempos(full), 2 * Q) == us(108) and at(cc(full, 11), 2 * Q) == 52
    smooth = [(t, m.value) for t, m in full["Lead"] if m.type == "aftertouch"]
    assert 40 < at(smooth, 2 * Q) < 52  # easing in, below the straight line
    trim = resize(empty, bars=2)
    for name in ("time_sig_changes", "tempo_map", "controllers"):
        assert any(name in line for line in trim["not_played"])
    assert clip(empty)["clip"]["controllers"] == expression(*points)
    assert "points" in clip(empty)["not_played"]
    assert "tempo_map" in str(call(empty, "get_state", detail="song")["not_played"])
    end = 2 * BAR
    expected = ramp(120, 54, target, end)
    short = midi(empty)
    assert tempos(short) == expected
    assert at(cc(short, 11), 2 * Q) == 52
    eased = [(t, m.value) for t, m in short["Lead"] if m.type == "aftertouch"]
    assert [at(eased, t) for t in range(0, end, Q)] == [at(smooth, t) for t in range(0, end, Q)]
    assert {events[-1][0] for events in short.values()} == {end}
    with serving(empty["ws"], empty["store"]) as studio:
        timeline = studio_song(studio)
    assert [[tick, us(bpm)] for tick, _, bpm in timeline["time_map"]] == [list(point) for point in expected]
    seconds = sum(value * STEP / Q / 1_000_000 for _, value in expected[:-1])
    assert call(empty, "get_state")["seconds"] == pytest.approx(seconds, abs=0.05)
    # Rewriting this terminal section still leaves the section grid beyond it.
    resize(empty, written_bars=2)
    assert tempos(midi(empty)) == expected and at(cc(midi(empty), 11), 2 * Q) == 52
    back = resize(empty, bars=4)
    for name in ("time_sig_changes", "tempo_map", "controllers"):
        assert any(name in line for line in back["returned"])
    assert at(tempos(midi(empty)), target) == us(54) and at(cc(midi(empty), 11), target) == 106
    assert tempos(midi(empty, trim["revision"])) == expected


def test_exact_song_end_reaches_the_curve_and_tempo_target(empty):
    start(empty, 3, bpm=120)
    settings(empty, tempo_map=[{"bar": 3, "bpm": 72, "ramp": True}])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 18], ["3:1:0", 118]))
    resize(empty, bars=2)
    file = midi(empty)
    assert tempos(file) == ramp(120, 72, 2 * BAR, 2 * BAR)
    assert at(cc(file, 11), BAR) == 68
    assert cc(file, 11)[-1] == (2 * BAR, 118)


def test_tied_points_in_input_order_and_the_outgoing_shape_survive_a_cut(empty):
    start(empty, 4)
    lead(empty)
    points = [["2:1:0", 100], ["4:1:0", 120], ["1:1:0", 20], ["2:1:0", 36, "step"], ["3:1:0", 60]]
    write(empty, controllers=expression(*points))
    resize(empty, bars=1)
    assert clip(empty)["clip"]["controllers"] == expression(*points)
    assert at(cc(midi(empty), 11), 2 * Q) == 60  # approaches the first of the tie
    resize(empty, bars=2)
    values = cc(midi(empty), 11)
    assert [at(values, tick) for tick in (BAR, BAR + 2 * Q, 2 * BAR)] == [36, 36, 60]
    resize(empty, bars=3)
    assert at(cc(midi(empty), 11), 2 * BAR + 2 * Q) == 90


def test_only_the_next_occurrence_enters_at_a_boundary(empty):
    start(empty, 3, order=("A", "B"), bpm=120, key="C")
    settings(empty, tempo_map=[{"bar": 3, "ramp": True, "bpm": 64}], key_changes=[{"bar": 3, "key": "D"}])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 24], ["3:1:0", 104]))
    resize(empty, bars=2)
    file = midi(empty)
    assert [v for t, v in tempos(file) if t >= 2 * BAR] == [us(96)]
    assert (2 * BAR, us(96)) in tempos(file)
    assert keys(file) == [(0, "C"), (2 * BAR, "Am")]
    assert at(cc(file, 11), BAR) == 64
    assert [(t, v) for t, v in cc(file, 11) if t >= 2 * BAR] == [(2 * BAR, 127)]
    resize(empty, bars=1)
    file = midi(empty)
    assert tempos(file) == ramp(120, 64, 2 * BAR, BAR - STEP) + [(BAR, us(96))]
    assert at(cc(file, 11), BAR // 2) == 44 and at(cc(file, 11), BAR) == 127


def test_a_section_end_arrival_is_not_a_bar_for_a_key_change(empty):
    start(empty, 2, bpm=120)
    settings(empty, appended_bars={"bars": 1}, tempo_map=[{"bar": 3, "ramp": True, "bpm": 72}])
    assert at(tempos(midi(empty)), BAR) == us(96)
    bad = {"occurrence": LAST, "key_changes": [{"bar": 3, "key": "D"}]}
    error(tool(empty, "set_structure", {"occurrence_settings": [bad]}))
    assert keys(midi(empty)) == [(0, "Am")]


def test_trimming_keeps_old_points_without_authorizing_new_ones_there(empty):
    start(empty, 4)
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 20], ["4:1:0", 100]))
    settings(empty, tempo_map=[{"bar": 4, "bpm": 78, "ramp": True}])
    trim = resize(empty, bars=1)
    proposal = {"section": "A", "kind": "notes", "notes": [], "controllers": expression(["4:1:0", 85])}
    error(tool(empty, "write_clips", {"track": "Lead", "clips": [proposal]}))
    new_mark = {"occurrence": LAST, "tempo_map": [{"bar": 4, "bpm": 65, "ramp": True}]}
    error(tool(empty, "set_structure", {"occurrence_settings": [new_mark]}))
    assert call(empty, "get_state")["revision"] == trim["revision"]
    assert read_settings(empty)["tempo_map"] == [{"bar": 4, "bpm": 78, "ramp": True}]
    assert clip(empty)["clip"]["controllers"] == expression(["1:1:0", 20], ["4:1:0", 100])


# A mark may still govern what plays, even while its row is skipped.
def assert_kept_marks(s, answer):
    kept = call(s, "get_state", detail="song")["not_played"]
    for field in ("tempo_map", "key_changes"):
        assert field in str(answer["not_played"])
        assert field in str(kept)
        assert field not in str(answer.get("returned", []))


@pytest.mark.parametrize("loss", ["erase", "lower", "move"])
def test_a_pass_can_stop_playing_lose_its_place_then_return(empty, loss):
    start(empty, 4, bpm=120, key="C")
    target = {"bar": 2, "pass": 3}
    marks = {"tempo_map": [{**target, "bpm": 72, "ramp": True}], "key_changes": [{**target, "key": "D"}]}
    settings(empty, repeat_bars=repeat(2, 2, count=3), **marks)
    # Written bars are 1 2 2 2 3 4. Pass 3 starts three bars from entry.
    assert at(tempos(midi(empty)), BAR) == us(104)
    assert at(keys(midi(empty)), 4 * BAR) == "D"
    if loss == "erase":
        gone = settings(empty, unset=["repeat_bars"])
    elif loss == "lower":
        gone = settings(empty, repeat_bars=repeat(2, 2, written_count=2))
    else:
        gone = settings(empty, repeat_bars=repeat(3, 3, count=3))
        assert gone["bar_count"] == 6  # same duration, different addresses
    assert_kept_marks(empty, gone)
    for field, entries in marks.items():
        assert read_settings(empty)[field] == entries
    assert tempos(midi(empty)) == [(0, us(120))] and keys(midi(empty)) == [(0, "C")]

    # Reattach the address without playing it. The approach and held key must return now.
    hidden = settings(empty, repeat_bars=repeat(2, 2, count=2, written_count=3))
    assert_kept_marks(empty, hidden)
    assert hidden["bar_count"] == 5
    file = midi(empty)
    assert at(tempos(file), BAR) == us(104)
    assert at(tempos(file), 3 * BAR) == us(72) and at(keys(file), 3 * BAR) == "D"
    back = settings(empty, repeat_bars=repeat(2, 2, count=3))
    assert all(field in str(back["returned"]) for field in marks)
    assert keys(midi(empty)) == [(0, "C"), (3 * BAR, "D")]
    assert tempos(midi(empty)) == ramp(120, 72, 3 * BAR, 3 * BAR)


@pytest.mark.parametrize("explicit", [False, True], ids=["entry", "earlier-point"])
def test_erasing_a_pass_removes_a_step_as_anchor_of_the_next_ramp(empty, explicit):
    start(empty, 5, bpm=120, key="G")
    before = [{"bar": 2, "bpm": 132}] if explicit else []
    step = {"bar": 2, "pass": 2, "bpm": 96}
    target = {"bar": 5, "bpm": 60, "ramp": True}
    settings(empty, repeat_bars=repeat(2, 2, count=2), tempo_map=[*before, step, target],
             key_changes=[{"bar": 1, "beat": 3, "key": "F"}, {"bar": 2, "pass": 2, "key": "D"}, {"bar": 5, "key": "A"}])
    assert at(tempos(midi(empty)), 3 * BAR) == us(84)
    erased = settings(empty, unset=["repeat_bars"])
    assert_kept_marks(empty, erased)
    file = midi(empty)
    assert keys(file) == [(0, "G"), (2 * Q, "F"), (4 * BAR, "A")]
    # The surviving ramp covers three bars from 132, or four from 120.
    expected = [132, 108, 84, 60] if explicit else [105, 90, 75, 60]
    assert [at(tempos(file), n * BAR) for n in range(1, 5)] == [us(v) for v in expected]
    assert step in read_settings(empty)["tempo_map"]


def test_ending_length_zero_keeps_its_grid_but_unset_releases_it(empty):
    start(empty, 2, time_sig="3/4", bpm=120, key="C")
    target = {"appended_bar": 3, "bpm": 48, "ramp": True}
    settings(empty, appended_bars={"bars": 2}, tempo_map=[target], key_changes=[{"appended_bar": 2, "key": "E"}])
    for bars in (1, 0):
        cut = settings(empty, appended_bars={"bars": bars})
        assert_kept_marks(empty, cut)
        assert read_settings(empty)["appended_bars"] == {"bars": bars, "written_bars": 2, "time_sig": "3/4"}
        assert tempos(midi(empty)) == ramp(120, 48, 12 * Q, (2 + bars) * 3 * Q)
    # The written ending is terminal, so its own grid still dates its farther target.
    settings(empty, appended_bars={"written_bars": 1})
    assert tempos(midi(empty)) == ramp(120, 48, 12 * Q, 6 * Q)
    erased = settings(empty, unset=["appended_bars"])
    assert_kept_marks(empty, erased)
    assert "appended_bars" not in read_settings(empty)
    assert tempos(midi(empty)) == [(0, us(120))]
    resize(empty, time_sig="2/4")
    back = settings(empty, appended_bars={"bars": 2})
    assert all(name in str(back["returned"]) for name in ("tempo_map", "key_changes"))
    assert read_settings(empty)["appended_bars"]["time_sig"] == "2/4"
    assert tempos(midi(empty)) == ramp(120, 48, 8 * Q, 8 * Q)
    assert keys(midi(empty)) == [(0, "C"), (6 * Q, "E")]


def test_section_trim_and_rewrite_before_an_ending_give_different_sounds(empty):
    start(empty, 4, bpm=120, key="C")
    first = {"bar": 4, "ramp": True, "bpm": 84}
    last = {"appended_bar": 2, "ramp": True, "bpm": 60}
    key = {"bar": 4, "key": "D"}
    settings(empty, appended_bars={"bars": 2}, tempo_map=[first, last], key_changes=[key])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 20], ["4:1:0", 92]))
    cut = resize(empty, bars=2)
    assert_kept_marks(empty, cut)
    file = midi(empty)
    # Song bar 3 is written appended bar 1, halfway from 84 to 60.
    assert [at(tempos(file), i * BAR) for i in range(4)] == [us(v) for v in (120, 108, 72, 60)]
    assert keys(file) == [(0, "C"), (2 * BAR, "D")]
    assert [at(cc(file, 11), i * BAR) for i in (1, 2, 3)] == [44, 92, 92]
    rewritten = resize(empty, written_bars=2)
    assert_kept_marks(empty, rewritten)
    assert first in read_settings(empty)["tempo_map"] and read_settings(empty)["key_changes"] == [key]
    file = midi(empty)
    # Bar 4 has no section address here. The appended target now lies three bars away.
    assert tempos(file) == ramp(120, 60, 3 * BAR, 3 * BAR)
    assert keys(file) == [(0, "C")]
    assert [at(cc(file, 11), i * BAR) for i in (1, 2, 3)] == [44, 68, 68]
    restored = resize(empty, written_bars=4)
    assert_kept_marks(empty, restored)
    assert at(tempos(midi(empty)), 2 * BAR) == us(72)
    assert at(keys(midi(empty)), 2 * BAR) == "D" and at(cc(midi(empty), 11), 2 * BAR) == 92
    back = resize(empty, bars=4)
    assert all(name in str(back["returned"]) for name in ("tempo_map", "key_changes", "controllers"))


def test_a_repeat_cut_part_way_never_plays_a_partial_second_pass(empty):
    start(empty, 4, bpm=120)
    settings(empty, repeat_bars=repeat(2, 4, count=2), appended_bars={"bars": 1},
             tempo_map=[{"appended_bar": 1, "bpm": 64, "ramp": True}])
    lead(empty)
    write(empty, [{**NOTE, "position": "2:1:0"}])
    trim = resize(empty, bars=3)
    assert trim["bar_count"] == 4 and "repeat_bars" in str(trim["not_played"])
    file = midi(empty)
    assert [t for t, m in file["Lead"] if m.type == "note_on"] == [BAR]
    assert at(tempos(file), BAR) == us(112)  # seven written bars
    assert at(tempos(file), 3 * BAR) == us(64)


def test_removing_a_played_repeat_keeps_the_distance_to_a_later_target(empty):
    start(empty, 4, bpm=120)
    settings(empty, repeat_bars=repeat(2, 2, count=3), tempo_map=[{"bar": 4, "bpm": 60, "ramp": True}])
    for count in (2, 1):
        settings(empty, repeat_bars=repeat(2, 2, count=count))
        file = midi(empty)
        assert at(tempos(file), BAR) == us(108)  # still five bars to target from entry
        assert at(tempos(file), (1 + count) * BAR) == us(72)  # written bar 3
    rewrite = settings(empty, repeat_bars=repeat(2, 2, written_count=1))
    assert rewrite["bar_count"] == 4  # only the written distance changed
    assert tempos(midi(empty)) == ramp(120, 60, 3 * BAR, 3 * BAR)


def test_unsetting_an_id_override_reveals_the_last_repeat_before_resolving_marks(empty):
    [a] = start(empty, 4, bpm=120, key="C")
    selector = {"id": a["id"]}
    settings(empty, repeat_bars=repeat(2, 2, count=2))
    settings(empty, selector, tempo_map=[{"bar": 2, "pass": 2, "bpm": 72, "ramp": True}],
             key_changes=[{"bar": 2, "pass": 2, "key": "D"}])
    hidden = settings(empty, selector, repeat_bars=repeat(3, 3, count=2))
    assert_kept_marks(empty, hidden)
    assert tempos(midi(empty)) == [(0, us(120))] and keys(midi(empty)) == [(0, "C")]
    bad = {"occurrence": selector, "tempo_map": [{"bar": 2, "pass": 2, "bpm": 90}]}
    error(tool(empty, "set_structure", {"occurrence_settings": [bad]}))
    back = settings(empty, selector, unset=["repeat_bars"])
    assert all(name in str(back["returned"]) for name in ("tempo_map", "key_changes"))
    assert at(tempos(midi(empty)), BAR) == us(96)
    assert at(keys(midi(empty)), 3 * BAR) == "D"


def test_a_lost_beat_in_a_kept_pass_still_requires_a_meter_choice(empty):
    start(empty, 3, bpm=120)
    settings(empty, repeat_bars=repeat(2, 2, count=2),
             tempo_map=[{"bar": 2, "pass": 2, "beat": 4, "bpm": 77, "ramp": True}],
             key_changes=[{"bar": 2, "pass": 2, "beat": 4, "key": "D"}])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 45], ["3:4:0", 100]))
    cut = call(empty, "set_structure", sections=[{"name": "A", "bars": 2}],
               occurrence_settings=[{"occurrence": LAST, "repeat_bars": repeat(2, 2, count=1)}])
    edit = {"sections": [{"name": "A", "time_sig": "3/4"}]}
    refused = error(tool(empty, "set_structure", edit))
    assert refused["code"] == "TIME_SIG_RESOLUTION_REQUIRED"
    [loss] = refused["affected"]
    assert set(loss["choices"]) == {"delete", "rebar"}
    for field in ("tempo_map", "key_changes", "controllers"):
        assert field in str(loss["items"])
    assert call(empty, "get_state")["revision"] == cut["revision"]
    done = call(empty, "set_structure", **edit, time_sig_resolution=[{"section": "A", "choice": "delete"}])
    assert sorted(done["deleted"]) == sorted(loss["items"])
    assert not {"tempo_map", "key_changes"} & set(read_settings(empty))
    assert clip(empty)["clip"]["controllers"] == expression(["1:1:0", 45])
    assert tempos(midi(empty)) == [(0, us(120))]


def rebar(s, signature):
    return call(s, "set_structure", sections=[{"name": "A", "time_sig": signature}],
                time_sig_resolution=[{"section": "A", "choice": "rebar"}])


def test_rebar_pins_both_ends_in_ticks_including_the_unplayed_tail(empty):
    start(empty, 6, bpm=120)
    settings(empty, appended_bars={"bars": 2}, repeat_bars=repeat(1, 3, count=2),
             tempo_map=[{"appended_bar": 1, "ramp": True, "bpm": 48}])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 30], ["6:2:0", 114]))
    resize(empty, bars=3)
    settings(empty, repeat_bars=repeat(1, 3, count=1), appended_bars={"bars": 1})
    rebar(empty, "3/4")
    detail = section(empty)
    assert (detail["bars"], detail["written_bars"]) == (4, 8)
    [row] = detail["occurrence_settings"]
    assert row["repeat_bars"] == repeat(1, 4, count=1, written_count=2)
    assert row["appended_bars"] == {"bars": 1, "written_bars": 2, "time_sig": "4/4"}
    assert clip(empty)["clip"]["controllers"] == expression(["1:1:0", 30], ["8:1:0", 114])
    file = midi(empty)
    assert file[None][-1][0] == 16 * Q
    assert at(tempos(file), 6 * Q) == us(108)  # written section + repeat = 36 quarters
    assert at(cc(file, 11), 6 * Q) == 54
    assert at(tempos(file), 12 * Q) == us(48) and at(cc(file, 11), 12 * Q) == 114
    resize(empty, bars=8)
    settings(empty, repeat_bars=repeat(1, 4, count=2), appended_bars={"bars": 2})
    assert midi(empty)[None][-1][0] == 44 * Q
    assert at(tempos(midi(empty)), 36 * Q) == us(48)


def test_two_repeat_histories_with_the_same_written_and_played_form_sound_alike(empty):
    start(empty, 5, bpm=120)
    settings(empty, repeat_bars=repeat(2, 2, count=2), tempo_map=[{"bar": 5, "bpm": 60, "ramp": True}])
    assert at(tempos(midi(empty)), BAR) == us(108)
    settings(empty, repeat_bars=repeat(2, 2, count=1))
    direct = midi(empty)
    assert at(tempos(direct), BAR) == us(108)
    settings(empty, repeat_bars=repeat(2, 3, count=2))
    assert at(tempos(midi(empty)), BAR) == us(110)
    settings(empty, repeat_bars=repeat(2, 2, count=1, written_count=2))
    with opened(empty["ws"]) as fresh:
        assert read_settings(fresh)["repeat_bars"] == repeat(2, 2, count=1, written_count=2)
        assert tempos(midi(fresh, call(fresh, "get_state")["revision"])) == tempos(direct)


def test_replacing_visible_points_still_leaves_the_hidden_targets_in_charge(empty):
    start(empty, 4, bpm=120)
    target = {"bar": 4, "bpm": 60, "ramp": True}
    settings(empty, tempo_map=[{"bar": 1, "bpm": 90}, target])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 70], ["4:1:0", 100]))
    resize(empty, bars=2)
    settings(empty, tempo_map=[])
    write(empty, controllers=expression(["1:1:0", 40]))
    assert read_settings(empty)["tempo_map"] == [target]
    assert clip(empty)["clip"]["controllers"] == expression(["1:1:0", 40], ["4:1:0", 100])
    file = midi(empty)
    assert at(tempos(file), BAR) == us(100) and at(cc(file, 11), BAR) == 60
    resize(empty, bars=4)
    assert at(cc(midi(empty), 11), BAR) == 60 and at(cc(midi(empty), 11), 3 * BAR) == 100
    resize(empty, bars=2)
    settings(empty, unset=["tempo_map"])
    write(empty, unset=["controllers"])
    resize(empty, bars=4)
    assert tempos(midi(empty)) == [(0, us(120))] and cc(midi(empty), 11) == []


def test_unset_clears_whole_clip_fields_including_every_kept_point(empty):
    start(empty, 4)
    lead(empty)
    points = [["1:1:0", 30], ["3:1:0", 90]]
    write(empty, [NOTE], controllers=[*expression(*points), {"controller": "modulation", "points": points}],
          key_pressure=[{"pitch": 60, "points": points}], pressure={"points": points},
          parameters=[{"nrpn": [1, 32], "points": points}], bend={"points": [["1:1:0", 0], ["3:1:0", 1]]})
    resize(empty, bars=1)
    # Omitting the fields leaves a controller, bend, pressure, key pressure and parameter in storage.
    write(empty, [NOTE])
    kept = clip(empty)["clip"]
    fields = {"controllers", "bend", "pressure", "key_pressure", "parameters"}
    assert fields <= kept.keys()
    write(empty, [NOTE], unset=["controllers", "pressure"])
    partial = clip(empty)["clip"]
    assert not {"controllers", "pressure"} & partial.keys()
    for field in ("key_pressure", "bend", "parameters"):
        assert partial[field] == kept[field]
    write(empty, [NOTE], unset=["bend", "parameters", "key_pressure"])
    back = resize(empty, bars=4)
    assert not back.get("returned")
    assert clip(empty)["clip"] == {"section": "A", "kind": "notes", "notes": [NOTE]}
    file = midi(empty)
    assert not any(m.type in {"pitchwheel", "polytouch", "aftertouch"} for _, m in file["Lead"])
    assert not any(cc(file, number) for number in (1, 11, 99))


def test_a_kept_sustain_point_keeps_the_piano_dry_until_unset(empty):
    start(empty, 3)
    lead(empty, "Acoustic Grand Piano")
    write(empty, [NOTE], controllers=[{"controller": "sustain", "points": [["3:1:0", 127, "step"]]}])
    assert at(cc(midi(empty), 64), Q) == 0
    resize(empty, bars=1)
    assert not any(v >= 64 for _, v in cc(midi(empty), 64))
    assert "controllers" in clip(empty)["not_played"]
    write(empty, [NOTE], unset=["controllers"])
    pedal = cc(midi(empty), 64)
    assert at(pedal, Q) == 127 and at(pedal, BAR) == 0


@pytest.mark.usefixtures("engine_not_run")  # whether the track plays is what is written
def test_an_appended_hold_alone_can_make_an_otherwise_silent_clip_play(empty):
    start(empty, 4)
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 16], ["3:1:0", 52]))
    resize(empty, bars=1)
    write(empty)  # remove all the visible points
    assert clip(empty)["clip"]["controllers"] == expression(["3:1:0", 52])
    assert section(empty)["clips"]["Lead"]["automation"] == []
    assert all(v != 52 for _, v in cc(midi(empty), 11))
    with serving(empty["ws"], empty["store"]) as studio:
        assert not studio_song(studio)["tracks"][0]["plays"]
        settings(empty, appended_bars={"bars": 2})
        assert studio_song(studio)["tracks"][0]["plays"]
    assert section(empty)["clips"]["Lead"]["automation"] == ["expression"]
    assert call(empty, "get_state", detail="notes", track="Lead", section="A")["automation"] == ["expression"]
    assert "controllers" in clip(empty)["not_played"]
    values = cc(midi(empty), 11)
    assert at(values, BAR - 1) == 127 and at(values, BAR) == at(values, 3 * BAR - 1) == 52


def test_transposed_pressure_bend_and_expression_approach_then_reset(empty):
    start(empty, 3, order=("A", "A", "B"), key="C")
    settings(empty, transpose=2)
    lead(empty)
    points = [["1:1:0", 12], ["3:1:0", 108]]
    write(empty, [NOTE], key_pressure=[{"pitch": 60, "points": points}],
          controllers=expression(*points), pressure={"points": points}, bend={"points": [["1:1:0", 0], ["3:1:0", 1]]})
    resize(empty, bars=1)
    file = midi(empty)
    assert keys(file) == [(0, "C"), (BAR, "D"), (2 * BAR, "Am")]
    lead_track = file["Lead"]
    pressed = [(t, m.note, m.value) for t, m in lead_track if m.type == "polytouch"]
    assert {pitch for _, pitch, value in pressed if value} == {60, 62}
    for pitch, expected in ((60, [24, 0, 0]), (62, [0, 24, 0])):
        values = [(t, v) for t, p, v in pressed if p == pitch]
        assert [at(values, t) for t in (Q, BAR + Q, 2 * BAR)] == expected
    bend = [(t, m.pitch) for t, m in lead_track if m.type == "pitchwheel"]
    pressure = [(t, m.value) for t, m in lead_track if m.type == "aftertouch"]
    for t in (Q, BAR + Q):
        assert at(cc(file, 11), t) == at(pressure, t) == 24
        assert at(bend, t) == 512  # one eighth of a semitone, range two
    assert (at(cc(file, 11), 2 * BAR), at(pressure, 2 * BAR), at(bend, 2 * BAR)) == (127, 0, 0)


def studio_edit(studio, action, **body):
    status, reply = post(studio, f"/api/{action}", body)
    assert status == 200, reply
    return reply


def test_a_cut_pass_leaves_a_transition_into_the_values_it_led_to(empty):
    start(empty, 3, bpm=120, key="C")
    settings(empty, repeat_bars=repeat(2, 2, count=2),
             tempo_map=[{"bar": 2, "pass": 2, "bpm": 72}],
             key_changes=[{"bar": 2, "pass": 2, "key": "D"}])
    full = midi(empty)
    settings(empty, repeat_bars=repeat(2, 2, count=1))
    shortened = midi(empty)
    for file, right in ((full, 3 * BAR), (shortened, 2 * BAR)):
        assert at(tempos(file), 2 * BAR - 1) == us(120) and at(keys(file), 2 * BAR - 1) == "C"
        assert at(tempos(file), right) == us(72) and at(keys(file), right) == "D"


def test_a_hidden_curve_jump_into_the_ending_plays_at_the_transition(empty):
    start(empty, 4)
    settings(empty, appended_bars={"bars": 1})
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 27, "step"], ["3:2:0", 103]))
    resize(empty, bars=2)
    assert at(cc(midi(empty), 11), 2 * BAR) == 103


def test_moving_a_repeat_redraws_which_bars_its_pass_marks_reach(empty):
    start(empty, 4, bpm=120, key="C")
    settings(empty, repeat_bars=repeat(2, 2, count=2),
             tempo_map=[{"bar": 2, "pass": 2, "bpm": 72, "ramp": True}],
             key_changes=[{"bar": 2, "pass": 2, "key": "D"}])
    moved = settings(empty, repeat_bars=repeat(3, 3, count=2))
    assert moved["bar_count"] == 5
    assert at(tempos(midi(empty)), BAR) == us(120) and at(keys(midi(empty)), 4 * BAR) == "C"
    settings(empty, repeat_bars=repeat(2, 2, count=2))
    assert at(tempos(midi(empty)), BAR) == us(96) and at(keys(midi(empty)), 4 * BAR) == "D"


def test_last_settings_move_to_the_remaining_occurrence_and_back_on_revert(empty):
    first, _ = start(empty, 2, order=("A", "A"), bpm=120, key="C")
    marked = settings(empty, tempo_map=[{"bar": 1, "bpm": 80}], key_changes=[{"bar": 1, "key": "A"}])
    call(empty, "set_structure", occurrences=[first])
    assert tempos(midi(empty)) == [(0, us(80))] and keys(midi(empty)) == [(0, "A")]
    call(empty, "revert", to_revision=marked["revision"])
    assert tempos(midi(empty)) == [(0, us(120)), (2 * BAR, us(80))]


def test_pass_interior_marks_play_wherever_the_pass_plays(empty):
    first, _ = start(empty, 2, order=("A", "A"), bpm=120, key="C")
    lead(empty)
    write(empty, [{**NOTE, "position": "2:2:0", "duration": "8n"}])
    position = {"bar": 2, "pass": 2}
    settings(empty, repeat_bars=repeat(2, 2, count=2),
             tempo_map=[{**position, "beat": 2, "bpm": 80}, {**position, "beat": 3, "bpm": 120}],
             key_changes=[{**position, "beat": 2, "key": "D"}, {**position, "beat": 3, "key": "C"}])
    call(empty, "set_structure", occurrences=[first])
    file = midi(empty)
    assert at(tempos(file), 2 * BAR) == us(120) and at(keys(file), 2 * BAR) == "C"
    assert at(tempos(file), 2 * BAR + Q) == us(80) and at(keys(file), 2 * BAR + Q) == "D"
    with serving(empty["ws"], empty["store"]) as studio:
        studio_edit(studio, "undo")
        assert at(tempos(midi(empty)), 4 * BAR + Q) == us(80)
        studio_edit(studio, "redo")
    assert at(tempos(midi(empty)), 2 * BAR + Q) == us(80)


def test_a_mark_whose_pass_left_and_returned_plays_again(empty):
    start(empty, 3, bpm=120)
    row = repeat(2, 2, count=2)
    before = settings(empty, repeat_bars=row, tempo_map=[{"bar": 2, "pass": 2, "bpm": 79}])
    settings(empty, unset=["repeat_bars"])
    assert read_settings(empty)["tempo_map"] == [{"bar": 2, "pass": 2, "bpm": 79}]
    settings(empty, repeat_bars=row)
    assert at(tempos(midi(empty)), 2 * BAR) == us(79)
    call(empty, "set_song_info", key="D")
    call(empty, "revert", to_revision=before["revision"])
    assert at(tempos(midi(empty)), 2 * BAR) == us(79)


def test_a_future_only_curve_takes_no_channel_until_an_ending_holds_it(empty):
    start(empty, 4)
    lead(empty)
    write(empty, controllers=expression(["3:2:0", 52]))
    resize(empty, bars=2)
    for i in range(15):
        name = f"Strings {i + 1}"
        call(empty, "create_track", track=name, instrument="Violin")
        write(empty, [NOTE], track=name)
    assert "Lead" not in midi(empty)  # its only point is past what plays, so the sixteen tracks fit
    settings(empty, appended_bars={"bars": 1})  # recorded, though the song no longer fits
    assert error(tool(empty, "export_midi"))["code"] == "TOO_MANY_TRACKS"
    assert not Path(str(empty["ws"].common_mid)).exists()
    call(empty, "delete_track", track="Strings 15")
    assert at(cc(midi(empty), 11), 2 * BAR) == 52


def test_written_lengths_and_clip_unset_are_in_the_guide(empty):
    for topic, terms in {
        "structure": ("written_bars", "written_count", "repeat_bars", "appended_bars", "unset"),
        "automation": ("unset", "sustain", "controllers"),
    }.items():
        page = call(empty, "get_guide", topic=topic)["text"]
        assert all(term in page for term in terms), (topic, terms)


def controller(name, *points):
    return {"controller": name, "points": list(points)}


def controls(file, tick, track="Lead"):
    return [(m.control, m.value) for t, m in file[track] if t == tick and m.type == "control_change"]


def test_a_run_start_sends_only_the_lanes_written_in_what_was_skipped(empty):
    start(empty, 3)
    settings(empty, appended_bars={"bars": 1})
    lead(empty)
    call(empty, "set_track", track="Lead", mode_messages=[{"bar": 1, "beat": 3, "message": "reset_all_controllers"}])
    write(empty, controllers=[controller("expression", ["1:1:0", 40]),
                              controller("modulation", ["1:1:0", 0, "step"], ["3:2:0", 80, "step"], ["3:3:0", 60])])
    resize(empty, bars=2)
    file = midi(empty)
    # What the cut bar wrote arrives; what the played bars left (the reset) stays.
    assert controls(file, 2 * BAR) == [(1, 60)]
    assert cc(file, 11) == [(0, 40)]


def test_a_value_written_where_the_playing_resumes_holds_from_there(empty):
    start(empty, 4, bpm=120)
    settings(empty, repeat_bars=repeat(2, 3, count=2), tempo_map=[{"bar": 4, "ramp": True, "bpm": 60}, {"bar": 4, "bpm": 105}])
    assert at(tempos(midi(empty)), 5 * BAR) == us(105)
    settings(empty, repeat_bars=repeat(2, 3, count=1))
    # The ramp's steps in the cut pass do not follow the jump written where the playing resumes.
    assert at(tempos(midi(empty)), 3 * BAR) == us(105)


def test_an_nrpn_value_written_where_nothing_plays_does_not_reach_the_next_occurrence(empty):
    start(empty, 3, order=("A", "B"))
    lead(empty)
    write(empty, parameters=[{"nrpn": [1, 32], "points": [["1:1:0", 40, "step"], ["3:1:0", 95]]}])
    resize(empty, bars=2)
    assert all(v != 95 for _, v in cc(midi(empty), 6))


def test_a_curve_whose_only_point_is_past_a_cut_sends_nothing_at_a_repeat(empty):
    start(empty, 4)
    settings(empty, repeat_bars=repeat(2, 2, count=2))
    lead(empty)
    write(empty, controllers=expression(["4:1:0", 92]))
    resize(empty, bars=2)
    assert section(empty)["clips"]["Lead"]["automation"] == []
    assert cc(midi(empty), 11) == [(0, 127)]  # the section's start only


def test_key_pressure_transposition_stops_is_not_listed_as_playing(empty):
    start(empty, 1)
    settings(empty, transpose=2)
    lead(empty)
    write(empty, [NOTE], key_pressure=[{"pitch": 127, "points": [["1:1:0", 40]]}])
    assert section(empty)["clips"]["Lead"]["automation"] == []
    assert call(empty, "get_state", detail="notes", track="Lead", section="A")["automation"] == []
    assert not any(m.type == "polytouch" for _, m in midi(empty)["Lead"])


def test_a_key_change_where_the_song_now_ends_does_not_play(empty):
    start(empty, 3, key="C")
    settings(empty, key_changes=[{"bar": 3, "key": "D"}])
    cut = resize(empty, bars=2)
    assert any("key_changes[0]" in line for line in cut["not_played"])
    assert keys(midi(empty)) == [(0, "C")]
    resize(empty, bars=3)
    assert keys(midi(empty)) == [(0, "C"), (2 * BAR, "D")]


def test_the_song_end_carries_an_arrival_but_no_jump_written_there(empty):
    start(empty, 3, bpm=120)
    settings(empty, tempo_map=[{"bar": 3, "ramp": True, "bpm": 60}, {"bar": 3, "bpm": 90}])
    resize(empty, bars=2)
    assert [v for t, v in tempos(midi(empty)) if t == 2 * BAR] == [us(60)]
    resize(empty, written_bars=2)
    assert [v for t, v in tempos(midi(empty)) if t == 2 * BAR] == [us(60)]


def test_a_repeat_returning_where_the_song_ends_sends_nothing_there(empty):
    start(empty, 3)
    settings(empty, repeat_bars=repeat(2, 3, count=3))
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 20, "step"], ["2:1:0", 40], ["3:4:0", 100]))
    settings(empty, repeat_bars=repeat(2, 3, count=2, written_count=3))
    # Pass 2 ends on 100 and the song ends where pass 3 would return to 40: nothing is sent there.
    last_tick, last_value = cc(midi(empty), 11)[-1]
    assert last_tick <= 4 * BAR + 3 * Q and last_value == 100


def test_a_curve_whose_first_point_lies_where_the_song_now_ends_plays_nothing(empty):
    start(empty, 3)
    lead(empty, "Acoustic Grand Piano")
    write(empty, [{**NOTE, "position": "2:1:0", "duration": "1n"}], controllers=[controller("sustain", ["3:1:0", 127, "step"])])
    resize(empty, bars=2)
    # Nothing leads to a curve's first point, so the song's end does not reach it: the last note is not held.
    assert cc(midi(empty), 64) == [(0, 0)]
    assert section(empty)["clips"]["Lead"]["automation"] == []


def test_a_repeat_pass_sends_again_what_it_reads_at_its_start(empty):
    start(empty, 1)
    settings(empty, repeat_bars=repeat(1, 1, count=2))
    lead(empty)
    # Portamento control is consumed by the next note: each pass must arm its own glide.
    write(empty, [NOTE], controllers=[controller(84, ["1:1:0", 48, "step"])])
    assert cc(midi(empty), 84) == [(0, 48), (BAR, 48)]


def test_a_skipped_pass_that_changes_nothing_sends_nothing_where_the_playing_resumes(empty):
    start(empty, 3)
    settings(empty, repeat_bars=repeat(2, 2, count=2))
    lead(empty)
    write(empty, [{**NOTE, "position": f"{bar}:1:0", "pitch": pitch, "duration": "2n."} for bar, pitch in ((1, 60), (2, 64), (3, 67))],
          controllers=[controller(84, ["1:1:0", 48, "step"])])
    settings(empty, repeat_bars=repeat(2, 2, count=1))
    # Bar 3's note glided from nothing before the cut; sending the held value again would arm a glide there.
    assert cc(midi(empty), 84) == [(0, 48)]


def test_a_repeat_pass_sends_no_parameter_value_unknown_at_its_start(empty):
    start(empty, 1)
    settings(empty, repeat_bars=repeat(1, 1, count=2))
    call(empty, "create_track", track="Drums", instrument="drums")
    write(empty, [{"position": f"1:{beat}:0", "pitch": 38, "duration": "8n"} for beat in (1, 2, 3)], track="Drums",
          parameters=[{"nrpn": [26, 38], "points": [["1:2:0", 100, "step"], ["1:3:0", 0, "step"]]}])
    # The snare's level was not known before its first point, so the second pass sends none at its start:
    # what the first pass left there (0) is not what the pass started with.
    entries = [t for t, m in midi(empty)["Drums"] if m.type == "control_change" and m.control == 6]
    assert entries == [Q, 2 * Q, BAR + Q, BAR + 2 * Q]


def test_a_write_left_unchanged_by_kept_entries_points_to_unset(empty):
    start(empty, 4, bpm=120)
    settings(empty, tempo_map=[{"bar": 5, "bpm": 60, "ramp": True}])
    lead(empty)
    write(empty, [NOTE], controllers=expression(["1:1:0", 100], ["4:1:0", 40]))
    resize(empty, bars=2)
    # The kept target and point still shape what plays, so leaving them out changes nothing.
    tempo = error(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": LAST, "tempo_map": []}]}))
    clip = error(tool(empty, "write_clips", {"track": "Lead", "clips": [
        {"section": "A", "kind": "notes", "notes": [NOTE], "controllers": expression(["1:1:0", 100])}]}))
    assert tempo["code"] == clip["code"] == "NO_CHANGE"
    assert "tempo_map[0]" in tempo["hint"] and "unset" in tempo["hint"]
    assert "controllers[0].points[1]" in clip["hint"] and "unset" in clip["hint"]
    # A write that gives none of the lists holding them is not told about them.
    assert "unset" not in error(tool(empty, "set_song_info", {"title": call(empty, "get_state")["title"]}))["hint"]
