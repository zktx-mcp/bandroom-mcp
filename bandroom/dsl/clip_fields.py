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


class CurveField(NamedTuple):
    """An automation field of a clip: the kind of curve it holds and, for a list of curves, the key that names what a
    curve of it moves (a controller, a pitch for key pressure, an NRPN) and an example curve for its errors. A field
    without a key holds one curve."""

    kind: str
    key: str | None = None
    example: str = ""


# Every automation field of a clip, by its name, in the order a clip's automation is read: the one place that says
# which fields are lists of curves, what names each curve of them, and what kind of curve each holds.
CURVES: dict[str, CurveField] = {
    "controllers": CurveField(CONTROLLER, "controller", '{"controller": "expression", "points": [["1:1:0", 60]]}'),
    "key_pressure": CurveField(KEY_PRESSURE, "pitch", '{"pitch": "C4", "points": [["1:1:0", 0], ["1:2:0", 80]]}'),
    "parameters": CurveField(PARAMETER, "nrpn", '{"nrpn": [1, 32], "points": [["1:1:0", 64]]}'),
    "bend": CurveField(BEND),
    "key_bend": CurveField(KEY_BEND, "pitch", '{"pitch": "E4", "points": [["1:1:0", 0], ["1:2:0", 2]]}'),
    "pressure": CurveField(PRESSURE),
}
CURVE_FIELDS = tuple(CURVES)
# The lists of curves a clip carries, each with its key; the curves a clip carries one of.
CURVE_KEYS = {field: curve.key for field, curve in CURVES.items() if curve.key is not None}
SINGLE_CURVES = tuple(field for field, curve in CURVES.items() if curve.key is None)
CLIP_FIELDS = frozenset({"section", "kind", "notes", *CURVE_FIELDS})


def clip_curves(clip: dict[str, Any], field: str) -> list[tuple[int | None, Any]]:
    """The curves a clip's automation ``field`` holds, as written, in clip order: each with its index in the field's
    list, or None in a field of one curve. A field the clip does not give holds none."""
    if CURVES[field].key is None:
        return [] if clip.get(field) is None else [(None, clip[field])]
    return list(enumerate(clip.get(field, [])))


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


def written_bends(clip: dict[str, Any]) -> list[tuple[float, str, int | None, int]]:
    """How far each written point of a clip's bends reaches, in semitones either way, of the channel or of one key and
    kept ones included, with the field and the index of its curve (``clip_curves``) and its own index there."""
    return [(max(map(abs, point_values(point))), field, i, n) for field, form in CURVES.items() if form.kind in BENDS
            for i, curve in clip_curves(clip, field) for n, point in enumerate(curve.get("points", []))]
