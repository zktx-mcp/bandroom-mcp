"""Compiling a clip: one pass gives everything the clip makes, its notes (with their releases and lyrics) and its curves."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from bandroom.dsl.automation import Curve, curve_identity, curve_shape, parse_curves
from bandroom.dsl.clip_fields import CURVES, clip_curves, point_at, point_position
from bandroom.dsl.compile_notes import COMPILER as NOTES_COMPILER
from bandroom.dsl.compile_notes import Note, Place, compile_notes
from bandroom.dsl.parse import Grid
from bandroom.errors import BandroomError, NotPlayedError
from bandroom.jsonutil import same_value, sha256_hex

CLIP_KINDS = ("drums", "comp", "bass", "arp", "melody", "notes")


@dataclass(frozen=True)
class Compiled:
    """What a clip makes, relative to its section: notes in time order and curves; and what it keeps but does not play,
    by its place in the clip, with the error a write of it gives."""

    notes: tuple[Note, ...]
    curves: tuple[Curve, ...]
    compiler: str
    not_played: tuple[tuple[Place, NotPlayedError], ...] = ()

    @property
    def hash(self) -> str:
        """What the notes sound like, by the compiler that made them: a change shows a clip that no longer compiles as written."""
        return sha256_hex({"compiler": self.compiler, "notes": [list(note[:4]) for note in self.notes]})


def compile_clip(clip: dict[str, Any], grid: Grid, section_ticks: int, *, where: str) -> Compiled:
    """Compile one clip on its section's bars.

    Notes and curve points start inside the section (``section_ticks``); those
    whose place the section does not have are kept (``Compiled.not_played``).
    ``where`` names the clip in an error.
    """
    kind = clip.get("kind")
    if kind == "notes":
        notes, kept_notes = compile_notes(clip, grid, section_ticks, where=where)
        curves, kept_points = parse_curves(clip, grid, section_ticks, where=where)
        return Compiled(tuple(notes), tuple(curves), NOTES_COMPILER, (*kept_notes, *kept_points))
    if kind in CLIP_KINDS:
        raise BandroomError(
            "UNSUPPORTED_CLIP_KIND",
            f"Clip kind {kind!r} cannot be written",
            where=f"{where}.kind",
            hint="Write a 'notes' clip.",
        )
    raise BandroomError(
        "COMPILE_ERROR",
        f"Unknown clip kind {kind!r}",
        where=f"{where}.kind",
        hint="Use \"kind\": \"notes\".",
    )


def rewrite_clip(clip: dict[str, Any], transform: Callable[[Place, str], str | None]) -> dict[str, Any]:
    """The clip with the position of each note and curve point, in clip order, as ``transform(place, position)`` gives
    it: None drops it, and a curve left with no points is dropped (an empty list of curves stays)."""
    def notes():
        for i, note in enumerate(clip.get("notes", [])):
            position = transform(Place("notes", i), note["position"])
            if position is not None:
                yield note if position == note["position"] else {**note, "position": position}

    def curve(field, index, source):
        points = []
        for i, point in enumerate(source["points"]):
            at = transform(Place(field, index, i), point_position(point))
            if at is not None:
                points.append(point_at(point, at))
        return {**source, "points": points} if points else None

    out = {**clip, "notes": list(notes())}
    for field in CURVES:
        if clip.get(field) is None:
            continue
        curves = [changed for i, source in clip_curves(clip, field) if (changed := curve(field, i, source))]
        if curves or not clip[field]:
            out[field] = curves
        else:
            out.pop(field)
    return out


def clip_positions(clip: dict[str, Any]) -> list[tuple[Place, str]]:
    """Each written address, with the path to its note or curve point, in clip order (``rewrite_clip``)."""
    found: list[tuple[Place, str]] = []
    rewrite_clip(clip, lambda place, position: found.append((place, position)) or position)
    return found


def part_at(clip: dict[str, Any], place: Place) -> Any:
    """The note or point at ``place`` in a clip."""
    if place.field == "notes":
        return clip["notes"][place.index]
    return curve_at(clip, place)["points"][place.point]


def curve_at(clip: dict[str, Any], place: Place) -> dict[str, Any]:
    """The curve a point at ``place`` is on."""
    return clip[place.field][place.index]


def shaped(point: Any, shape: Any) -> Any:
    """A curve's point, saying its shape itself where it left that to its curve (``shape``)."""
    if isinstance(point, dict):
        return point if point.get("shape") is not None else {**point, "shape": shape}
    position, value, own, *order = [*point, None][: max(3, len(point))]
    return [position, value, shape if own is None else own, *order]


def join_points(clip: dict[str, Any], field: str, source: dict[str, Any], points: list[Any], *, where: str) -> int:
    """Put ``points``, each written as the curve ``source`` holds it, after the points of the clip's curve of the same
    thing on the same port and channel (``curve_identity``), each moving on by the shape it had; or into a curve of its
    own after the others, like ``source``. The clip gets new lists; the ones it had stay as they are. Gives the curve's
    index in the field."""
    identity = curve_identity(field, source, where=where)
    curves = list(clip.get(field) or [])
    at = next((i for i, curve in enumerate(curves) if curve_identity(field, curve, where=where) == identity), None)
    clip[field] = curves
    if at is None:
        curves.append({**source, "points": list(points)})
        return len(curves) - 1
    shape = curve_shape(source)
    same = shape == curve_shape(curves[at])
    curves[at] = {**curves[at], "points": [*curves[at]["points"], *(point if same else shaped(point, shape) for point in points)]}
    return at


def part_of(clip: dict[str, Any], place: Place) -> tuple[Any, ...]:
    """The note or point at ``place`` as itself, whatever its place: a note, or a point with what its curve moves
    (``curve_identity``). A write takes back a kept part sent as read by it, and a part that plays again after a change is
    found by it."""
    if place.field == "notes":
        return ("notes", same_value(part_at(clip, place)))
    return (*curve_identity(place.field, curve_at(clip, place), where=place.path), same_value(part_at(clip, place)))
