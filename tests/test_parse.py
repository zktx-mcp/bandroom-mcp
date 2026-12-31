from fractions import Fraction

import pytest

from bandroom.dsl.parse import Grid, TimeSig, chord_intervals, format_position, parse_duration, parse_pitch, parse_position, parse_time_sig
from bandroom.errors import BandroomError


@pytest.mark.parametrize(
    ("text", "ticks"),
    [("1n", 1920), ("2n", 960), ("4n", 480), ("8n", 240), ("16n", 120), ("32n", 60), ("4n.", 720), ("8n.", 360), ("8t", 160), ("4t", 320), (90, 90), (0, 0)],
)
def test_lengths(text, ticks):
    assert parse_duration(text) == ticks


@pytest.mark.parametrize("bad", ["3n", "4", "4n..", "1t", "", -5, True, False])
def test_bad_lengths(bad):
    with pytest.raises(BandroomError) as exc:
        parse_duration(bad, where="x")
    assert exc.value.code == "BAD_DURATION"


@pytest.mark.parametrize(("text", "number"), [("C4", 60), ("A4", 69), ("C#4", 61), ("Db4", 61), ("B3", 59), ("Cb4", 59), ("C-1", 0), ("G9", 127), ("e5", 76), (64, 64)])
def test_pitches(text, number):
    assert parse_pitch(text) == number


@pytest.mark.parametrize("bad", ["H4", "C10", "G#9", "C", 128, -1, "60"])
def test_bad_pitches(bad):
    with pytest.raises(BandroomError) as exc:
        parse_pitch(bad)
    assert exc.value.code == "BAD_PITCH"


def test_positions_four_four():
    ts = Grid((TimeSig(4, 4),))
    assert parse_position("1:1:0", ts) == 0
    assert parse_position("5:3:240", ts) == 4 * 1920 + 2 * 480 + 240
    assert format_position(4 * 1920 + 2 * 480 + 240, ts) == "5:3:240"


def test_a_negative_tick_is_just_before_the_beat():
    ts = Grid((TimeSig(4, 4),))
    assert parse_position("2:1:-6", ts) == parse_position("1:4:474", ts) == 1914
    assert parse_position("1:2:-7", ts) == 473
    for bad in ("1:1:-1", "2:1:-480", "1:2:-481"):  # before the section, or more than a beat back
        with pytest.raises(BandroomError) as err:
            parse_position(bad, ts)
        assert err.value.code == "BAD_POSITION" and "negative" in err.value.hint


def test_positions_six_eight():
    ts = parse_time_sig("6/8")
    assert ts.ticks_per_beat == 240 and ts.ticks_per_bar == 1440
    assert parse_position("2:6:0", Grid((ts,))) == 1440 + 5 * 240


@pytest.mark.parametrize("bad", ["0:1:0", "1:0:0", "1:5:0", "1:1:480", "1-1-0", "1:1"])
def test_bad_positions(bad):
    with pytest.raises(BandroomError) as exc:
        parse_position(bad, Grid((TimeSig(4, 4),)))
    assert exc.value.code == "BAD_POSITION"


@pytest.mark.parametrize("bad", ["4/3", "0/4", "256/4", "4/255", "4", "four/4"])
def test_bad_time_sigs(bad):
    with pytest.raises(BandroomError):
        parse_time_sig(bad)


def test_time_sigs_reach_what_a_midi_file_holds():
    # A 256th note divides a quarter by 64, spanning exactly seven and a half score ticks.
    assert parse_time_sig("4/256").ticks_per_beat == Fraction(15, 2)
    assert parse_time_sig("255/128").ticks_per_bar == 255 * 15 and parse_time_sig("33/64").ticks_per_beat == 30


def test_the_layout_places_every_bar_section_and_the_song_end():
    from bandroom.core.layout import layout_of

    layout = layout_of({
        "sections": {"A": {"id": "2.0", "bars": 2, "time_sig": "6/8"}, "B": {"id": "2.1", "bars": 1, "time_sig": "2/4"}, "C": {"id": "2.2", "bars": 2, "time_sig": "6/8"},
                     "Aside": {"id": "2.3", "bars": 4, "time_sig": "4/4"}},
        "order": ["A", "B", "C"],
    })
    assert [(b.number, b.start, b.ticks, b.beat_ticks) for b in layout.bars[:4]] == [(1, 0, 1440, 240), (2, 1440, 1440, 240), (3, 2880, 960, 480), (4, 3840, 1440, 240)]
    assert layout.tick(2, 4, 10) == 1440 + 3 * 240 + 10
    assert layout.tick(6) == layout.end == 3840 + 2 * 1440  # the bar after the last one is the end of the song
    assert [(s.name, s.start_bar, s.end_bar) for s in layout.sections] == [("A", 1, 2), ("B", 3, 3), ("C", 4, 5)]
    assert [(s.name, first, last) for s, first, last in layout.crossing(2, 4)] == [("A", 2, 2), ("B", 1, 1), ("C", 1, 1)]
    assert layout.played_tick({"section": "2.2", "bar": 1, "beat": 2}) == 3840 + 240
    # 2/4 has no third beat, and a section out of the order plays nothing: kept, not played
    assert layout.played_tick({"section": "2.1", "bar": 1, "beat": 3}) is None and layout.played_tick({"section": "2.3", "bar": 1}) is None


def test_positions_follow_each_bars_time_signature():

    grid = Grid((TimeSig(4, 4), TimeSig(3, 4), TimeSig(6, 8)))  # bars past the third stay in 6/8
    for text, tick in (("1:1:0", 0), ("2:1:0", 1920), ("2:3:0", 2880), ("3:1:0", 3360), ("3:6:0", 4560), ("4:1:0", 4800), ("5:2:10", 6490)):
        assert parse_position(text, grid) == tick and format_position(tick, grid) == text
    with pytest.raises(BandroomError) as err:
        parse_position("2:4:0", grid)  # bar 2 has three beats
    assert err.value.code == "BAD_POSITION" and "1-3" in err.value.hint
    assert grid.bars_in(1920 + 1440 + 1440) == 3 and grid.bar_start(5) == 6240


def test_chord_beats_are_whole_or_decimal_numbers_that_fill_the_bar() -> None:
    assert chord_intervals(["C:1.5", "G:2.5"], 4) == [("C", 0, Fraction(3, 2)), ("G", Fraction(3, 2), 4)]
    assert chord_intervals(["C", "F", "G"], 4) == [("C", 0, Fraction(4, 3)), ("F", Fraction(4, 3), Fraction(8, 3)), ("G", Fraction(8, 3), 4)]  # shared evenly, exactly
    assert chord_intervals(["C:7/3", "F"], 4) == [("C:7/3", 0, 2), ("F", 2, 4)]
    assert chord_intervals(["C:3", "G"], 4) is None  # beats for some chords only
    assert chord_intervals(["C:1", "G:1"], 4) is None  # beats that do not fill the bar


def test_bars_are_found_by_their_starts_in_any_mix_of_time_signatures() -> None:
    """Bar starts and whole bars in a span agree with adding the bars one by one, past the listed bars too."""
    grid = Grid(tuple(map(parse_time_sig, ["4/4", "3/4", "7/8", "5/16", "4/4"])))
    starts = [0]
    for bar in range(1, 12):
        starts.append(starts[-1] + grid.time_sig(bar).ticks_per_bar)
    assert [grid.bar_start(bar) for bar in range(1, 13)] == starts
    for ticks in [0, 1, *starts, *(s - 1 for s in starts[1:]), starts[-1] + 5000]:
        assert grid.bars_in(ticks) == sum(1 for s in starts[1:] if s <= ticks) + max(0, ticks - starts[-1]) // 1920 * (ticks > starts[-1])
