"""The part of the song the person has selected in the studio.

The person selects tracks and bars in the studio (Shift+drag, or Shift+click for one bar), then talks to the AI about
"this part". The studio saves the selection here; the AI reads it with the
`get_selection` tool. It is a pointer for the conversation, not a change to the
song, so it lives in the project's cache folder and is never an event. It is of the work it was made in (its id,
``bandroom.works``): track ids are a work's own, so a selection made in another work is none of this one.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from bandroom.core.layout import Layout, Span, among, bar_labels, bars_text, song_layout
from bandroom.core.state import is_vocal, ordered_tracks
from bandroom.core.tool_input import check_argument_names
from bandroom.core.inputs import song_bars, track_named
from bandroom.core.events import utc_now
from bandroom.errors import BandroomError, require
from bandroom.export.smf import Sending, sending
from bandroom.jsonutil import is_whole
from bandroom.workspace import Workspace, discard, own_cache, read_json, write_json

FILE = "selection.json"


def selection_path(ws: Workspace) -> PurePosixPath:
    """Where the selection is kept: in the project's own cache folder (``own_cache``: an OSError when that is a link or
    anything but a folder)."""
    return own_cache(ws) / FILE


def save_selection(ws: Workspace, state: dict[str, Any], payload: dict[str, Any] | None, work: str) -> dict[str, Any] | None:
    """Validate and store a selection made in the work ``work`` (its id; ``state`` is of it), or clear it when
    ``payload`` is empty. Returns what ``load_selection`` returns."""
    if not payload:
        try:
            discard(selection_path(ws))
        except OSError as exc:
            raise _not_kept(exc) from exc
        return None
    check_argument_names("selection", payload, ("tracks", "from_bar", "to_bar"))
    given = payload.get("tracks")
    require(isinstance(given, list) and bool(given), "BAD_SELECTION", "A selection takes a list of at least one track, by its id", where="tracks")
    for track in given:
        track_named(state, track, where="tracks")  # a track deleted meanwhile is gone
    first, last = payload.get("from_bar"), payload.get("to_bar")
    song_bars(song_layout(state).total_bars, first, last, code="BAD_SELECTION")
    selection = {
        "tracks": list(dict.fromkeys(given)),  # by id: the tracks the person saw, whatever they are called later
        "from_bar": first,
        "to_bar": last,
        "revision": state["revision"],
        "work": work,
        "time": utc_now(),
    }
    try:
        write_json(selection_path(ws), selection)  # whole or not at all: a failed save leaves the one before
    except OSError as exc:
        raise _not_kept(exc) from exc
    return describe(selection, state)


def load_selection(ws: Workspace, state: dict[str, Any], work: str) -> dict[str, Any] | None:
    """The selection saved in the work ``work`` (its id; ``state`` is of it), as ``describe`` says it: None when none
    is saved, or the one saved was made in another work. One saved that cannot be read, or is not what
    ``save_selection`` writes (damaged outside Bandroom), is refused (BAD_SELECTION), not taken for none: the person
    selected something, and what it was is not known. The file is left as it is."""
    try:
        selection = read_json(selection_path(ws))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise _unreadable() from exc
    if not _as_saved(selection):
        raise _unreadable()
    if selection["work"] != work:
        return None
    return describe(selection, state)


def _as_saved(selection: Any) -> bool:
    """Whether a selection read back has the shape ``save_selection`` writes: track ids (at least one), bars from 1
    with the first not after the last, and the revision, all whole numbers (``is_whole``), and the work it was made in.
    The song's last bar does not bound it: a song shortened since is ``describe``'s to reconcile."""
    if not isinstance(selection, dict):
        return False
    tracks, first, last = selection.get("tracks"), selection.get("from_bar"), selection.get("to_bar")
    return (isinstance(tracks, list) and bool(tracks) and all(is_whole(track) for track in tracks)
            and is_whole(first, 1) and is_whole(last, first) and is_whole(selection.get("revision"))
            and isinstance(selection.get("work"), str))


def _unreadable() -> BandroomError:
    return BandroomError(
        "BAD_SELECTION", "The selection saved in the studio cannot be read", where="selection",
        hint="Nothing was changed. Ask the person to select the bars again in the studio (Shift+click or Shift+drag).",
    )


def _not_kept(exc: OSError) -> BandroomError:
    return BandroomError(
        "BAD_SELECTION", "The selection could not be saved or cleared on this computer", where="selection",
        hint=f"The selection saved before is as it was ({exc.strerror or type(exc).__name__}). Check the project's cache folder (its permissions, its disk), then select again.",
    )


def describe(selection: dict[str, Any], state: dict[str, Any]) -> dict[str, Any] | None:
    """The stored selection, checked against the song as it is now and said in every useful way."""
    decided = sending(state)  # where the notes are placed, as the build places them
    layout = decided.layout
    chosen = set(selection.get("tracks", []))
    # in song order (the order the tracks were created); a track deleted since is gone from it
    picked = [(name, track) for name, track in ordered_tracks(state) if track["id"] in chosen]
    ids, tracks = [track["id"] for _, track in picked], [name for name, _ in picked]
    clipped = [name for name, track in picked if not is_vocal(track)]  # a vocal track has no clips to share
    first, last = selection.get("from_bar"), selection.get("to_bar")
    if not tracks or not isinstance(first, int) or not isinstance(last, int) or not among(layout.total_bars, first):
        return None
    last = min(last, layout.total_bars)
    bars = bars_text(first, last)
    spans = layout.split(first, last)
    sections = [
        {
            "section": span.occurrence.section,
            "occurrence": span.occurrence.number,
            "occurrence_id": span.occurrence.id,
            **({"bars_in_section": bars_text(span.from_bar, span.to_bar), "pass": span.pass_} if span.pass_ is not None else {}),
            "whole_section": span.pass_ is not None and (span.from_bar, span.to_bar) == (1, layout.section_lengths[span.occurrence.section]),
        }
        for span in spans
    ]
    shared = sorted({span.occurrence.section for span in spans if _played_again(layout, span)}) if clipped else []
    out: dict[str, Any] = {
        "tracks": tracks,
        "track_ids": ids,  # what the studio holds them by
        "bars": bars,
        "from_bar": first,
        "to_bar": last,
        "labels": bar_labels(tracks, [bars]),
        "sections": sections,
        "selected_at_revision": selection.get("revision"),
        "song_changed_since": selection.get("revision") != state["revision"],
    }
    crossing = _written_into(decided, clipped, layout.tick(first))
    if crossing:
        out["written_into"] = crossing
    if shared:
        out["warning"] = (
            f"Section {', '.join(shared)} plays the selected bars more than once (another occurrence or another pass of a repeat), and the clips of {', '.join(clipped)} there are shared. "
            "Ask whether the person wants to change every one or only the selected one."
        )
    return out


def _played_again(layout: Layout, span: Span) -> bool:
    """Whether the section bars a span covers are played more than once in the song: in another occurrence or in
    another pass of a repeat. Their clip is shared then, and a change to it changes every one."""
    bars = {row.source_bar for row in span.rows if row.pass_ is not None}
    plays = {(occurrence.index, row.pass_) for occurrence in layout.of(span.occurrence.section) for row in occurrence.rows
             if row.pass_ is not None and row.source_bar in bars}
    return len(plays) > 1


def _written_into(decided: Sending, tracks: list[str], start: int) -> list[dict[str, Any]]:
    """Notes written to start before the selection and last into it, as the build places them: where they are
    written, an earlier section's clip. A fact of placement only: whether one still sounds there (a mode message may
    cut it, a pedal hold it) is not known from it."""
    layout = decided.layout
    out: list[dict[str, Any]] = []
    for track_name in tracks:  # instrument tracks: a vocal track places no notes
        counts: dict[int, int] = {}
        for note in decided.tracks[track_name].placed:
            if note.start < start < note.end:
                counts[note.occurrence.index] = counts.get(note.occurrence.index, 0) + 1
        for index, count in sorted(counts.items()):
            occurrence = layout.occurrences[index]
            out.append({"track": track_name, "section": occurrence.section, "occurrence": occurrence.number, "occurrence_id": occurrence.id, "notes": count})
    return out
