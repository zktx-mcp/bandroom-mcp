"""What the song plays of the sung lines the work keeps, and which tracks and lyrics parts the person switched off.

The work kept beside the events (``engine/work.mjs``) holds each sung line the person accepted, by the lyrics part and
the sung input it was made from (``core.singing.kept``), and each mute the person set. Neither is part of the song's
history: undo and redo do not change them, and a step back finds the line made for that state again. What they mean
is decided here, from the state at the very revision the work was read at (``Work.revision``), so a read never pairs
rows with another state:

- the line a lyrics part plays (``vocals``): among the rows of that part only, while its fit is current, the row of
  its sung input as it is now (``core.lyrics.sung_input_hash``) on the track it is fitted to, the newest of that key as
  the work gives it. Never the newest row of the project, never by the input alone, never by voice. A part with rows
  but none of its input now has a stale line (its words, voice, vocoder, notes or the tempo changed); one with none has
  no line; when the work could not be read, whether it has one is unknown (``UNREADABLE``), not none. Every line kept
  for the part (``Vocal.lines``) is given with it, as evidence of the files it was sung with (``core.singing``);
- what it needs before it can be sung at all (``needs``): a current fit, a voice and a vocoder, apart from its line;
- the mutes (``muted``): the newest setting of each key, of what the song has now: a track by its id (the revision
  that created it, kept on a rename; a track made again is another), a lyrics part by its name.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from bandroom.core.lyrics import CURRENT, fitted, sung_input_hash, vocal_mix
from bandroom.core.state import track_names_by_id
from bandroom.errors import BandroomError, require
from bandroom.export.tempo import time_map
from bandroom.jsonutil import is_whole

if TYPE_CHECKING:
    from bandroom.export.smf import Sending

# How a lyrics part's sung line stands: the work keeps one made from it as it is now, only ones made from it as it was,
# none, or the work could not be read.
LINE_CURRENT, LINE_STALE, LINE_NONE, UNREADABLE = "current", "stale", "none", "unreadable"
TRACK, LYRICS = "track", "lyrics"  # the kinds of mute keys


@dataclass(frozen=True)
class Work:
    """The work as one read gave it (``engine.work_read``): the events revision it was read at, the newest row of each
    lyrics part, track and input (no samples; the newest of each key is decided there, ``engine/work.mjs``), the newest
    mute setting by (kind, key), and the newest row ids (what a poll compares)."""

    revision: int
    renders: tuple[dict[str, Any], ...]
    mutes: dict[tuple[str, str], bool]
    changes: dict[str, int]


@dataclass(frozen=True)
class Vocal:
    """A lyrics part as the song plays it: its fit's state, its track (name and id now), its mix, what it needs before
    it can be sung, how its line stands, and the line played when current."""

    name: str
    fit: str
    track: str | None
    track_id: int | None
    voice: str | None
    vocoder: str | None
    mix: dict[str, int]
    own_mix: dict[str, int]
    needs: tuple[str, ...]
    line: str
    current: dict[str, Any] | None = None
    input: str | None = None  # the identity of its sung input now (``sung_input_hash``), while its fit is current
    # every line the work keeps for the part (the newest of each track and input), none when it could not be read: the
    # evidence of what its voice and vocoder were sung with before (``core.singing.changed_from``), not what it plays
    lines: tuple[dict[str, Any], ...] = ()

    @property
    def seconds(self) -> float:
        """Where the current line starts on the song's time map."""
        assert self.current is not None
        return self.current["start"] * self.current["hop"] / self.current["rate"]

    @property
    def samples(self) -> int:
        assert self.current is not None
        return self.current["frames"] * self.current["hop"]

    @property
    def end(self) -> float:
        """Where the current line ends on the song's time map."""
        assert self.current is not None
        return self.seconds + self.samples / self.current["rate"]

    def summary(self) -> dict[str, Any]:
        """As reads tell it."""
        out: dict[str, Any] = {"lyrics": self.name, "fit": self.fit, "track": self.track, "track_id": self.track_id, "voice": self.voice,
                               "vocoder": self.vocoder, "mix": self.mix, "own_mix": sorted(self.own_mix), "line": self.line}
        if self.needs:
            out["needs"] = list(self.needs)
        if self.input is not None:
            out["input"] = self.input  # what Sing is asked for: the sung input shown, and no other (``/api/sing``)
        if self.current is not None:
            c = self.current
            out["current"] = {"id": c["id"], "seconds": self.seconds, "end": self.end, "rate": c["rate"], "samples": self.samples,
                              "sha256": c["sha256"], "made": c["made"]}
        return out


def vocals(state: dict[str, Any], decided: Sending, work: Work | None) -> list[Vocal]:
    """Every lyrics part of ``state`` (the state at ``work.revision``) with the line it plays, by name; ``work`` None
    when it could not be read."""
    if work is not None:
        require(work.revision == state["revision"], "BAD_EVENT_LOG", f"The work was read at revision {work.revision}, not {state['revision']}")
    times = time_map(state, decided.layout)
    ids = {name: track["id"] for name, track in state["tracks"].items()}
    out = []
    for lyrics in fitted(state, decided):
        record = lyrics.record
        needs = tuple(["fit"] if lyrics.state != CURRENT else []) + tuple(key for key in ("voice", "vocoder") if key not in record)
        made_from = sung_input_hash(lyrics, times) if lyrics.state == CURRENT else None
        current, rows, line = None, [], UNREADABLE
        if work is not None:
            rows = [row for row in work.renders if row["lyrics"] == lyrics.name]  # this part's lines first
            if made_from is not None:
                # the work gives one row for each lyrics part, track and input (the newest): the key a line is chosen by
                current = next((row for row in rows if row["input"] == made_from and row["track"] == record["fit"]["track"]), None)
            line = LINE_CURRENT if current is not None else LINE_STALE if rows else LINE_NONE
        out.append(Vocal(
            lyrics.name, lyrics.state, lyrics.track, ids.get(lyrics.track) if lyrics.track else None, record.get("voice"), record.get("vocoder"),
            vocal_mix(record), dict(record.get("mix", {})), needs, line, current, made_from, tuple(rows),
        ))
    return out


def muted(state: dict[str, Any], work: Work) -> tuple[list[int], list[str]]:
    """The tracks (by id) and lyrics parts (by name) of ``state`` that are switched off: a key the song no longer has
    switches nothing off."""
    ids = set(track_names_by_id(state))
    tracks = sorted(int(key) for (kind, key), on in work.mutes.items() if on and kind == TRACK and key.isdigit() and int(key) in ids)
    lyrics = sorted(key for (kind, key), on in work.mutes.items() if on and kind == LYRICS and key in state.get("lyrics", {}))
    return tracks, lyrics


def mute_rows(state: dict[str, Any], tracks: Any, lyrics: Any, on: Any, *, every: Any = False) -> list[dict[str, Any]]:
    """The rows a person's mute keeps: each track (by id) and lyrics part (by name) the song has now, all switched off
    or all on; refused whole (TRACK_MISSING, LYRICS_MISSING) when one is not the song's. ``every``: the gesture is
    every track and lyrics part (mute all), refused (SONG_PARTS_CHANGED) when the song has others now than those named,
    so none is left out; what is kept is still one row per key."""
    require(isinstance(on, bool), "BAD_ARGUMENT", "'muted' must be true or false", where="muted")
    require(isinstance(every, bool), "BAD_ARGUMENT", "'all' must be true or false", where="all")
    require(isinstance(tracks, list) and isinstance(lyrics, list) and (tracks or lyrics), "BAD_ARGUMENT", "Name the tracks and lyrics to switch",
            where="tracks", hint="tracks: track ids; lyrics: lyrics names.")
    ids = set(track_names_by_id(state))
    for track in tracks:
        if not (is_whole(track, 1, None) and track in ids):
            raise BandroomError("TRACK_MISSING", f"The song has no track {track!r}", where="tracks", hint="Nothing was switched. Read the song again.")
    for name in lyrics:
        if not (isinstance(name, str) and name in state.get("lyrics", {})):
            raise BandroomError("LYRICS_MISSING", f"The song has no lyrics {name!r}", where="lyrics", hint="Nothing was switched. Read the song again.")
    if every and (set(tracks) != ids or set(lyrics) != set(state.get("lyrics", {}))):
        raise BandroomError("SONG_PARTS_CHANGED", "The song has other tracks or lyrics now than the ones named", where="all",
                            hint="Nothing was switched. Read the song again and switch them all again.")
    return [*({"kind": TRACK, "key": str(t), "muted": on} for t in dict.fromkeys(tracks)),
            *({"kind": LYRICS, "key": n, "muted": on} for n in dict.fromkeys(lyrics))]
