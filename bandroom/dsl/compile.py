"""Compiling a clip: one pass gives everything the clip makes, its notes (with their releases and lyrics) and its curves."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bandroom.dsl.automation import CURVE_KEYS, Curve, curve_number, parse_curves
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


def clip_positions(clip: dict[str, Any]):
    """Each written address, with the path to its note or curve point."""
    for i, note in enumerate(clip.get("notes", [])):
        yield Place("notes", i), note["position"]
    for field in (*CURVE_KEYS, "bend", "pressure"):
        if field not in clip:
            continue
        curves = enumerate(clip[field]) if field in CURVE_KEYS else [(None, clip[field])]
        for i, curve in curves:
            if curve is not None:
                for point, value in enumerate(curve["points"]):
                    yield Place(field, i, point), value[0]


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
