"""What the song plays of the vocal renders the work keeps, and which tracks and lyrics parts the person switched off.

The work kept beside the events (``engine/work.mjs``) holds, as they are now and with no history of them, the one
render each lyrics part keeps (the last one the studio kept of the whole part, named by the input it was rendered from
and the track it was fitted to, ``core.singing.kept``), what each part was rendered with, each mute setting of the
person and the agents' sing requests while they are of use. None is part of the song's history: undo and redo do not change them. What they mean is decided
here, from the state at the very revision the work was read at (``Work.revision``), so a read never pairs rows with
another state:

- the render a lyrics part plays (``vocals``): while its fit is current, the render the part keeps when it was made
  from the part's input as it is now (``core.phrases.line_input``), on the track the part is fitted to. Never another
  part's, never by voice, never one made from another input, and never a part of one. The part's line is current when
  its render is that one (a step back to the state it was made of makes it current again), stale when its render is of
  another input (words, voice, vocoder, lexicon, notes or tempo changed where they are sung: the whole part is rendered
  again), none with no render; when the work could not be read, whether it has one is unknown (``UNREADABLE``), not
  none. What the part was rendered with (``Vocal.known``: each fact of the files of each voice, vocoder and lexicon a
  render of it was made with, kept apart from the render and when another took its place) is given with it, as the
  evidence a new render is compared with (``core.singing.changed_from``);
- what it needs before it can be rendered at all (``needs``): a current fit that sings a note, a voice and a vocoder,
  apart from its line;
- its newest sing request (``Vocal.request``), and its last step kept: pending (none yet), claimed by a studio page,
  withdrawn by the call that asked, or finished with its outcome. A claimed request says when the page took it, not
  that the page is still at it: a page closed meanwhile never finishes it, and the next request for the part, once a
  later one was claimed, lets it go (``engine/work.mjs`` ask);
- the mutes (``muted``): the setting of each key, of what the song has now: a track by its id (the revision that
  created it, kept on a rename; a track made again is another), a lyrics part by its name;
- the parts the song is not ready for (``unready``): each one switched on whose line is not current. The studio's Play
  waits for them, and the finished song's WAV export is refused while there are any (``not_ready``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bandroom.core.lyrics import CURRENT, fitted, vocal_mix
from bandroom.core.phrases import line_input, phrases
from bandroom.core.state import track_names_by_id
from bandroom.errors import BandroomError, require
from bandroom.export.tempo import time_map
from bandroom.jsonutil import is_whole

if TYPE_CHECKING:
    from bandroom.export.smf import Sending

# How a lyrics part's sung line stands: the render the work keeps for it was made from it as it is now, from it as it
# was, there is none, or the work could not be read.
LINE_CURRENT, LINE_STALE, LINE_NONE, UNREADABLE = "current", "stale", "none", "unreadable"
TRACK, LYRICS = "track", "lyrics"  # the kinds of mute keys


@dataclass(frozen=True)
class Work:
    """The work as one read gave it (``engine.work_read``): the events revision it was read at, the render each lyrics
    part keeps (its row: no provenance, evidence or samples), the mute setting of each (kind, key), the newest row ids (what a poll compares), the newest
    sing request of each lyrics part with its steps, the work file it was read from (``bandroom.works``: its id), whose
    state at that revision is the one its rows are paired with (``EventStore.state_of``), and what each lyrics part was
    rendered with (``known``: by part, each fact's value as ``core.singing.known`` names them)."""

    revision: int
    renders: tuple[dict[str, Any], ...]
    mutes: dict[tuple[str, str], bool]
    changes: dict[str, int]
    requests: tuple[dict[str, Any], ...] = ()
    work: str | None = None
    known: dict[str, dict[str, str]] = field(default_factory=dict)


def placed(row: dict[str, Any]) -> dict[str, Any]:
    """A render as the song places it: its id, where it starts and ends on the song's time map (seconds), its rate,
    samples, SHA-256 and when it was made."""
    seconds, samples = row["start"] * row["hop"] / row["rate"], row["frames"] * row["hop"]
    return {"id": row["id"], "seconds": seconds, "end": seconds + samples / row["rate"], "rate": row["rate"], "samples": samples,
            "sha256": row["sha256"], "made": row["made"]}


def given(row: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    """What a render's models were given, from its evidence (``core.singing.kept``), as reads tell it: for each phrase,
    whether its durations and pitch were predicted or written, and each phoneme sounding in what was kept of it, as
    [phoneme, start, end (seconds on the song's time map: frames of the render's grid), the lowest and highest pitch it
    was given (MIDI)]. What the models were given, not what is heard: listening says that."""
    rate, hop = row["rate"], row["hop"]
    out = []
    for phrase in evidence["phrases"]:
        first = phrase["render"]["start"]  # the frame the models' output starts at
        kept_from = first + phrase["crop"]["offset"]
        kept_to = kept_from + phrase["crop"]["frames"]
        at, sounding = first, []
        for phoneme, frames in zip(phrase["phonemes"], phrase["durations"]):
            a, b = max(at, kept_from), min(at + frames, kept_to)
            if a < b:
                pitch = phrase["pitch"][a - first : b - first]
                sounding.append([phoneme, round(a * hop / rate, 3), round(b * hop / rate, 3), round(min(pitch), 2), round(max(pitch), 2)])
            at += frames
        # not predicted: each phoneme from its note's start to the next onset, a vowel held over notes as one
        out.append({"duration": "predicted" if phrase["predicted"]["duration"] else "the notes' own",
                    "pitch": "predicted" if phrase["predicted"]["pitch"] else "the notes' own", "phonemes": sounding})
    return {"format": ["phoneme", "start (s)", "end (s)", "lowest pitch given (MIDI)", "highest"], "phrases": out}


def told_given(row: dict[str, Any], evidence: Callable[[int], dict[str, Any]]) -> dict[str, Any]:
    """What the models of the render ``row`` were given (``given``), from its evidence as ``evidence`` reads it by the
    render's id, or why that could not be read (``given_unavailable``): every other fact read with it stands either
    way. Read only when asked for one render, never with every song read."""
    try:
        return {"given": given(row, evidence(row["id"]))}
    except BandroomError as exc:
        return {"given_unavailable": exc.to_dict()}


# How a sing request stands: its last step kept (``engine/work.mjs``), or none yet.
PENDING, CLAIMED, WITHDRAWN, FINISHED = "pending", "claimed", "withdrawn", "finished"
# How long after it was asked a studio page may claim a sing request: the asking call waits that long, then withdraws
# it, and a page never takes an older one.
CLAIM_SECONDS = 20


def request_state(request: dict[str, Any]) -> dict[str, Any]:
    """A sing request as reads tell it: its id, who asked and when, the input it was asked for, how it stands (its last
    step kept, and when: ``since``), and what it finished with."""
    steps = request["steps"]
    state = FINISHED if FINISHED in steps else WITHDRAWN if WITHDRAWN in steps else CLAIMED if CLAIMED in steps else PENDING
    out = {"id": request["id"], "agent": request["agent"], "made": request["made"], "input": request["input"], "state": state}
    if state != PENDING:
        out["since"] = steps[state]["made"]
    if state in (FINISHED, WITHDRAWN):
        out["outcome"] = steps[state]["detail"]
    return out


@dataclass(frozen=True)
class Vocal:
    """A lyrics part as the song plays it: its fit's state, its track (name and id now), its mix, what it needs before
    it can be rendered, how its line stands, and the render it plays."""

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
    input: str | None = None  # what it is rendered from now (``core.phrases.line_input``), while its fit is current
    current: dict[str, Any] | None = None  # the render it plays: the one it keeps, when of its input now, on its track
    # what its voices, vocoders and lexicons were rendered with (``Work.known``; none known when the work could not be
    # read): what a new render is compared with (``core.singing.changed_from``)
    known: dict[str, str] = field(default_factory=dict)
    request: dict[str, Any] | None = None  # its newest sing request (``request_state``)

    def summary(self) -> dict[str, Any]:
        """As reads tell it."""
        out: dict[str, Any] = {"lyrics": self.name, "fit": self.fit, "track": self.track, "track_id": self.track_id, "voice": self.voice,
                               "vocoder": self.vocoder, "mix": self.mix, "own_mix": sorted(self.own_mix), "line": self.line}
        if self.needs:
            out["needs"] = list(self.needs)
        if self.input is not None:
            out["input"] = self.input  # what Sing is asked for: the part as shown, and no other (``/api/sing``)
        if self.current is not None:
            out["current"] = placed(self.current)
        if self.request is not None:
            out["request"] = self.request
        return out


def vocals(state: dict[str, Any], decided: Sending, work: Work | None) -> list[Vocal]:
    """Every lyrics part of ``state`` (the state at ``work.revision``) with the render it plays, by name; ``work``
    None when it could not be read."""
    if work is not None:
        require(work.revision == state["revision"], "BAD_EVENT_LOG", f"The work was read at revision {work.revision}, not {state['revision']}")
    times = time_map(state, decided.layout)
    ids = {name: track["id"] for name, track in state["tracks"].items()}
    out = []
    for lyrics in fitted(state, decided):
        record = lyrics.record
        found = phrases(lyrics, times) if lyrics.state == CURRENT else []
        # a fit current and singing a note, as ``core.singing.line`` takes it: a fit that sings none needs one that does
        needs = tuple(["fit"] if not found else []) + tuple(key for key in ("voice", "vocoder") if key not in record)
        made_from = line_input(record, found) if lyrics.state == CURRENT else None
        line, request, current = UNREADABLE, None, None
        known: dict[str, str] = {}
        if work is not None:
            kept = next((row for row in work.renders if row["lyrics"] == lyrics.name), None)  # the work keeps one per part
            request = next((request_state(r) for r in work.requests if r["lyrics"] == lyrics.name), None)
            if kept is not None and made_from is not None and kept["input"] == made_from and kept["track"] == record["fit"]["track"]:
                current = kept
            line = LINE_CURRENT if current else LINE_STALE if kept else LINE_NONE
            known = work.known.get(lyrics.name, {})
        out.append(Vocal(
            lyrics.name, lyrics.state, lyrics.track, ids.get(lyrics.track) if lyrics.track else None, record.get("voice"), record.get("vocoder"),
            vocal_mix(record), dict(record.get("mix", {})), needs, line, made_from, current, known, request,
        ))
    return out


def muted(state: dict[str, Any], work: Work) -> tuple[list[int], list[str]]:
    """The tracks (by id) and lyrics parts (by name) of ``state`` that are switched off: a key the song no longer has
    switches nothing off."""
    ids = set(track_names_by_id(state))
    tracks = sorted(int(key) for (kind, key), on in work.mutes.items() if on and kind == TRACK and key.isdigit() and int(key) in ids)
    lyrics = sorted(key for (kind, key), on in work.mutes.items() if on and kind == LYRICS and key in state.get("lyrics", {}))
    return tracks, lyrics


def unready(parts: list[Vocal], off: list[str]) -> list[Vocal]:
    """The lyrics parts of ``parts`` (``vocals``) that are switched on (not in ``off``, the lyrics parts switched off:
    ``muted``) and have no render of them as they are now (their line is not current). The one decision of which parts
    the song is not ready for: the studio's Play waits for them (the song read's ``unready``), and a WAV export is
    refused while there are any (``not_ready``)."""
    return [part for part in parts if part.line != LINE_CURRENT and part.name not in off]


def not_ready(parts: list[Vocal]) -> BandroomError:
    """The refusal of a WAV export while lyrics parts switched on have no render of them as they are now (``unready``):
    it names each one, what it lacks, and what makes the song ready. Nothing is rendered or switched off for it."""
    lacks = "; ".join(f"{part.name}{f' on {part.track}' if part.track else ''}: "
                      + (f"cannot be rendered until it has {', '.join(part.needs)}" if part.needs
                         else "its render is out of date" if part.line == LINE_STALE else "not rendered") for part in parts)
    return BandroomError(
        "VOCALS_NOT_CURRENT", f"Lyrics parts switched on have no render of them as they are now. {lacks}", where="lyrics",
        hint="Nothing was exported. Render each of them (Sing in the studio, or the tool sing) or switch it off (M in the studio), then export again.",
        affected=[{"lyrics": part.name, "track": part.track, "line": part.line, "needs": list(part.needs)} for part in parts],
    )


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
