"""Compiling a clip: one pass gives everything the clip makes, its notes (with their releases and lyrics) and its curves."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from bandroom.dsl.automation import Curve, curve_number, parse_curves
from bandroom.dsl.clip_fields import CURVE_KEYS, SINGLE_CURVES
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
        for i, (position, *value) in enumerate(source["points"]):
            at = transform(Place(field, index, i), position)
            if at is not None:
                points.append([at, *value])
        return {**source, "points": points} if points else None

    out = {**clip, "notes": list(notes())}
    for field in CURVE_KEYS:
        if field in clip:
            curves = [changed for i, source in enumerate(clip[field]) if (changed := curve(field, i, source))]
            if curves or not clip[field]:
                out[field] = curves
            else:
                out.pop(field)
    for field in SINGLE_CURVES:
        if clip.get(field) is not None:
            changed = curve(field, None, clip[field])
            if changed:
                out[field] = changed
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
    return clip[place.field] if place.index is None else clip[place.field][place.index]


def part_of(clip: dict[str, Any], place: Place) -> tuple[Any, ...]:
    """The note or point at ``place`` as itself, whatever its place: a note, or a point with what its curve moves. A
    write takes back a kept part sent as read by it, and a part that plays again after a change is found by it."""
    if place.field == "notes":
        return ("notes", same_value(part_at(clip, place)))
    curve = curve_at(clip, place)
    return (place.field, curve_number(place.field, curve, where=place.path), same_value(part_at(clip, place)))
