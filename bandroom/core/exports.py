"""Writing MIDI files for a project: the latest state or any past event."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bandroom.core.events import EventStore
from bandroom.errors import BandroomError
from bandroom.export.smf import ExportResult, export_bytes
from bandroom.workspace import Workspace, atomic_write_bytes


def write_midi(state: dict[str, Any], path: Path) -> ExportResult:
    """Export a state and write it to a file (atomically)."""
    result = export_bytes(state)
    atomic_write_bytes(path, result.data)
    return result


def refresh_common_mid(store: EventStore, ws: Workspace) -> dict[str, Any]:
    """Rewrite common.mid after a change. The change is already recorded, so a failure here is reported, not raised."""
    try:
        export_project(store, ws)
    except BandroomError as exc:
        return {"export_warning": exc.to_dict()}
    except OSError as exc:
        error = BandroomError(
            "EXPORT_FAILED",
            f"The change was recorded, but {ws.common_mid.name} could not be written: {exc.strerror or exc}",
            where=str(ws.common_mid),
            hint="Check that the project folder can be written to and has free space; the next change writes the file again.",
        )
        return {"export_warning": error.to_dict()}
    return {}


def export_project(store: EventStore, ws: Workspace, *, at_revision: int | None = None, out: Path | None = None) -> dict[str, Any]:
    latest = store.latest_revision()
    if at_revision is not None and not 1 <= at_revision <= latest:
        raise BandroomError(
            "BAD_REVISION",
            f"at_revision must be between 1 and {latest}, got {at_revision}",
            where="at_revision",
            hint="Leave it out to export the latest state.",
        )
    revision = latest if at_revision is None else at_revision
    if out is not None and ws.root.resolve() not in Path(out).resolve().parents:
        raise BandroomError(
            "OUTSIDE_PROJECT",
            f"{out} is outside the project folder {ws.root}",
            where="output",
            hint="Write it inside the project folder, for example exports/song.mid; copy it elsewhere from there.",
        )
    if out is None:
        out = ws.common_mid if at_revision is None else ws.exports_dir / f"at-{revision:06d}.mid"
    result = write_midi(store.state_at(at_revision), out)
    return {"path": str(out), "revision": revision, "tracks": result.tracks, "notes": result.notes, "warnings": result.warnings}
