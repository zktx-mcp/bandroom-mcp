"""What the song's MIDI does that its writer may not have meant, found without listening: the read of ``check_midi``.

Facts only: each is a place, what is written there and what it does, never a verdict on the music or a repair. Two sources
tell them, kept apart. The build's messages, in the order they are sent, tell what the notes and messages themselves say:
notes of one key that overlap on one channel, notes the song's end cuts, system exclusive with a wrong checksum or an
address no part parameter starts at, resets after something was sent, and what General MIDI does not take. The synthesizer's run
over the same messages (``bandroom/engine/held.mjs`` readCheck) tells what its receiver was observed to do: soundfont choices, notes that
started no voice on a part, notes it ended, values that changed while a note of an earlier section was held, key pressure no
note takes, and data entry on a parameter selected elsewhere. Whether a note ended early is told from both: the run says
when its receiver let go of it, and the build when it is written to end (``_ends``). Without a run the first still answer,
and the others are named as not checked.

The whole song is looked at, and every occurrence is a finding. The ones the bars and the track asked for have no part in
are left out first; only then are those of one written thing that say the same told as one (``_together``), and the answer
cut to ``SHOWN`` of a kind, the rest reached with ``first``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from typing import Any

from bandroom.core.inputs import bar_range, require_kind, track_of
from bandroom.core.layout import Layout, song_layout
from bandroom.core.state import instrument_tracks, is_drums
from bandroom.core.views import source_shown
from bandroom.dsl.parse import format_position
from bandroom.errors import BandroomError, require
from bandroom.export.smf import Scheduled, Sending, last_build, sending
from bandroom.export.system_exclusive import GM, GM2, GS, gs_checksum, gs_frame, gs_part_unknown, reset_system
from bandroom.jsonutil import is_whole
from bandroom.midi.numbers import DRUM_CHANNEL

SHOWN = 20  # how many findings of a kind one answer lists

# Each kind of finding, with what it says of the places it lists.
BY_MESSAGES = {
    "undelivered": "the file retains these bytes but the Studio receiver cannot be sent this packet sequence",
    "overlap": "the note starts while another of its key is held on the same port and channel: which note-off ends which is the receiver's to decide",
    "cut_at_song_end": "the note is written past the song's end and ends there",
    "bad_checksum": "a Roland GS message whose checksum is not the one its bytes make: it is sent as written, and what a receiver does with it is not told here",
    "unknown_part_address": "a GS data set or request to a part, starting where no part parameter of the SC-8850 starts: other devices may differ, and addresses outside the parts are not looked at",
    "reset": "a reset of the whole synthesizer later than the song's start, or after something else was sent: a receiver sets back the MIDI settings it resets by it, also those sent before",
    "not_taken": "sent while General MIDI is on, which does not take it",
    "drum_channel": "played while General MIDI is on, where channel 10 alone plays drums and nothing else",
}
BY_ENGINE = {
    "soundfont": "the synthesizer selected a different soundfont or DLS bank LSB, or could not confirm a selection (selected is null)",
    "silent": "the note starts no voice of its own sound on that part of Bandroom's synthesizer",
    "ended_early": "the synthesizer ends or cuts the note before the note is written to end",
    "reaches_held_note": "a value written elsewhere changes on the part while it holds a note from an earlier section",
    "no_key_held": "key pressure no note takes: none of its key is held on the part, and none starts there before another value",
    "data_entry": "data entry with no parameter selected or for one selected at another place, and every increment or decrement; changed says whether the part's values were others after it",
}
LIMIT = ("Facts of the messages and of what Bandroom's synthesizer decided, not a judgement of the music. The run makes no samples, so it does not tell whether a "
         "take-over by legato or Portamento Control found a voice still sounding, which voices the polyphony limit took, how long a release lasts, or whether anything is "
         "heard: a value that changes under a held note is told as the value, not as a sound. A single key's own bend (key_bend) and what system exclusive sets are not followed to held notes.")

Rows = dict[str, list[dict[str, Any]]]  # what the engine's run told (``bandroom.engine.checked``)


@dataclass(frozen=True)
class _Finding:
    """One occurrence: the messages it is about, by their index in the schedule, the first the one it is told at; what
    more is said of it; what the occurrences told as one with it have in common (``one``; None for one told by itself);
    the sound that cannot be played it is due to, by its number (``Performance.lacking``); and the message at which it
    comes about, where that is another than the one it is told at (``when``)."""

    kind: str
    about: list[int]
    says: dict[str, Any] = field(default_factory=dict)
    one: tuple[Any, ...] | None = None
    use: int | None = None
    when: int | None = None


def midi_checks(state: dict[str, Any], told: Rows | BandroomError, lacking: Iterable[dict[str, Any]], *, track: str | None = None, bars: Any = None,
                first: Any = 1) -> dict[str, Any]:
    """The findings over the song bars ``bars`` ("9" or "9-12"; None: the whole song), of ``track`` (None: of every one),
    those of each kind from number ``first`` on. ``told``: what the engine's run told, or why there is none; ``lacking``:
    the sounds whose soundfont cannot be played, in the performance's order (``Performance.lacking``)."""
    layout = song_layout(state)
    require(layout.total_bars > 0, "NO_STRUCTURE", "The song has no bars yet", where="song", hint="set_structure writes the song's sections.")
    require(is_whole(first, 1), "BAD_ARGUMENT", f"Invalid first {first!r}", where="first", hint="The number of the first finding of each kind to list, from 1: the next a kind gives.")
    since, until = (1, layout.total_bars) if bars is None else bar_range(bars, layout.total_bars)
    start, end = layout.bars[since - 1].start, layout.bars[until - 1].end
    holder = origin = None
    if track is not None:
        holder, own = track_of(state, track)
        require_kind(holder, own, vocal=False, doing="sends MIDI messages")
        origin = own["id"]
    schedule, lost = last_build(state).schedule, tuple(lacking)
    ran = not isinstance(told, BandroomError)

    def in_bars(message: Scheduled) -> bool:
        return start <= message.tick < end or message.tick == end == layout.end

    def asked(finding: _Finding) -> bool:
        """Whether one message of it is both in the bars and of the track, or it comes about in the bars and one is of the
        track: a note cut in a bar is found there, by its own track and by the one that cuts it, and in the bar it starts
        in by its own alone."""
        of_track = [message for message in (schedule[index] for index in finding.about) if track is None or message.origin == origin]
        return any(map(in_bars, of_track)) or bool(of_track) and in_bars(schedule[finding.about[0] if finding.when is None else finding.when])

    ends = _ends(schedule)
    found = [finding for finding in (*_by_messages(state, schedule, sending(state), ends), *(_by_engine(state, schedule, told, lost, ends) if ran else [])) if asked(finding)]  # type: ignore[arg-type]
    spot = _spots(state, layout, schedule)
    kinds: dict[str, dict[str, Any]] = {}
    for kind, what in {**BY_MESSAGES, **BY_ENGINE}.items():
        rows = _together(sorted((finding for finding in found if finding.kind == kind), key=lambda finding: schedule[finding.about[0]].tick))
        if rows:
            after = first + SHOWN
            kinds[kind] = {"what": what, "count": len(rows), "found": [{**spot(row.about[0]), **row.says, **_others(row, spot)} for row in rows[first - 1:after - 1]],
                           **({"next": after} if len(rows) >= after else {})}
    due = {finding.use for finding in found}
    unplayable = [{key: entry[key] for key in ("track", "soundfont", "code", "message")} for n, entry in enumerate(lost) if track is None or entry["track"] == holder or n in due]
    return {
        "revision": state["revision"], "bars": f"{since}-{until}", **({"track": holder} if holder is not None else {}), "findings": kinds,
        **({"lacking": unplayable} if unplayable else {}),
        "checked": [*BY_MESSAGES, *(BY_ENGINE if ran else [])],
        **({} if ran else {"not_checked": {"kinds": list(BY_ENGINE), "why": told.to_dict()}}),  # type: ignore[union-attr]
        "limit": LIMIT,
    }


def _together(findings: list[_Finding]) -> list[_Finding]:
    """The occurrences, those with the same ``one`` told as one: at the first, with the others' other messages and how many
    messages say it (``messages``)."""
    alike: dict[Any, list[_Finding]] = {}
    for n, finding in enumerate(findings):
        alike.setdefault(n if finding.one is None else finding.one, []).append(finding)
    return [first if first.one is None else
            replace(first, about=[first.about[0], *dict.fromkeys(index for each in same for index in each.about[1:])],
                    says={**first.says, "messages": len({each.about[0] for each in same})})
            for same in alike.values() for first in same[:1]]


def _spots(state: dict[str, Any], layout: Layout, schedule: list[Scheduled]) -> Callable[[int], dict[str, Any]]:
    """How a message is told: its song position, and the target of the written item it comes from, or its track and what
    sets it."""
    names = {track["id"]: name for name, track in instrument_tracks(state)}
    shown = {origin: source_shown(state, layout, name) for origin, name in {None: None, **names}.items()}

    def spot(index: int) -> dict[str, Any]:
        message = schedule[index]
        item = shown[message.origin](message.source)
        return {"at": format_position(message.tick, layout.song_grid), "item": item, **({} if isinstance(item, dict) or message.origin is None else {"track": names[message.origin]})}

    return spot


def _others(finding: _Finding, spot: Callable[[int], dict[str, Any]]) -> dict[str, Any]:
    """The other messages of a finding, by what they are to it."""
    others = [spot(index) for index in finding.about[1:]]
    if not others:
        return {}
    if (name := {"reaches_held_note": "held", "data_entry": "selected_by"}.get(finding.kind)) is not None:
        return {name: others}
    return {"holds" if finding.kind == "overlap" else "by": others[0]}


def _ends(schedule: list[Scheduled]) -> dict[int, int]:
    """The note-off the build sends for each note, by the note's start: where it is written to end, whatever a receiver
    does with either."""
    ends: dict[int, int] = {}
    started: dict[tuple[Any, ...], int] = {}
    for index, message in enumerate(schedule):
        kind = message.data[0] & 0xF0
        if kind not in (0x80, 0x90):
            continue
        note = (message.origin, message.source, message.port, message.data[0] & 0x0F, message.data[1])
        if kind == 0x90 and message.data[2] > 0:
            started[note] = index
        elif note in started:
            ends[started.pop(note)] = index
    return ends


def _written(message: Scheduled) -> tuple[Any, ...]:
    """What a message is written as, one thing: a whole curve (its section, kind, number and place), not each value of it,
    or an entry, of its track or the song."""
    source = message.source
    return message.origin, source[:5] if source and source[0] == "curve" else source


# --- what the messages say ------------------------------------------------------------------------------------------------


def _by_messages(state: dict[str, Any], schedule: list[Scheduled], decided: Sending, ends: dict[int, int]) -> Iterator[_Finding]:
    """The findings of the song's messages, in the order they are sent."""
    yield from _cut(schedule, decided, {name: track["id"] for name, track in instrument_tracks(state)}, ends)
    tracks = {track["id"]: is_drums(state, track["instrument"]) for _, track in instrument_tracks(state)}
    on: dict[tuple[Any, ...], dict[Any, int]] = {}  # the notes held, by port, channel and key: the start of each, by its source
    system, sent = GS, False  # what the messages so far leave the synthesizer in, and whether there were any
    for index, message in enumerate(schedule):
        if message.delivery is None:
            if message.undelivered:
                yield _Finding("undelivered", [index], {"why": message.undelivered})
            continue
        status, *data = message.delivery
        if status == 0xFF:
            continue
        if status == 0xF0:
            data = data[:-1]
            if (now := reset_system(data)) is not None:
                if sent or message.tick > 0:
                    yield _Finding("reset", [index], {"system": now})
                system = now
            elif system == GM and _of_a_format(data):
                yield _Finding("not_taken", [index], {"message": "GS or XG system exclusive"}, _written(message))
            sent = True
            yield from _framed(index, data)
            continue
        sent = True
        kind, channel = status & 0xF0, status & 0x0F
        if kind in (0x80, 0x90):
            held = on.setdefault((message.port, channel, data[0]), {})
            source = (message.origin, message.source)
            if kind == 0x80 or data[1] == 0:
                held.pop(source, None)
                continue
            for other in held.values():
                yield _Finding("overlap", [index, other])
            held[source] = index
            drums = tracks.get(message.origin)
            if system == GM and drums is not None and drums != (channel == DRUM_CHANNEL):
                yield _Finding("drum_channel", [index], {"channel": channel + 1, "plays": "a drum kit's keys as an instrument" if drums else "an instrument's notes as drums"},
                               (message.origin, message.port, channel))
        elif kind == 0xB0 and (what := _not_taken(system, data[0], data[1])) is not None:
            yield _Finding("not_taken", [index], {"message": what}, (*_written(message), what))


def _not_taken(system: str, controller: int, value: int) -> str | None:
    """What a controller message says that the system in force does not take: a bank in General MIDI 1 (bank 0 is what it
    plays anyway), a non-registered parameter in both."""
    if system == GM and controller in (0, 32) and value:
        return "bank select"
    return "non-registered parameter" if system in (GM, GM2) and controller in (98, 99) and value != 127 else None


def _of_a_format(data: list[int]) -> bool:
    """Whether system exclusive bytes are a GS or XG message."""
    return len(data) > 3 and (data[0] == 0x41 and data[2] == 0x42 or data[0] == 0x43 and data[2] == 0x4C)


def _framed(index: int, data: list[int]) -> Iterator[_Finding]:
    """What is wrong with a GS data set or data request as its bytes are framed."""
    frame = gs_frame(data)
    if frame is None:
        return
    _, body, checksum = frame
    if checksum != gs_checksum(body):
        yield _Finding("bad_checksum", [index], {"checksum": f"{checksum:02X}", "bytes_make": f"{gs_checksum(body):02X}"})
    if gs_part_unknown(body):
        yield _Finding("unknown_part_address", [index], {"address": " ".join(f"{byte:02X}" for byte in body[:3])})


def _cut(schedule: list[Scheduled], decided: Sending, ids: dict[str, int], ends: dict[int, int]) -> Iterator[_Finding]:
    """The notes written past the song's end."""
    cut = {(ids[name], ("note", one.section.id, one.note.index)): one.written.duration - one.note.duration
           for name, sent in decided.tracks.items() for one in sent.placed if one.written.duration > one.note.duration}
    for index, message in enumerate(schedule if cut else []):
        if index in ends and (ticks := cut.get((message.origin, message.source))) is not None:
            yield _Finding("cut_at_song_end", [index], {"ticks_cut": ticks}, when=ends[index])


# --- what the synthesizer decided -----------------------------------------------------------------------------------------


def _by_engine(state: dict[str, Any], schedule: list[Scheduled], told: Rows, lost: tuple[dict[str, Any], ...], ends: dict[int, int]) -> Iterator[_Finding]:
    """The findings of the engine's run (``held.mjs`` readCheck), one for each of its rows, on the part each names; of the
    ends, those that come before the note is written to end."""
    for row in told["soundfont"]:
        yield _Finding("soundfont", [row["index"]], {key: value for key, value in row.items() if key != "index"})
    for row in told["silent"]:
        yield _Finding("silent", [row["note"], *([row["by"]] if row["by"] != row["note"] else [])], _silent(row, lost), use=row.get("use"), when=row["by"])
    for row in told["ended"]:
        if row["note"] in ends and schedule[row["by"]].tick < schedule[ends[row["note"]]].tick:
            yield _Finding("ended_early", [row["note"], row["by"]], {"why": row["why"], **_part(row), **({"layers": row["layers"]} if "layers" in row else {})}, when=row["by"])
    sections = _Sections(state)
    for row in told["reached"]:
        by, note = schedule[row["by"]], schedule[row["note"]]
        if sections.of(by) != sections.of(note):  # a value the note's own section still sends at its end is none
            yield _Finding("reaches_held_note", [row["by"], row["note"]], _part(row), (*_written(by), row["part"]))
    for row in told["no_key"]:
        yield _Finding("no_key_held", [row["by"]], _part(row), (*_written(schedule[row["by"]]), row["part"]))
    for row in told["entered"]:
        number = row["number"]
        says = {"parameter": None if number is None else f"{'RPN' if row['registered'] else 'NRPN'} {number >> 7}/{number & 127}",
                **({"step": True} if row["step"] else {}), "changed": row["changed"], **_part(row)}
        yield _Finding("data_entry", [row["by"], *dict.fromkeys(row["selected"])], says, (*_written(schedule[row["by"]]), *says.items()))


def _part(row: dict[str, Any]) -> dict[str, Any]:
    """The part a row is of, from 0 as the performed read counts them; none where no part receives the message."""
    return {} if row["part"] < 0 else {"part": row["part"]}


def _silent(row: dict[str, Any], lost: tuple[dict[str, Any], ...]) -> dict[str, Any]:
    """Why a note started no voice on a part: with what its zones were looked up, where they were; whose sound cannot be
    played, where that is why; and which parts received the note, where others than this one did."""
    looked = {name: row[name] for name in ("preset", "key", "velocity", "source_key") if row.get(name) is not None}
    return {
        "why": row["why"], **_part(row), **({"received_by": row["received"]} if len(row["received"]) > 1 else {}), **({"looked_up": looked} if "key" in looked else {}),
        **({"sound_of": lost[row["use"]]["track"]} if row.get("use") is not None else {}),
    }


class _Sections:
    """The section a note, curve or entry is written in, by its id; None for a setting of the start."""

    def __init__(self, state: dict[str, Any]) -> None:
        self._owners: dict[Any, dict[str, Any]] = {None: state["song"], **{track["id"]: track for _, track in instrument_tracks(state)}}

    def of(self, message: Scheduled) -> Any:
        kind, *rest = message.source or (None,)
        if kind in ("note", "curve"):
            return rest[0]
        entries = self._owners[message.origin].get(kind) if isinstance(kind, str) and rest and isinstance(rest[0], int) else None
        return entries[rest[0]]["section"] if entries else None
