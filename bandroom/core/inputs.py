"""Checks that rules, views, tags and the selection share, so each kind of mistake is told one way."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from typing import Any

from bandroom.core.state import is_vocal, ordered_tracks, track_names_by_id
from bandroom.errors import BandroomError, require
from bandroom.jsonutil import is_whole


# The characters of the Unicode White_Space property (PropList.txt). Python's str.strip() also takes U+001C-U+001F,
# which are not white space in Unicode.
WHITE_SPACE = "\t\n\x0b\x0c\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"


def name_key(name: str) -> str:
    """What a track, section or tag name is matched by: its text in Unicode Normalization Form C (UAX #15), without white
    space (the Unicode White_Space property) at either end. Names are kept as given (another program wrote them so);
    only finding one compares them this way, so a name typed with a stray space, or with its letters composed another
    way (syllable blocks may come decomposed), finds the same one. Two names with the same key cannot both be in
    a song: a call could not tell them apart."""
    return unicodedata.normalize("NFC", name).strip(WHITE_SPACE)


def find_name(names: Iterable[str], given: Any) -> str | None:
    """The name among ``names`` that ``given`` calls (matched by ``name_key``), as the song keeps it; None if none."""
    if not isinstance(given, str):
        return None
    key = name_key(given)
    return next((name for name in names if name_key(name) == key), None)


def _tracks_hint(state: dict[str, Any]) -> str:
    return f"Tracks: {', '.join(name for name, _ in ordered_tracks(state)) or 'none'}."


def track_of(state: dict[str, Any], given: Any, *, where: str = "track") -> tuple[str, dict[str, Any]]:
    """The track a call names, with its name as the song keeps it (TRACK_MISSING when the song has none)."""
    name = find_name(state["tracks"], given)
    if name is None:
        raise BandroomError("TRACK_MISSING", f"Track {given!r} does not exist", where=where, hint=_tracks_hint(state))
    return name, state["tracks"][name]


def require_kind(track_name: str, track: dict[str, Any], *, vocal: bool, doing: str, where: str = "track") -> None:
    """What only one kind of track has or does (``doing``): a vocal track's words, voice and render (``vocal``), or an
    instrument track's instrument, settings, clips and melody. NOT_VOCAL or NOT_INSTRUMENT for the other kind."""
    if is_vocal(track) == vocal:
        return
    if vocal:
        raise BandroomError("NOT_VOCAL", f"{track_name} is an instrument track: only a vocal track {doing}", where=where,
                            hint="create_track(track, kind='vocal') makes a vocal track; a vocal track names the instrument it follows in its fit.")
    raise BandroomError("NOT_INSTRUMENT", f"{track_name} is a vocal track: only an instrument track {doing}", where=where,
                        hint="A vocal track sings its own words (write_lyrics) with its voice (set_track); its melody comes from the instrument track its fit names.")


def track_named(state: dict[str, Any], track_id: Any, *, where: str = "track") -> str:
    """The name, now, of the track with this id (what the studio holds a track by); TRACK_MISSING when no track has
    it: that track is gone."""
    name = track_names_by_id(state).get(track_id)
    if name is None:
        raise BandroomError("TRACK_MISSING", f"The track (id {track_id!r}) is gone", where=where, hint="It was deleted; read the song again.")
    return name


def require_new_name(names: Iterable[str], given: str, *, code: str, what: str, where: str, hint: str, keep: str | None = None) -> None:
    """A name for something new or renamed (``keep``, the one being renamed, may keep its own): nothing else among
    ``names`` may be called by it (``code``). ``hint`` says what to do; when the name is taken in another spelling,
    the answer first says so."""
    taken = find_name([name for name in names if name != keep], given)
    require(
        taken is None,
        code,
        f"{what} {taken!r} already exists",
        where=where,
        hint=hint
        if taken == given
        else f"To the tools {given!r} is the name {taken!r}: white space at either end and how its letters are composed do not count. {hint}",
    )


def require_new_track_name(state: dict[str, Any], given: str, *, where: str, keep: str | None = None) -> None:
    require_new_name(
        state["tracks"], given, code="TRACK_EXISTS", what="Track", where=where, keep=keep,
        hint="Pick another name (for example Piano2 for a second track of the same instrument).",
    )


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


def checked_track_ids(state: dict[str, Any], tracks: Any, *, every: bool) -> list[int]:
    """The rows a Studio gesture saw. An all-track action must still cover exactly the current roster."""
    require(isinstance(tracks, list) and tracks, "BAD_ARGUMENT", "Name the tracks by their IDs", where="tracks")
    ids = track_names_by_id(state)
    for track in tracks:
        require(is_whole(track, 1, None) and track in ids, "TRACK_MISSING", f"The song has no track {track!r}",
                where="tracks", hint="Nothing changed. Read the song again.")
    require(not every or set(tracks) == ids.keys(), "SONG_PARTS_CHANGED", "The song has other tracks now than the ones named",
            where="tracks", hint="Nothing changed. Check the tracks and try again.")
    return list(dict.fromkeys(tracks))


def track_names(state: dict[str, Any], tracks: Any, *, code: str, where: str = "tracks") -> list[str]:
    """Names of tracks in the song, given as a list, in the song's track order."""
    require(isinstance(tracks, list) and all(isinstance(t, str) for t in tracks), code, f"'{where}' must be a list of track names", where=where)
    known = [name for name, _ in ordered_tracks(state)]
    found = {t: find_name(known, t) for t in tracks}
    missing = [t for t, name in found.items() if name is None]
    require(not missing, "TRACK_MISSING", f"Unknown tracks {missing}", where=where, hint=_tracks_hint(state))
    return [name for name in known if name in found.values()]


def in_song(total_bars: int, from_bar: Any, to_bar: Any) -> bool:
    """Whether a stretch of bars counted over the whole song is in it: 1 <= from_bar <= to_bar <= the song's last bar."""
    return is_whole(from_bar, 1) and is_whole(to_bar, from_bar, total_bars)


def bar_range(bars: Any, total: int, *, where: str = "bars") -> tuple[int, int]:
    """Song bars given as "9" or "9-12": the first and last, within the song."""
    first, _, last = str(bars).partition("-")
    try:
        first_bar, last_bar = int(first), int(last or first)
    except ValueError:
        first_bar = last_bar = 0
    if not (isinstance(bars, (str, int)) and in_song(total, first_bar, last_bar)):
        raise BandroomError("BAD_ARGUMENT", f"bars must be a song bar or two joined by '-', from 1 to {total}", where=where,
                            hint=f"For example bars='1' or bars='1-{min(total, 4)}'." if total else "The song has no bars yet.")
    return first_bar, last_bar


def song_bars(total_bars: int, from_bar: Any, to_bar: Any, *, code: str) -> None:
    """A stretch of bars counted over the whole song (``in_song``), or ``code``."""
    require(
        in_song(total_bars, from_bar, to_bar),
        code,
        f"Bars must satisfy 1 <= from_bar <= to_bar <= {total_bars}",
        where="from_bar",
        hint="Bars count over the whole song, from 1; get_state shows where each section starts.",
    )
