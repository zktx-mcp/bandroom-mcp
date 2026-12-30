"""The fields of a notes clip: what a clip holds, and the automation curves it carries."""

from __future__ import annotations

from typing import Any, NamedTuple


# The kinds of curve a clip carries, each by its one name (``Curve.kind``), wherever a curve of that kind is read,
# compiled, listed or sent.
CONTROLLER, KEY_PRESSURE, PARAMETER, BEND, KEY_BEND, PRESSURE = (
    "controller", "key_pressure", "parameter", "bend", "key_bend", "pressure")
# The kinds that bend pitch, in semitones, up to the track's bend range: the whole channel, or one of its keys.
BENDS = frozenset({BEND, KEY_BEND})
# The kinds whose curve names a key, so that it moves with the notes of a section played in another key.
KEYED = frozenset({KEY_PRESSURE, KEY_BEND})
# What a note and a curve take to go to another channel than their track's: a MIDI port and a channel, both counted from
# 1 (``core.destinations``). One left out follows the track's.
ROUTE_FIELDS = ("port", "channel")


class Route(NamedTuple):
    """Where a note, a curve or an entry is written to go: the port and channel it names, None for one it leaves to its
    track."""

    port: int | None = None
    channel: int | None = None


FOLLOWS = Route()  # what names neither goes where its track goes


def written_route(item: dict[str, Any]) -> Route:
    return Route(*(item.get(field) for field in ROUTE_FIELDS))


class CurveField(NamedTuple):
    """An automation field of a clip, a list of curves: the kind of curve it holds, the key that names what a curve of it
    moves (a controller, a pitch for key pressure, an NRPN; None where a curve moves its whole channel) and an example
    curve for its errors."""

    kind: str
    key: str | None
    example: str


# Every automation field of a clip, by its name, in the order a clip's automation is read: the one place that says
# what names each curve of a field, and what kind of curve it holds.
CURVES: dict[str, CurveField] = {
    "controllers": CurveField(CONTROLLER, "controller", '{"controller": "expression", "points": [["1:1:0", 60]]}'),
    "key_pressure": CurveField(KEY_PRESSURE, "pitch", '{"pitch": "C4", "points": [["1:1:0", 0], ["1:2:0", 80]]}'),
    "parameters": CurveField(PARAMETER, "nrpn", '{"nrpn": [1, 32], "points": [["1:1:0", 64]]}'),
    "bend": CurveField(BEND, None, '{"points": [["1:1:0", 0], ["1:2:0", 2]]}'),
    "key_bend": CurveField(KEY_BEND, "pitch", '{"pitch": "E4", "points": [["1:1:0", 0], ["1:2:0", 2]]}'),
    "pressure": CurveField(PRESSURE, None, '{"points": [["1:1:0", 0], ["1:2:0", 90]]}'),
}
CURVE_FIELDS = tuple(CURVES)
CLIP_FIELDS = frozenset({"section", "kind", "notes", *CURVE_FIELDS})


def clip_curves(clip: dict[str, Any], field: str) -> list[tuple[int, Any]]:
    """The curves a clip's automation ``field`` holds, as written, in clip order: each with its index in the field's
    list. A field the clip does not give holds none."""
    return list(enumerate(clip.get(field) or []))


# What a curve of ``parameters`` may say beside its points: true sends the data entry LSB with every value, as a fraction
# among its values does (``Curve.fine``).
FINE = "fine"
# What a cut move gives (an object among a curve's points): the part of a move between two points that a copied range of
# bars holds. Where the kept part starts; where the move started and the value there, and where it was going and the
# value there, each as [ticks from the position, value]; and how many ticks of it are kept, after which its last value
# holds. The value at the position is the move's own there, worked out and never written.
CUT_FIELDS = ("position", "from", "to", "ticks", "shape", "tick_order")


def point_position(point: Any) -> str:
    """The position of a written curve point, or of a cut move."""
    return point["position"] if isinstance(point, dict) else point[0]


def point_at(point: Any, position: str) -> Any:
    """A written curve point, or a cut move, at another position."""
    return {**point, "position": position} if isinstance(point, dict) else [position, *point[1:]]


def point_values(point: Any) -> tuple[float, ...]:
    """The values a written curve point gives: its own, or the two a cut move runs between."""
    return (point["from"][1], point["to"][1]) if isinstance(point, dict) else (point[1],)


def written_bends(clip: dict[str, Any]) -> list[tuple[float, str, int, int]]:
    """How far each written point of a clip's bends reaches, in semitones either way, of the channel or of one key and
    kept ones included, with the field and the index of its curve (``clip_curves``) and its own index there."""
    return [(max(map(abs, point_values(point))), field, i, n) for field, form in CURVES.items() if form.kind in BENDS
            for i, curve in clip_curves(clip, field) for n, point in enumerate(curve.get("points", []))]
