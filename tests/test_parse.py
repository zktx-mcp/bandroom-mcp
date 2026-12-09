from fractions import Fraction

import pytest

from bandroom.dsl.parse import Grid, TimeSig, chord_lengths, format_position, parse_duration, parse_pitch, parse_position, parse_time_sig
from bandroom.errors import BandroomError


@pytest.mark.parametrize(
    ("text", "ticks"),
    [("1n", 1920), ("2n", 960), ("4n", 480), ("8n", 240), ("16n", 120), ("32n", 60), ("4n.", 720), ("8n.", 360), ("8t", 160), ("4t", 320), (90, 90)],
)
def test_lengths(text, ticks):
    assert parse_duration(text) == ticks


@pytest.mark.parametrize("bad", ["3n", "4", "4n..", "1t", "", 0, -5, True])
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


@pytest.mark.parametrize("bad", ["4/3", "0/4", "256/4", "4/256", "4", "four/4"])
def test_bad_time_sigs(bad):
    with pytest.raises(BandroomError):
        parse_time_sig(bad)


def test_time_sigs_reach_what_a_midi_file_holds():
    # A numerator is one byte; a beat of 1/128 is still a whole number of ticks (15).
    assert parse_time_sig("255/128").ticks_per_bar == 255 * 15 and parse_time_sig("33/64").ticks_per_beat == 30


def test_the_layout_places_every_bar_occurrence_and_the_song_end():
    from bandroom.core.layout import layout_of

    song = {"time_sig": "6/8", "time_sig_changes": [{"bar": 4, "time_sig": "2/4"}]}
    layout = layout_of(song, [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}])
    assert [(b.number, b.start, b.ticks, b.beat_ticks) for b in layout.bars[:4]] == [(1, 0, 1440, 240), (2, 1440, 1440, 240), (3, 2880, 1440, 240), (4, 4320, 960, 480)]
    assert layout.tick(2, 4, 10) == 1440 + 3 * 240 + 10
    assert layout.tick(6) == layout.end == 4320 + 2 * 960  # the bar after the last one is the end of the song
    assert [(o.name, o.number, o.start_bar) for o in layout.occurrences] == [("A", 1, 1), ("B", 1, 3), ("A", 2, 4)]
    assert layout.repeat_conflicts() == [("A", 1, 4)]  # A is in 6/8 at bar 1 and in 2/4 at bar 4
    assert [(s.occurrence.name, s.occurrence.number, s.from_bar, s.to_bar) for s in layout.split(2, 4)] == [("A", 1, 2, 2), ("B", 1, 1, 1), ("A", 2, 1, 1)]
    assert layout.played_tick({"bar": 4, "beat": 3}) is None  # 2/4 has no third beat: kept, not played


def test_positions_follow_each_bars_time_signature():

    grid = Grid((TimeSig(4, 4), TimeSig(3, 4), TimeSig(6, 8)))  # bars past the third stay in 6/8
    for text, tick in (("1:1:0", 0), ("2:1:0", 1920), ("2:3:0", 2880), ("3:1:0", 3360), ("3:6:0", 4560), ("4:1:0", 4800), ("5:2:10", 6490)):
        assert parse_position(text, grid) == tick and format_position(tick, grid) == text
    with pytest.raises(BandroomError) as err:
        parse_position("2:4:0", grid)  # bar 2 has three beats
    assert err.value.code == "BAD_POSITION" and "1-3" in err.value.hint
    assert grid.bars_in(1920 + 1440 + 1440) == 3 and grid.bar_start(5) == 6240


def test_chord_beats_are_whole_or_decimal_numbers_that_fill_the_bar() -> None:
    assert chord_lengths(["C:1.5", "G:2.5"], 4) == [Fraction(3, 2), Fraction(5, 2)]
    assert chord_lengths(["C", "F", "G"], 4) == [Fraction(4, 3)] * 3  # shared evenly, exactly
    assert chord_lengths(["C:7/3", "F"], 4) == [2, 2]  # not a number of beats: part of the chord's name
    assert chord_lengths(["C:3", "G"], 4) is None  # beats for some chords only
    assert chord_lengths(["C:1", "G:1"], 4) is None  # beats that do not fill the bar


def test_bars_are_found_by_their_starts_in_any_mix_of_time_signatures() -> None:
    """Bar starts and whole bars in a span agree with adding the bars one by one, past the listed bars too."""
    grid = Grid(tuple(map(parse_time_sig, ["4/4", "3/4", "7/8", "5/16", "4/4"])))
    starts = [0]
    for bar in range(1, 12):
        starts.append(starts[-1] + grid.time_sig(bar).ticks_per_bar)
    assert [grid.bar_start(bar) for bar in range(1, 13)] == starts
    for ticks in [0, 1, *starts, *(s - 1 for s in starts[1:]), starts[-1] + 5000]:
        assert grid.bars_in(ticks) == sum(1 for s in starts[1:] if s <= ticks) + max(0, ticks - starts[-1]) // 1920 * (ticks > starts[-1])
