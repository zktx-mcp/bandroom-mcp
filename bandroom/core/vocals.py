"""What the song plays of the vocal renders the work keeps, and which tracks the person switched off.

The work kept beside the events (``engine/work.mjs``) holds, as they are now and with no history of them, the one
render each vocal track keeps (the last one the studio kept of the whole track, ``core.singing.kept``), what each
vocal track was rendered with, each track's mute setting and the agents' sing requests while they are of use, each by
the track's id (the revision that created it: kept on a rename, never another track's; a track made again under the
same name is another, and deleting a track takes its rows away, ``EventStore.append``). None is part of the song's
history. What they mean is decided here, from the state at the very revision the work was read at (``Work.revision``),
so a read never pairs rows with another state:

- the render a vocal track plays (``vocals``): the one it keeps, as it was kept, whatever has changed since (words,
  fit, voice, notes or tempo): an edit never renders, moves or drops it, and only a new render of the track replaces
  it. Its line is rendered with one, none without; when the work could not be read, whether it has one is unknown
  (``UNREADABLE``), not none. What the track was rendered with (``Vocal.known``: each fact of the files of each voice,
  vocoder and lexicon a render of it was made with, kept apart from the render and when another took its place) is
  given with it, as the evidence a new render is compared with (``core.singing.changed_from``);
- what it needs before it can be rendered (``needs``): a current fit that sings a note, a voice and a vocoder, apart
  from its line: how its words stand against its guide decides what a new render sings, never what plays;
- its newest sing request (``Vocal.request``), and its last step kept: pending (none yet), claimed by a studio page,
  withdrawn by the call that asked, or finished with its outcome. A claimed request says when the page took it, not
  that the page is still at it: a page closed meanwhile never finishes it, and the next request for the track, once a
  later one was claimed, lets it go (``engine/work.mjs`` ask);
- the mutes (``muted``): each track's setting as the person last switched it, of what the song has now; a track never
  switched has its kind's start (``starts_muted``: a vocal track starts muted, an instrument track on);
- the vocal tracks the song is not ready for (``unready``): each one switched on with no render. The studio's Play
  waits for them, and the finished song's WAV export is refused while there are any (``not_ready``); a listen leaves
  them out and says so.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bandroom.core.lyrics import CURRENT, fitted, vocal_mix
from bandroom.core.phrases import line_input, phrases
from bandroom.core.state import is_vocal, ordered_tracks, track_names_by_id
from bandroom.errors import BandroomError, require
from bandroom.export.tempo import time_map
from bandroom.jsonutil import is_whole

if TYPE_CHECKING:
    from bandroom.export.smf import Sending

# How a vocal track's line stands: the work keeps a render of it, keeps none, or could not be read.
RENDERED, LINE_NONE, UNREADABLE = "rendered", "none", "unreadable"


@dataclass(frozen=True)
class Work:
    """The work as one read gave it (``engine.work_read``): the events revision it was read at, the render each vocal
    track keeps (its row: no provenance, evidence or samples), each track's mute setting the person kept (by track
    id), the newest row ids (what a poll compares), the newest sing request of each vocal track with its steps, the
    work file it was read from (``bandroom.works``: its id), whose state at that revision is the one its rows are
    paired with (``EventStore.state_of``), and what each vocal track was rendered with (``known``: by track id, each
    fact's value as ``core.singing.known`` names them)."""

    revision: int
    renders: tuple[dict[str, Any], ...]
    mutes: dict[int, bool]
    changes: dict[str, int]
    requests: tuple[dict[str, Any], ...] = ()
    work: str | None = None
    known: dict[int, dict[str, str]] = field(default_factory=dict)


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
        # not predicted: each phoneme from its note's start to the next onset (sooner where the next phrase's first sounds
        # begin, ``core.singing``), a vowel held over notes as one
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
    """A vocal track as the song plays it: its name and id, its fit's state and the instrument track the fit follows
    (its guide, by name and id now), what sings it, its mix, what it needs before it can be rendered, how its line
    stands, and the render it plays."""

    name: str
    id: int
    fit: str
    guide: str | None
    guide_id: int | None
    voice: str | None
    vocoder: str | None
    mix: dict[str, int]
    own_mix: dict[str, int]
    needs: tuple[str, ...]
    line: str
    input: str | None = None  # what a render of it sings now (``core.phrases.line_input``), while its fit is current
    current: dict[str, Any] | None = None  # the render it plays: the one the work keeps for it
    # what its voices, vocoders and lexicons were rendered with (``Work.known``; none known when the work could not be
    # read): what a new render is compared with (``core.singing.changed_from``)
    known: dict[str, str] = field(default_factory=dict)
    request: dict[str, Any] | None = None  # its newest sing request (``request_state``)

    def summary(self) -> dict[str, Any]:
        """As reads tell it."""
        out: dict[str, Any] = {"track": self.name, "id": self.id, "fit": self.fit, "guide": self.guide, "guide_id": self.guide_id,
                               "voice": self.voice, "vocoder": self.vocoder, "mix": self.mix, "own_mix": sorted(self.own_mix), "line": self.line}
        if self.needs:
            out["needs"] = list(self.needs)
        if self.input is not None:
            out["input"] = self.input  # what Sing is asked for: the track as shown, and no other (``/api/sing``)
        if self.current is not None:
            out["current"] = placed(self.current)
        if self.request is not None:
            out["request"] = self.request
        return out


def vocals(state: dict[str, Any], decided: Sending, work: Work | None) -> list[Vocal]:
    """Every vocal track of ``state`` (the state at ``work.revision``) with the render it plays, in track order;
    ``work`` None when it could not be read."""
    if work is not None:
        require(work.revision == state["revision"], "BAD_EVENT_LOG", f"The work was read at revision {work.revision}, not {state['revision']}")
    times = time_map(state, decided.layout)
    ids = {name: track["id"] for name, track in state["tracks"].items()}
    out = []
    for lyrics in fitted(state, decided):
        record, track_id = lyrics.record, lyrics.record["id"]
        found = phrases(lyrics, times) if lyrics.state == CURRENT else []
        # a fit current and singing a note, as ``core.singing.line`` takes it: a fit that sings none needs one that does
        needs = tuple(["fit"] if not found else []) + tuple(key for key in ("voice", "vocoder") if key not in record)
        made_from = line_input(record, found) if lyrics.state == CURRENT else None
        line, request, current = UNREADABLE, None, None
        known: dict[str, str] = {}
        if work is not None:
            current = next((row for row in work.renders if row["track"] == track_id), None)  # the work keeps one per track
            request = next((request_state(r) for r in work.requests if r["track"] == track_id), None)
            line = RENDERED if current else LINE_NONE
            known = work.known.get(track_id, {})
        out.append(Vocal(
            lyrics.name, track_id, lyrics.state, lyrics.track, ids.get(lyrics.track) if lyrics.track else None, record.get("voice"),
            record.get("vocoder"), vocal_mix(record), dict(record.get("mix", {})), needs, line, made_from, current, known, request,
        ))
    return out


def starts_muted(track: dict[str, Any]) -> bool:
    """How a track the person never switched stands: a new vocal track starts muted (it has no render yet), an
    instrument track on. Rendering never switches a track; the person's setting, once kept, is what stands."""
    return is_vocal(track)


def muted(state: dict[str, Any], work: Work) -> list[int]:
    """The tracks of ``state`` that are switched off, by id, in track order: the setting the person kept for each, or
    its kind's start (``starts_muted``). A setting kept for a track the song no longer has switches nothing off."""
    return [track["id"] for _, track in ordered_tracks(state) if work.mutes.get(track["id"], starts_muted(track))]


def unready(parts: list[Vocal], off: list[int]) -> list[Vocal]:
    """The vocal tracks of ``parts`` (``vocals``) that are switched on (not in ``off``, the tracks switched off:
    ``muted``) and have no render. The one decision of which vocal tracks the song is not ready for: the studio's Play
    waits for them (the song read's ``unready``), and a WAV export is refused while there are any (``not_ready``)."""
    return [part for part in parts if part.line != RENDERED and part.id not in off]


def not_ready(parts: list[Vocal]) -> BandroomError:
    """The refusal of a WAV export while vocal tracks switched on have no render (``unready``, of a work that was read:
    one that could not be read refuses the export before, as itself): it names each one, what it lacks, and what makes
    the song ready. Nothing is rendered or switched off for it."""
    lacks = "; ".join(f"{part.name}: " + (f"not rendered, and cannot be until it has {', '.join(part.needs)}" if part.needs
                                          else "not rendered") for part in parts)
    return BandroomError(
        "VOCALS_NOT_RENDERED", f"Vocal tracks switched on have no render. {lacks}", where="tracks",
        hint="Nothing was exported, rendered or switched off. The song exports once each is rendered (Sing in the studio, or the tool sing), or "
             "without it once the person switches it off in the studio; a request for the file alone asks for neither.",
        affected=[{"track": part.name, "line": part.line, "needs": list(part.needs)} for part in parts],
    )


def mute_rows(state: dict[str, Any], tracks: Any, on: Any, *, every: Any = False) -> list[dict[str, Any]]:
    """The rows a person's mute keeps: each track (by id) the song has now, instrument or vocal, all switched off or
    all on; refused whole (TRACK_MISSING) when one is not the song's. ``every``: the gesture is every track (mute all),
    refused (SONG_PARTS_CHANGED) when the song has other tracks now than those named, so none is left out; what is kept
    is still one row per track."""
    require(isinstance(on, bool), "BAD_ARGUMENT", "'muted' must be true or false", where="muted")
    require(isinstance(every, bool), "BAD_ARGUMENT", "'all' must be true or false", where="all")
    require(isinstance(tracks, list) and tracks, "BAD_ARGUMENT", "Name the tracks to switch", where="tracks", hint="tracks: track ids.")
    ids = set(track_names_by_id(state))
    for track in tracks:
        if not (is_whole(track, 1, None) and track in ids):
            raise BandroomError("TRACK_MISSING", f"The song has no track {track!r}", where="tracks", hint="Nothing was switched. Read the song again.")
    if every and set(tracks) != ids:
        raise BandroomError("SONG_PARTS_CHANGED", "The song has other tracks now than the ones named", where="all",
                            hint="Nothing was switched. Read the song again and switch them all again.")
    return [{"track": t, "muted": on} for t in dict.fromkeys(tracks)]
