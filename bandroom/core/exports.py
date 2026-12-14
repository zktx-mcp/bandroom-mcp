"""Writing MIDI files for a project: the latest state or any past event."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.held import BANK_FIELDS
from bandroom.core.state import ANNOTATION_EVENTS
from bandroom.core.views import held_series
from bandroom.errors import BandroomError, require_whole
from bandroom.jsonutil import base64_text
from bandroom.engine import held
from bandroom.spans import value_at
from bandroom.export.smf import ExportResult, export_bytes
from bandroom.workspace import Workspace, atomic_write_bytes


def write_midi(state: dict[str, Any], path: Path) -> ExportResult:
    """Export a state and write it to a file (atomically). EXPORT_FAILED when the file cannot be written."""
    result = export_bytes(state)
    try:
        atomic_write_bytes(path, result.data)
    except OSError as exc:
        raise BandroomError(
            "EXPORT_FAILED",
            f"{path} could not be written: {exc.strerror or exc}",
            where=str(path),
            hint="Check that the path is a file name in a folder that can be written to and has free space.",
        ) from exc
    return result


def with_common_mid(store: EventStore, ws: Workspace, act: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Do what a tool or the studio was asked, then rewrite common.mid if the song changed meanwhile (tags and memos are
    not in it). The change is already recorded, so a file that cannot be written is told as ``export_warning``
    alongside the answer, not instead of it."""
    since = store.latest_revision()
    result = act()
    if all(event.type in ANNOTATION_EVENTS for event in store.events(after=since)):
        return result
    try:
        export_project(store, ws)
    except BandroomError as exc:
        return {**result, "export_warning": exc.to_dict()}
    return result


def export_project(store: EventStore, ws: Workspace, *, at_revision: int | None = None, out: Path | None = None) -> dict[str, Any]:
    latest = store.latest_revision()
    if at_revision is not None:
        require_whole(
            at_revision, 1, latest, "BAD_REVISION", "at_revision",
            where="at_revision",
            hint="Leave it out to export the latest state.",
        )
    revision = latest if at_revision is None else at_revision
    if out is not None and ws.root.resolve() not in Path(out).resolve().parents:
        raise BandroomError(
            "OUTSIDE_PROJECT",
            f"{out} is outside the project folder {ws.root}",
            where="output",
            hint=f"Write it inside the project folder, for example {ws.exports_dir / 'song.mid'}; copy it elsewhere from there.",
        )
    if out is None:
        out = ws.common_mid if at_revision is None else ws.exports_dir / f"at-{revision:06d}.mid"
    result = write_midi(store.state_at(at_revision), out)
    return {"path": str(out), "revision": revision, "tracks": result.tracks, "notes": result.notes, "warnings": result.warnings}


def rmidi_plan(ws: Workspace, state: dict[str, Any]) -> dict[str, Any]:
    """What the studio needs to build the RMIDI download, from one read of the song: the MIDI inside it (the RMIDI
    route's bytes), and for each sound it selects, the preset to copy and the numbers its copy takes there. The preset
    is the one the engine assigned where the song first selects that sound in the studio's performance, with the bank
    it came from (its soundfont, content and bank LSB as the engine held it): the page copies that preset and resolves
    none. Refused without held state, which is what says which preset plays."""
    built = export_bytes(state, route="rmidi")
    engine = held(ws, state)
    played = held_series(state, engine)
    if played is None:
        why = engine.unavailable or {}
        raise BandroomError(why.get("code", "NO_ENGINE"), why.get("message", "The synthesizer's sounds cannot be read"), where=why.get("where"), hint=why.get("hint"))
    sounds = []
    for copy in built.copies or []:
        channel, tick = copy["first_use"]  # where the song first selects the sound, as the build recorded it
        preset = value_at(played.presets[channel], tick)
        bank = played.bank(preset)
        sounds.append({
            "name": preset["name"],
            "bank": bank.describe(tuple(name for name in BANK_FIELDS if name != "name")),
            # the preset as the engine captured it (``engine/held.mjs``), but for its bank's id: the bank is given above
            "preset": {key: value for key, value in preset.items() if key != "bank"},
            "drums": copy["drums"], **{key: copy[key] for key in ("to_program", "to_bank", "to_bank_lsb")},
        })
    title = (state.get("song") or {}).get("title") or ws.root.name
    return {"revision": built.revision, "performance": engine.performance, "sounds": sounds, "title": title,
            "midi": base64_text(built.data)}
