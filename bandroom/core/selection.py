"""The part of the song the person has selected in the studio.

The person drags over tracks and bars in the studio, then talks to the AI about
"this part". The studio saves the selection here; the AI reads it with the
`get_selection` tool. It is a pointer for the conversation, not a change to the
song, so it lives in the project's cache folder and is never an event.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bandroom.core.placed import placed_notes
from bandroom.core.state import bar_table, ordered_tracks, section_layout, tick_at
from bandroom.core.tool_input import check_argument_names
from bandroom.errors import BandroomError
from bandroom.workspace import Workspace, read_json, write_json

FILE = "selection.json"


def selection_path(ws: Workspace) -> Path:
    return ws.cache_dir / FILE


def save_selection(ws: Workspace, state: dict[str, Any], payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate and store a selection, or clear it when ``payload`` is empty. Returns what ``load_selection`` returns."""
    if not payload:
        selection_path(ws).unlink(missing_ok=True)
        return None
    check_argument_names("selection", payload, ("tracks", "from_bar", "to_bar"))
    total = sum(occurrence.bars for occurrence in section_layout(state))
    tracks = payload.get("tracks")
    known = [track_name for track_name, _ in ordered_tracks(state)]
    if not isinstance(tracks, list) or not tracks or not all(isinstance(t, str) for t in tracks):
        raise BandroomError("BAD_SELECTION", "'tracks' must be a non-empty list of track names", where="tracks")
    missing = [t for t in tracks if t not in known]
    if missing:
        raise BandroomError("TRACK_MISSING", f"Unknown tracks {missing}", where="tracks", hint=f"Tracks: {', '.join(known) or 'none'}.")
    first, last = payload.get("from_bar"), payload.get("to_bar")
    if not all(isinstance(b, int) and not isinstance(b, bool) for b in (first, last)) or not 1 <= first <= last <= total:
        raise BandroomError("BAD_SELECTION", f"Bars must satisfy 1 <= from_bar <= to_bar <= {total}", where="from_bar")
    record = {
        "tracks": [t for t in known if t in tracks],  # song order
        "from_bar": first,
        "to_bar": last,
        "revision": state["revision"],
        "time": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
    }
    write_json(selection_path(ws), record)
    return describe(record, state)


def load_selection(ws: Workspace, state: dict[str, Any]) -> dict[str, Any] | None:
    path = selection_path(ws)
    if not path.exists():
        return None
    try:
        record = read_json(path)
    except (OSError, ValueError):
        return None
    return describe(record, state)


def describe(record: dict[str, Any], state: dict[str, Any]) -> dict[str, Any] | None:
    """The stored selection, checked against the song as it is now and said in every useful way."""
    layout = section_layout(state)
    total = sum(occurrence.bars for occurrence in layout)
    known = [track_name for track_name, _ in ordered_tracks(state)]
    tracks = [t for t in record.get("tracks", []) if t in known]
    first, last = record.get("from_bar"), record.get("to_bar")
    if not tracks or not isinstance(first, int) or not isinstance(last, int) or first > total:
        return None
    last = min(last, total)
    bars = f"{first}-{last}" if last > first else str(first)
    sections = []
    for occurrence in layout:
        lo, hi = max(first, occurrence.start_bar), min(last, occurrence.start_bar + occurrence.bars - 1)
        if lo <= hi:
            local = (lo - occurrence.start_bar + 1, hi - occurrence.start_bar + 1)
            sections.append(
                {
                    "section": occurrence.name,
                    "occurrence": sum(1 for other in layout[: occurrence.index] if other.name == occurrence.name) + 1,
                    "bars_in_section": f"{local[0]}-{local[1]}" if local[1] > local[0] else str(local[0]),
                    "whole_section": local == (1, occurrence.bars),
                }
            )
    shared = sorted({s["section"] for s in sections if sum(1 for i in layout if i.name == s["section"]) > 1})
    out: dict[str, Any] = {
        "tracks": tracks,
        "bars": bars,
        "labels": [f"{t}@{bars}" for t in tracks],
        "sections": sections,
        "selected_at_revision": record.get("revision"),
        "song_changed_since": record.get("revision") != state["revision"],
    }
    ringing = _ringing_in(state, tracks, tick_at(bar_table(state), first), layout)
    if ringing:
        out["ringing_in"] = ringing
    if shared:
        out["warning"] = (
            f"Section {', '.join(shared)} repeats elsewhere in the song and its clips are shared, "
            "so changing it changes every repeat. Ask whether the person means every repeat or only this one."
        )
    return out


def _ringing_in(state: dict[str, Any], tracks: list[str], start: int, layout: list[Any]) -> list[dict[str, Any]]:
    """Notes that start before the selection and still sound in it: they belong to an earlier section's clip."""
    out: list[dict[str, Any]] = []
    for track_name in tracks:
        counts: dict[int, int] = {}
        for note in placed_notes(state, track_name):
            if note.start < start < note.end:
                counts[note.index] = counts.get(note.index, 0) + 1
        for index, count in sorted(counts.items()):
            occurrence = layout[index]
            out.append(
                {
                    "track": track_name,
                    "section": occurrence.name,
                    "occurrence": sum(1 for other in layout[:index] if other.name == occurrence.name) + 1,
                    "notes": count,
                }
            )
    return out
