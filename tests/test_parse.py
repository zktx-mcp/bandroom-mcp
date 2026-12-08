import pytest

from bandroom.dsl.parse import TimeSig, format_position, parse_duration, parse_pitch, parse_position, parse_time_sig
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
    ts = TimeSig(4, 4)
    assert parse_position("1:1:0", ts) == 0
    assert parse_position("5:3:240", ts) == 4 * 1920 + 2 * 480 + 240
    assert format_position(4 * 1920 + 2 * 480 + 240, ts) == "5:3:240"


def test_a_negative_tick_is_just_before_the_beat():
    ts = TimeSig(4, 4)
    assert parse_position("2:1:-6", ts) == parse_position("1:4:474", ts) == 1914
    assert parse_position("1:2:-7", ts) == 473
    for bad in ("1:1:-1", "2:1:-480", "1:2:-481"):  # before the section, or more than a beat back
        with pytest.raises(BandroomError) as err:
            parse_position(bad, ts)
        assert err.value.code == "BAD_POSITION" and "negative" in err.value.hint


def test_positions_six_eight():
    ts = parse_time_sig("6/8")
    assert ts.ticks_per_beat == 240 and ts.ticks_per_bar == 1440
    assert parse_position("2:6:0", ts) == 1440 + 5 * 240


@pytest.mark.parametrize("bad", ["0:1:0", "1:0:0", "1:5:0", "1:1:480", "1-1-0", "1:1"])
def test_bad_positions(bad):
    with pytest.raises(BandroomError) as exc:
        parse_position(bad, TimeSig(4, 4))
    assert exc.value.code == "BAD_POSITION"


@pytest.mark.parametrize("bad", ["4/3", "0/4", "33/4", "4", "four/4"])
def test_bad_time_sigs(bad):
    with pytest.raises(BandroomError):
        parse_time_sig(bad)


def test_the_bar_table_places_every_bar_and_the_song_end():
    from bandroom.core.state import bar_at, bar_table, tick_at

    state = {"song": {"time_sig": "6/8"}, "structure": {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}]}}
    bars = bar_table(state)
    assert [(b.number, b.start, b.ticks, b.beat_ticks) for b in bars] == [(1, 0, 1440, 240), (2, 1440, 1440, 240), (3, 2880, 1440, 240)]
    assert tick_at(bars, 2, 4, 10) == 1440 + 3 * 240 + 10
    assert tick_at(bars, 4) == 3 * 1440  # the bar after the last one is the end of the song
    assert [bar_at(bars, t).number for t in (0, 1439, 1440, 2880, 99999)] == [1, 1, 2, 3, 3]


def test_positions_follow_each_bars_time_signature():
    from bandroom.dsl.parse import Grid

    grid = Grid((TimeSig(4, 4), TimeSig(3, 4), TimeSig(6, 8)))  # bars past the third stay in 6/8
    for text, tick in (("1:1:0", 0), ("2:1:0", 1920), ("2:3:0", 2880), ("3:1:0", 3360), ("3:6:0", 4560), ("4:1:0", 4800), ("5:2:10", 6490)):
        assert parse_position(text, grid) == tick and format_position(tick, grid) == text
    with pytest.raises(BandroomError) as err:
        parse_position("2:4:0", grid)  # bar 2 has three beats
    assert err.value.code == "BAD_POSITION" and "beats run 1-3" in err.value.hint
    assert grid.bars_in(1920 + 1440 + 1440) == 3 and grid.bar_start(5) == 6240
