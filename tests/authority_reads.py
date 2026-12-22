"""Adapters for bar reads and the studio timeline. Keep values attached to their track, lane and time."""

from __future__ import annotations

from .authority_support import BAR, Q, ask, track_row


def performed(session, first, last=None):
    bars = str(first) if last is None else f"{first}-{last}"
    return ask(session, "get_state", detail="performed", bars=bars)


def bar_rows(answer):
    rows = answer.get("bars", answer.get("performed"))
    if isinstance(rows, dict):
        return {int(number): row for number, row in rows.items()}
    assert isinstance(rows, list), ("No performed bars", answer.keys())
    indexed = {row.get("song_bar", row.get("bar")): row for row in rows}
    assert len(indexed) == len(rows) and None not in indexed, rows
    return indexed


def bar(session, number):
    rows = bar_rows(performed(session, number))
    assert list(rows) == [number]
    return rows[number]


def tick_of(position):
    """A song position as the performed read writes it ("bar:beat:tick"), in ticks: these songs are in 4/4."""
    if isinstance(position, int):
        return position
    bar_number, beat, tick = map(int, position.split(":"))
    return (bar_number - 1) * BAR + (beat - 1) * Q + tick


def point(pair):
    if isinstance(pair, dict):
        return pair["tick"], pair["value"]
    tick, value, *_ = pair
    return tick_of(tick), value


def lane(view, name, track="Lead"):
    """Read a named series, retaining coincident values in order: a studio lane, or a performed bar's value (one
    value over the bar, from its start, or [position, value] where it changes inside it)."""
    row = held(view, track)
    curves = row.get("automation", row.get("lanes", row))
    if isinstance(curves, list):
        curve, = [c for c in curves if c["name"] == name]
    else:
        curve = curves[name]
    if isinstance(curve, dict):
        curve = curve["points"]
    if isinstance(curve, (int, float)):
        return [((view["bar"] - 1) * BAR, curve)]
    return [point(pair) for pair in curve]


def at(points, tick):
    prior = [(t, v) for t, v in points if t <= tick]
    assert prior, ("No value at tick", tick, points[:3])
    return prior[-1][1]


def breakpoint_rows(song):
    """Timeline breakpoints carry both coordinates and the tempo effective from each change."""
    rows = song.get("breakpoints", song.get("time_map", song.get("tempo_points")))
    assert rows, ("No time map", song.keys())
    for row in rows:
        if isinstance(row, dict):
            yield row["tick"], row["seconds"], row.get("bpm")
        else:
            assert len(row) >= 3 or row[0] == song["total_ticks"], ("Missing seconds or tempo", row)
            yield row[0], row[1], row[2] if len(row) > 2 else None


def held(view, name="Lead"):
    """What a track holds on the one part that receives its channel: a performed bar's values on that part, or the
    studio's track row."""
    row = track_row(view, name)
    if "parts" in row:
        part, = row["parts"].values()
        return part
    return row.get("held", row)


def sound(view, name="Lead"):
    row = held(view, name)
    return row.get("sound", row.get("preset", row))


def check_sound(view, expected):
    actual = sound(view)
    assert actual.get("name", actual.get("instrument_name")) == expected["name"]
    for key in ("bank", "program", "soundfont"):
        assert actual[key] == expected[key], (key, actual, expected)


def check_unavailable(view):
    """Require the explicit answer that nothing is held, with its reason, and no held value anywhere in the read: the
    studio's performance, systems and each track's lanes and sounds, or a performed bar's synthesizer and track
    values."""
    why = view.get("held_unavailable")
    assert isinstance(why, dict) and why.get("code") and why.get("message"), ("No answer that nothing is held", view.keys())
    if "tracks" in view:  # the studio timeline
        assert view["performance"] is None and view["systems"] == []
        assert view["synthesizer"] == {"lanes": []}
        for row in view["tracks"]:
            assert row["lanes"] == [] and row["sounds"] == [], row
    else:  # the performed bars asked for: each there by its number, still telling where and when it plays, with no held value
        rows = bar_rows(view)
        assert rows, ("No performed bar", view.keys())
        for number, row in rows.items():
            assert row.get("occurrence") and row.get("section") and row.get("time_sig") and "seconds" in row, (number, row)
            assert "synthesizer" not in row and "tracks" not in row, (number, row)
