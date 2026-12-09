"""Checks that rules, views, tags and the selection share, so each kind of mistake is told one way."""

from __future__ import annotations

from typing import Any

from bandroom.core.state import ordered_tracks
from bandroom.errors import BandroomError, require
from bandroom.jsonutil import is_whole


def _tracks_hint(state: dict[str, Any]) -> str:
    return f"Tracks: {', '.join(name for name, _ in ordered_tracks(state)) or 'none'}."


def track_of(state: dict[str, Any], name: Any, *, where: str = "track") -> dict[str, Any]:
    """The track of that name (TRACK_MISSING when the song has none)."""
    track = state["tracks"].get(name) if isinstance(name, str) else None
    require(track is not None, "TRACK_MISSING", f"Track {name!r} does not exist", where=where, hint=_tracks_hint(state))
    return track


def require_owner(author: str, track_name: str, track: dict[str, Any], *, person_may: bool) -> None:
    """Only the track's owner may do this; with ``person_may``, the person too (NOT_OWNER)."""
    if track["owner"] == author or person_may and author == "human":
        return
    owner = track["owner"]
    raise BandroomError(
        "NOT_OWNER",
        f"{track_name} belongs to {owner}",
        where="track",
        hint=(
            f"The person locked {track_name}. Tell them what you would change, or ask them to unlock it in the studio."
            if owner == "human"
            else f"{track_name} belongs to {owner}. Tell the person what you would change."
        ),
    )


def track_names(state: dict[str, Any], tracks: Any, *, code: str, where: str = "tracks") -> list[str]:
    """Names of tracks in the song, given as a list, in the song's track order."""
    require(isinstance(tracks, list) and all(isinstance(t, str) for t in tracks), code, f"'{where}' must be a list of track names", where=where)
    known = [name for name, _ in ordered_tracks(state)]
    missing = [t for t in tracks if t not in known]
    require(not missing, "TRACK_MISSING", f"Unknown tracks {missing}", where=where, hint=_tracks_hint(state))
    return [name for name in known if name in tracks]


def song_bars(total_bars: int, from_bar: Any, to_bar: Any, *, code: str) -> None:
    """A stretch of bars counted over the whole song: 1 <= from_bar <= to_bar <= the song's last bar."""
    require(
        is_whole(from_bar, 1) and is_whole(to_bar, 1, total_bars) and from_bar <= to_bar,
        code,
        f"Bars must satisfy 1 <= from_bar <= to_bar <= {total_bars}",
        where="from_bar",
        hint="Bars count over the whole song, from 1; get_state shows where each section starts.",
    )
