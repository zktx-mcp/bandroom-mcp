"""Compiling a clip: one pass gives everything the clip makes, its notes (with their releases and lyrics) and its curves."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bandroom.dsl.automation import Curve, parse_curves
from bandroom.dsl.compile_notes import COMPILER as NOTES_COMPILER
from bandroom.dsl.compile_notes import Note, compile_notes
from bandroom.dsl.parse import Grid, TimeSig
from bandroom.errors import BandroomError
from bandroom.jsonutil import sha256_hex

CLIP_KINDS = ("drums", "comp", "bass", "arp", "melody", "notes")
SUPPORTED_KINDS = ("notes",)


@dataclass(frozen=True)
class Compiled:
    """What a clip makes, relative to its section: notes in time order and curves."""

    notes: tuple[Note, ...]
    curves: tuple[Curve, ...]
    compiler: str

    @property
    def hash(self) -> str:
        """What the notes sound like, by the compiler that made them: a change shows a clip that no longer compiles as written."""
        return sha256_hex({"compiler": self.compiler, "notes": [list(note[:4]) for note in self.notes]})


def compile_clip(clip: dict[str, Any], grid: TimeSig | Grid, section_ticks: int, *, room: int, where: str) -> Compiled:
    """Compile one clip on its section's bars.

    Notes and curve points start inside the section (``section_ticks``); notes
    end within ``room`` ticks of its start (see ``Layout.rooms``).
    """
    kind = clip.get("kind")
    if kind == "notes":
        notes = compile_notes(clip, grid, section_ticks, room=room, where=where)
        return Compiled(tuple(notes), tuple(parse_curves(clip, grid, section_ticks, where=where)), NOTES_COMPILER)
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
