"""Clip compilation entry point: dispatches on clip kind."""

from __future__ import annotations

from typing import Any

from bandroom.dsl.compile_notes import COMPILER as NOTES_COMPILER
from bandroom.dsl.compile_notes import Lyric, Note, compile_notes, notes_lyrics, notes_releases
from bandroom.dsl.curves import Curve, parse_curves
from bandroom.dsl.parse import Grid, TimeSig
from bandroom.errors import BandroomError
from bandroom.jsonutil import sha256_hex

CLIP_KINDS = ("drums", "comp", "bass", "arp", "melody", "notes")
SUPPORTED_KINDS = ("notes",)


def compile_clip(clip: dict[str, Any], time_sig: TimeSig | Grid, section_ticks: int, *, room: int, where: str) -> tuple[list[Note], str]:
    """Compile one clip to notes relative to its section. Returns (notes, compiler id).

    Notes start inside the section (``section_ticks``) and end within ``room``
    ticks of its start (see ``state.section_rooms``).
    """
    kind = clip.get("kind")
    if kind == "notes":
        return compile_notes(clip, time_sig, section_ticks, room=room, where=where), NOTES_COMPILER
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


def clip_lyrics(clip: dict[str, Any], time_sig: TimeSig | Grid, *, where: str) -> list[Lyric]:
    """Sung syllables of a clip, relative to its section. Only notes clips carry lyrics."""
    if clip.get("kind") == "notes":
        return notes_lyrics(clip, time_sig, where=where)
    return []


def clip_curves(clip: dict[str, Any], time_sig: TimeSig | Grid, section_ticks: int, *, where: str) -> list[Curve]:
    """Controller, bend and pressure curves of a clip. Only notes clips carry curves."""
    if clip.get("kind") == "notes":
        return parse_curves(clip, time_sig, section_ticks, where=where)
    return []


def clip_releases(clip: dict[str, Any], time_sig: TimeSig | Grid, *, where: str) -> dict[Note, list[int]]:
    """Release velocities of a clip's notes, by the compiled note (see ``notes_releases``)."""
    if clip.get("kind") == "notes":
        return notes_releases(clip, time_sig, where=where)
    return {}


def notes_hash(notes: list[Note], compiler: str) -> str:
    return sha256_hex({"compiler": compiler, "notes": [list(n) for n in notes]})
