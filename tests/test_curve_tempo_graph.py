"""Written graphs of tempo, key and automation, and the parts of them that play: a section plays its first bars of what is
written in it, and what is written past them still shapes what leads there."""

from __future__ import annotations

import io
from fractions import Fraction
from pathlib import Path

import mido
import pytest

from .midi_view import song_bytes
from .conftest import (
    error,
    opened,
    payload,
    serving,
    studio_song,
    tool,
)

Q = 480
BAR = 4 * Q
STEP = Q // 4
NOTE = {"position": "1:1:0", "pitch": 60, "duration": "4n"}


def call(s, name, **args):
    return payload(tool(s, name, args))


def start(s, bars, *, after=None, **fields):
    """Section A, and section B of one bar after it where ``after`` gives its fields."""
    sections = [{"name": "A", "bars": bars, **fields}, *([{"name": "B", "bars": 1, **after}] if after is not None else [])]
    return call(s, "set_structure", sections=sections, order=[row["name"] for row in sections])["sections"]


def edit(s, **fields):
    return call(s, "set_structure", sections=[{"name": "A", **fields}])


def section(s):
    return call(s, "get_state", detail="section", section="A")


def lead(s, instrument="Violin"):
    return call(s, "create_track", track="Lead", instrument=instrument)


def write(s, notes=(), *, track="Lead", **fields):
    clip = {"section": "A", "kind": "notes", "notes": list(notes), **fields}
    return call(s, "write_clips", track=track, clips=[clip])


def controller(name, *points):
    return {"controller": name, "points": list(points)}


def expression(*points):
    return [controller("expression", *points)]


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


def test_written_and_played_lengths_survive_replay_and_round_trip(empty):
    start(empty, 5, after={})
    cut = edit(empty, bars=3)
    expected = cut["sections"]
    assert [(row["section"], row["start_bar"], row["bars"]) for row in expected] == [("A", 1, 3), ("B", 4, 1)]
    with opened(empty["ws"]) as fresh:
        summary = call(fresh, "get_state")
        assert summary["sections"] == expected and summary["bar_count"] == 4
        detail = section(fresh)
        assert (detail["bars"], detail["written_bars"]) == (3, 5)
        assert fresh["store"].state["structure"]["sections"]["A"]["written_bars"] == 5
        same = {"sections": [{"name": "A", "bars": 3, "written_bars": 5}]}
        assert error(tool(fresh, "set_structure", same))["code"] == "NO_CHANGE"
        assert call(fresh, "get_state")["revision"] == cut["revision"]


def test_one_bound_moves_the_other_only_when_they_cross(empty):
    start(empty, 4, written_bars=6)

    def check(played, written):
        data = section(empty)
        assert data["bars"] == played == call(empty, "get_state")["bar_count"]
        assert data.get("written_bars", played) == written and ("written_bars" in data) == (written > played)

    check(4, 6)
    for fields, played, written in (({"bars": 5}, 5, 6), ({"written_bars": 7}, 5, 7), ({"written_bars": 3}, 3, 3), ({"bars": 6}, 6, 6)):
        edit(empty, **fields)
        check(played, written)


@pytest.mark.usefixtures("engine_not_run")  # what the synthesizer holds of the cut curve: tests/waiting/curves.py
def test_a_stored_meter_change_dates_both_targets_past_the_end(empty):
    start(empty, 4, bpm=120, time_sig_changes=[{"bar": 3, "time_sig": "3/4"}], tempo_map=[{"bar": 4, "bpm": 54, "ramp": True}])
    lead(empty)
    points = [["4:1:0", 106], ["1:1:0", 40]]
    write(empty, [{**NOTE, "duration": 12 * Q}], controllers=expression(*points),
          pressure={"shape": "smooth", "points": [["1:1:0", 40], ["4:1:0", 106]]})
    target = (4 + 4 + 3) * Q
    full = midi(empty)
    assert at(tempos(full), 2 * Q) == us(108) and at(cc(full, 11), 2 * Q) == 52
    smooth = [(t, m.value) for t, m in full["Lead"] if m.type == "aftertouch"]
    assert 40 < at(smooth, 2 * Q) < 52  # easing in, below the straight line
    trim = edit(empty, bars=2)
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
    assert short[None][-1][0] == end
    with serving(empty["ws"], empty["store"]) as studio:
        timeline = studio_song(studio)
    assert [[tick, us(bpm)] for tick, _, bpm in timeline["time_map"]] == [list(point) for point in expected]
    seconds = sum(value * STEP / Q / 1_000_000 for _, value in expected[:-1])
    assert call(empty, "get_state")["seconds"] == pytest.approx(seconds, abs=0.05)
    # With fewer bars written the section's grid still goes on past them, and still dates what is kept there.
    edit(empty, written_bars=2)
    assert tempos(midi(empty)) == expected and at(cc(midi(empty), 11), 2 * Q) == 52
    back = edit(empty, bars=4)
    for name in ("time_sig_changes", "tempo_map", "controllers"):
        assert any(name in line for line in back["returned"])
    assert at(tempos(midi(empty)), target) == us(54) and at(cc(midi(empty), 11), target) == 106
    assert tempos(midi(empty, trim["revision"])) == expected


def test_exact_song_end_reaches_the_curve_and_tempo_target(empty):
    start(empty, 3, bpm=120, tempo_map=[{"bar": 3, "bpm": 72, "ramp": True}])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 18], ["3:1:0", 118]))
    edit(empty, bars=2)
    file = midi(empty)
    assert tempos(file) == ramp(120, 72, 2 * BAR, 2 * BAR)
    assert at(cc(file, 11), BAR) == 68
    assert cc(file, 11)[-1] == (2 * BAR, 118)


def test_tied_points_in_input_order_and_the_outgoing_shape_survive_a_cut(empty):
    start(empty, 4)
    lead(empty)
    points = [["2:1:0", 100], ["4:1:0", 120], ["1:1:0", 20], ["2:1:0", 36, "step"], ["3:1:0", 60]]
    write(empty, controllers=expression(*points))
    edit(empty, bars=1)
    assert clip(empty)["clip"]["controllers"] == expression(*points)
    values = cc(midi(empty), 11)
    assert at(values, 2 * Q) == 60 and values[-1] == (BAR, 100)  # approaches the first of the tie, and arrives there at the end
    edit(empty, bars=2)
    values = cc(midi(empty), 11)
    # 36 is held through the bar and past it: 60 is not moved to, it begins with the bar that does not play
    assert [at(values, tick) for tick in (BAR, BAR + 2 * Q, 2 * BAR)] == [36, 36, 36] and values[-1] == (BAR, 36)
    edit(empty, bars=3)
    values = cc(midi(empty), 11)
    assert [row for row in values if BAR <= row[0] <= 2 * BAR] == [(BAR, 100), (BAR, 36), (2 * BAR, 60)]  # it plays again with its bar
    assert at(values, 2 * BAR + 2 * Q) == 90 and values[-1] == (3 * BAR, 120)  # and moves on to the last point, reached at the end


def test_what_a_cut_section_was_moving_to_goes_on_until_the_next_section_sets_another(empty):
    start(empty, 3, after={}, bpm=120, key="C", tempo_map=[{"bar": 3, "ramp": True, "bpm": 64}], key_changes=[{"bar": 3, "key": "D"}])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 24], ["3:1:0", 104]))
    edit(empty, bars=2)
    file = midi(empty)
    # The ramp and the curve arrive where the section ends, and hold; the key change written there does not play.
    assert [row for row in tempos(file) if row[0] >= 2 * BAR] == [(2 * BAR, us(64))]
    assert keys(file) == [(0, "C")]
    assert at(cc(file, 11), BAR) == 64
    whole = cc(file, 11)
    assert [row for row in whole if row[0] >= 2 * BAR] == [(2 * BAR, 104)]
    call(empty, "set_structure", sections=[{"name": "A", "bars": 1}, {"name": "B", "bpm": 96, "key": "Am"}])
    file = midi(empty)
    assert tempos(file) == ramp(120, 64, 2 * BAR, BAR) + [(BAR, us(96))]
    assert keys(file) == [(0, "C"), (BAR, "Am")]
    # Where the cut section ends the curve has no point: the 64 it reaches there is held since its last step. The point
    # of the longer section went out at its own tick, though the step before it had its value already.
    line = [(t, round(linear(24, 104, t, 2 * BAR))) for t in range(0, BAR + 1, 20)]
    assert cc(file, 11) == [row for n, row in enumerate(line) if not n or row[1] != line[n - 1][1]]
    assert at(cc(file, 11), BAR // 2) == 44 and cc(file, 11)[-1] == (BAR - 20, 64) and line[-1] == (BAR, 64)
    assert at(whole, 2 * BAR - 1) == 104 and whole[-1] == (2 * BAR, 104)


def test_a_section_end_arrival_is_not_a_bar_for_a_key_change(empty):
    start(empty, 2, bpm=120, tempo_map=[{"bar": 3, "ramp": True, "bpm": 72}])
    assert at(tempos(midi(empty)), BAR) == us(96)
    assert error(tool(empty, "set_structure", {"sections": [{"name": "A", "key_changes": [{"bar": 3, "key": "D"}]}]}))["code"] == "BAD_KEY"
    assert error(tool(empty, "set_structure", {"sections": [{"name": "A", "tempo_map": [{"bar": 3, "bpm": 72}]}]}))["code"] == "BAD_TEMPO"
    assert keys(midi(empty)) == [(0, "Am")]


def test_trimming_keeps_old_points_without_authorizing_new_ones_there(empty):
    start(empty, 4, tempo_map=[{"bar": 4, "bpm": 78, "ramp": True}])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 20], ["4:1:0", 100]))
    trim = edit(empty, bars=1)
    proposal = {"section": "A", "kind": "notes", "notes": [], "controllers": expression(["4:1:0", 85])}
    error(tool(empty, "write_clips", {"track": "Lead", "clips": [proposal]}))
    error(tool(empty, "set_structure", {"sections": [{"name": "A", "tempo_map": [{"bar": 4, "bpm": 65, "ramp": True}]}]}))
    assert call(empty, "get_state")["revision"] == trim["revision"]
    assert section(empty)["tempo_map"] == [{"bar": 4, "bpm": 78, "ramp": True}]
    assert clip(empty)["clip"]["controllers"] == expression(["1:1:0", 20], ["4:1:0", 100])


def test_a_lost_beat_past_the_bars_that_play_still_requires_a_meter_choice(empty):
    start(empty, 3, bpm=120, tempo_map=[{"bar": 2, "beat": 4, "bpm": 77, "ramp": True}], key_changes=[{"bar": 2, "beat": 4, "key": "D"}])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 45], ["3:4:0", 100]))
    cut = edit(empty, bars=1)
    change = {"sections": [{"name": "A", "time_sig": "3/4"}]}
    refused = error(tool(empty, "set_structure", change))
    assert refused["code"] == "TIME_SIG_RESOLUTION_REQUIRED"
    [loss] = refused["affected"]
    assert set(loss["choices"]) == {"delete", "rebar"}
    for field in ("tempo_map", "key_changes", "controllers"):
        assert field in str(loss["items"])
    assert call(empty, "get_state")["revision"] == cut["revision"]
    done = call(empty, "set_structure", **change, time_sig_resolution=[{"section": "A", "choice": "delete"}])
    assert sorted(done["deleted"]) == sorted(loss["items"])
    assert not {"tempo_map", "key_changes"} & set(section(empty))
    assert clip(empty)["clip"]["controllers"] == expression(["1:1:0", 45])
    assert tempos(midi(empty)) == [(0, us(120))]


def test_rebar_pins_both_ends_in_ticks_including_the_unplayed_tail(empty):
    start(empty, 6, bpm=120, tempo_map=[{"bar": 7, "ramp": True, "bpm": 48}])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 30], ["6:2:0", 114]))
    edit(empty, bars=3)
    call(empty, "set_structure", sections=[{"name": "A", "time_sig": "3/4"}], time_sig_resolution=[{"section": "A", "choice": "rebar"}])
    detail = section(empty)
    assert (detail["bars"], detail["written_bars"]) == (4, 8) and detail["tempo_map"] == [{"bar": 9, "ramp": True, "bpm": 48}]
    assert clip(empty)["clip"]["controllers"] == expression(["1:1:0", 30], ["8:1:0", 114])
    file = midi(empty)
    assert file[None][-1][0] == 12 * Q
    assert at(tempos(file), 6 * Q) == us(102) and at(cc(file, 11), 6 * Q) == 54  # 24 quarters to the tempo, 21 to the point
    edit(empty, bars=8)
    file = midi(empty)
    assert file[None][-1][0] == 24 * Q
    assert at(tempos(file), 24 * Q) == us(48) and at(cc(file, 11), 21 * Q) == 114


def test_replacing_visible_points_still_leaves_the_hidden_targets_in_charge(empty):
    target = {"bar": 4, "bpm": 60, "ramp": True}
    start(empty, 4, bpm=120, tempo_map=[{"bar": 1, "bpm": 90}, target])
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 70], ["4:1:0", 100]))
    edit(empty, bars=2)
    edit(empty, tempo_map=[])
    write(empty, controllers=expression(["1:1:0", 40]))
    assert section(empty)["tempo_map"] == [target]
    assert clip(empty)["clip"]["controllers"] == expression(["1:1:0", 40], ["4:1:0", 100])
    file = midi(empty)
    assert at(tempos(file), BAR) == us(100) and at(cc(file, 11), BAR) == 60
    edit(empty, bars=4)
    assert at(cc(midi(empty), 11), BAR) == 60 and at(cc(midi(empty), 11), 3 * BAR) == 100
    edit(empty, bars=2)
    edit(empty, unset=["tempo_map"])
    write(empty, unset=["controllers"])
    edit(empty, bars=4)
    assert tempos(midi(empty)) == [(0, us(120))] and cc(midi(empty), 11) == []


def test_unset_clears_whole_clip_fields_including_every_kept_point(empty):
    start(empty, 4)
    lead(empty)
    points = [["1:1:0", 30], ["3:1:0", 90]]
    write(empty, [NOTE], controllers=[*expression(*points), {"controller": "modulation", "points": points}],
          key_pressure=[{"pitch": 60, "points": points}], pressure={"points": points},
          parameters=[{"nrpn": [1, 32], "points": points}], bend={"points": [["1:1:0", 0], ["3:1:0", 1]]})
    edit(empty, bars=1)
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
    back = edit(empty, bars=4)
    assert not back.get("returned")
    assert clip(empty)["clip"] == {"section": "A", "kind": "notes", "notes": [NOTE]}
    file = midi(empty)
    assert not any(m.type in {"pitchwheel", "polytouch", "aftertouch"} for _, m in file["Lead"])
    assert not any(cc(file, number) for number in (1, 11, 99))


@pytest.mark.usefixtures("engine_not_run")  # whether the track plays is what is written
def test_a_curve_with_every_point_past_the_bars_that_play_makes_no_track_play(empty):
    start(empty, 4)
    lead(empty)
    write(empty, controllers=expression(["1:1:0", 16], ["3:1:0", 52]))
    edit(empty, bars=1)
    write(empty)  # remove all the visible points
    assert clip(empty)["clip"]["controllers"] == expression(["3:1:0", 52])
    assert section(empty)["clips"]["Lead"]["automation"] == []
    assert cc(midi(empty), 11) == []
    with serving(empty["ws"], empty["store"]) as studio:
        assert not studio_song(studio)["tracks"][0]["plays"]
        edit(empty, bars=3)
        assert studio_song(studio)["tracks"][0]["plays"]
    assert section(empty)["clips"]["Lead"]["automation"] == ["expression"]
    assert call(empty, "get_state", detail="notes", track="Lead", section="A")["automation"] == ["expression"]
    assert cc(midi(empty), 11) == [(2 * BAR, 52)]


def test_curves_of_a_transposed_copy_start_again_and_hold_where_each_section_ends(empty):
    start(empty, 3, after={}, key="C")
    lead(empty)
    points = [["1:1:0", 12], ["3:1:0", 108]]
    write(empty, [NOTE], key_pressure=[{"pitch": 60, "points": points}],
          controllers=expression(*points), pressure={"points": points}, bend={"points": [["1:1:0", 0], ["3:1:0", 1]]})
    call(empty, "set_structure", sections=[{"name": "A2", "copy_of": "A", "transpose": 2}], order=["A", "A2", "B"])
    call(empty, "set_structure", sections=[{"name": "A", "bars": 1}, {"name": "A2", "bars": 1}])
    file = midi(empty)
    assert keys(file) == [(0, "C"), (BAR, "D"), (2 * BAR, "C")]
    lead_track = file["Lead"]
    pressed = [(t, m.note, m.value) for t, m in lead_track if m.type == "polytouch"]
    assert {pitch for _, pitch, _ in pressed} == {60, 62}
    one, two = ([(t, v) for t, p, v in pressed if p == pitch] for pitch in (60, 62))
    # the value it reaches at A's end is held from its last step on: nothing of A's curve goes out in A2
    assert [at(one, t) for t in (Q, BAR, BAR + Q, 2 * BAR)] == [24, 60, 60, 60] and one[-1][0] == BAR - 20
    assert two[0] == (BAR, 12) and [at(two, t) for t in (BAR + Q, 2 * BAR)] == [24, 60]
    bend = [(t, m.pitch) for t, m in lead_track if m.type == "pitchwheel"]
    pressure = [(t, m.value) for t, m in lead_track if m.type == "aftertouch"]
    for t in (Q, BAR + Q):
        assert at(cc(file, 11), t) == at(pressure, t) == 24
        assert at(bend, t) == 512  # one eighth of a semitone, range two
    assert (at(cc(file, 11), 2 * BAR), at(pressure, 2 * BAR), at(bend, 2 * BAR)) == (60, 60, 2048)
    assert max(cc(file, 11)[-1][0], pressure[-1][0], bend[-1][0]) == 2 * BAR  # B sends nothing of its own


def test_a_future_only_curve_takes_no_channel_until_its_bars_play(empty):
    start(empty, 4)
    lead(empty)
    write(empty, controllers=expression(["3:2:0", 52]))
    edit(empty, bars=2)
    for i in range(15):
        name = f"Strings {i + 1}"
        call(empty, "create_track", track=name, instrument="Violin")
        write(empty, [NOTE], track=name)
    assert "Lead" not in midi(empty)  # its only point is past what plays, so the sixteen tracks fit
    edit(empty, bars=3)  # recorded, though the song no longer fits
    assert error(tool(empty, "export_midi"))["code"] == "TOO_MANY_TRACKS"
    assert not Path(str(empty["ws"].common_mid)).exists()
    call(empty, "delete_track", track="Strings 15")
    assert cc(midi(empty), 11) == [(2 * BAR + Q, 52)]


def test_written_lengths_and_clip_unset_are_in_the_guide(empty):
    for topic, terms in {
        "structure": ("written_bars", "copy_of", "unset"),
        "automation": ("unset", "sustain", "controllers"),
    }.items():
        page = call(empty, "get_guide", topic=topic)["text"]
        assert all(term in page for term in terms), (topic, terms)


def test_an_nrpn_value_written_past_the_bars_that_play_does_not_reach_the_next_section(empty):
    start(empty, 3, after={})
    lead(empty)
    write(empty, parameters=[{"nrpn": [1, 32], "points": [["1:1:0", 40, "step"], ["3:1:0", 95]]}])
    edit(empty, bars=1)
    assert cc(midi(empty), 6) == [(0, 40)]


def test_key_pressure_transposition_stops_is_not_listed_as_playing(empty):
    start(empty, 1, transpose=2)
    lead(empty)
    write(empty, [NOTE], key_pressure=[{"pitch": 127, "points": [["1:1:0", 40]]}])
    assert section(empty)["clips"]["Lead"]["automation"] == []
    assert call(empty, "get_state", detail="notes", track="Lead", section="A")["automation"] == []
    assert not any(m.type == "polytouch" for _, m in midi(empty)["Lead"])


def test_a_key_change_where_the_song_now_ends_does_not_play(empty):
    start(empty, 3, key="C", key_changes=[{"bar": 3, "key": "D"}])
    cut = edit(empty, bars=2)
    assert any("key_changes[0]" in line for line in cut["not_played"])
    assert keys(midi(empty)) == [(0, "C")]
    edit(empty, bars=3)
    assert keys(midi(empty)) == [(0, "C"), (2 * BAR, "D")]


def test_the_song_end_carries_an_arrival_but_no_jump_written_there(empty):
    start(empty, 3, bpm=120, tempo_map=[{"bar": 3, "ramp": True, "bpm": 60}, {"bar": 3, "bpm": 90}])
    edit(empty, bars=2)
    assert [v for t, v in tempos(midi(empty)) if t == 2 * BAR] == [us(60)]
    edit(empty, written_bars=2)
    assert [v for t, v in tempos(midi(empty)) if t == 2 * BAR] == [us(60)]


def test_a_curve_whose_first_point_lies_where_the_song_now_ends_plays_nothing(empty):
    start(empty, 3)
    lead(empty, "Acoustic Grand Piano")
    write(empty, [{**NOTE, "position": "2:1:0", "duration": "1n"}], controllers=[controller("sustain", ["3:1:0", 127, "step"])])
    edit(empty, bars=2)
    # Nothing leads to a curve's first point, so the song's end does not reach it.
    assert cc(midi(empty), 64) == []
    assert section(empty)["clips"]["Lead"]["automation"] == []


def test_a_portamento_control_at_a_section_end_does_not_arm_the_next_sections_note(empty):
    start(empty, 2, after={})
    lead(empty)
    # It acts on the next note only, so a value a cut brings to the section's end is not sent there.
    write(empty, [NOTE], controllers=[controller(84, ["1:1:0", 48, "step"], ["2:1:0", 50, "step"])])
    edit(empty, bars=1)
    assert cc(midi(empty), 84) == [(0, 48)]


def test_a_write_left_unchanged_by_kept_entries_points_to_unset(empty):
    start(empty, 4, bpm=120, tempo_map=[{"bar": 5, "bpm": 60, "ramp": True}])
    lead(empty)
    write(empty, [NOTE], controllers=expression(["1:1:0", 100], ["4:1:0", 40]))
    edit(empty, bars=2)
    # The kept target and point still shape what plays, so leaving them out changes nothing.
    tempo = error(tool(empty, "set_structure", {"sections": [{"name": "A", "tempo_map": []}]}))
    clip = error(tool(empty, "write_clips", {"track": "Lead", "clips": [
        {"section": "A", "kind": "notes", "notes": [NOTE], "controllers": expression(["1:1:0", 100])}]}))
    assert tempo["code"] == clip["code"] == "NO_CHANGE"
    assert "tempo_map[0]" in tempo["hint"] and "unset" in tempo["hint"]
    assert "controllers[0].points[1]" in clip["hint"] and "unset" in clip["hint"]
    # A write that gives none of the lists holding them is not told about them.
    assert "unset" not in error(tool(empty, "set_song_info", {"title": call(empty, "get_state")["title"]}))["hint"]
