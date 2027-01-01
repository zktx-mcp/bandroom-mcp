"""Write rules: validate an event against the current state and normalize it.

This is the only place that decides who may write what. MCP tools and the web
API call into the store, which calls :func:`prepare` before recording anything.
A rejected event is never recorded. The rule of a change to the song's structure
is in ``core.structure``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, NamedTuple

from bandroom.core.destinations import FIRST_PORT, Destination, free_destination, routed, setup_destinations
from bandroom.core.expression import EXPRESSION_FIELDS, written as expression_written
from bandroom.core.fields import UNSET_LISTS, bpm_value, given_name, key_value, metronome, one_of, require_role, taken_back, text_value, unset_names
from bandroom.core.inputs import checked_track_ids, find_name, require_kind, require_new_track_name, require_owner, track_of
from bandroom.core.layout import ADDRESS_FIELDS, Layout, beat_and_tick, clip_label, curve_events, entry_identity, is_closing, song_layout, stored_address
from bandroom.core.lyrics import LYRICS_FIELDS, vocal_named, vocal_setting, written as lyrics_written
from bandroom.core.midi_edit import midi_patched, passing
from bandroom.core.midi_items import Named
from bandroom.core.sound_settings import bend_range, changed_effect, changed_settings, exclusive_entry, group_changes, shown_entry, song_synthesizer, tuning
from bandroom.core.sounds import is_soundfont_name
from bandroom.core.state import (
    ANNOTATION_EVENTS, TRACK_LOCKS_SET, ANNOTATION_KEYS, WORK_LOCK_SET, work_locked, CLIPS_WRITTEN, EFFECTS_SET, EVENT_TYPES, EXPRESSION_WRITTEN, INSTRUMENT, KEPT_SILENT, LIBRARY_ADDED, LYRICS_WRITTEN, MIDI_IMPORTED, MIDI_PATCHED, MIX_SET,
    INSTRUMENT_AT_START, PATCH_FIELDS, PATCH_NUMBERS, PLACED_ROUTES, PLACED_TAKES, PROJECT_CREATED, SETUP_CHANNELS, SONG_ALWAYS_SET, SONG_INFO_SET, SONG_PLACED, SONG_TAKES, SONG_UNSETTABLE,
    SPECIAL_AUTHORS, STRUCTURE_SET, TRACK_CREATED, TRACK_DELETED, TRACK_DESTINATION, TRACK_END, TRACK_GROUPS, TRACK_NAMES_HELD, TRACK_PLACED, TRACK_TAKES, TRACK_UNSETTABLE,
    TRACK_UPDATED, TUNING_SETTINGS, VOCAL, VOCAL_SETTINGS, add_to_library, agents, apply_event, clone, instrument_tracks, is_drums, is_vocal, latest_version,
    library_body, library_ref, main_agent, next_revision, require_project, resolve_ref, role_of, track_names_by_id,
)
from bandroom.core.structure import compiled_clip, structure_set
from bandroom.core.tags import PREPARERS as TAG_PREPARERS
from bandroom.core.tool_input import check_argument_names, refuse_unknown, unknown_names
from bandroom.core.views import NotPlayed, carried, lines
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, MAX_BEND_RANGE, bend_range_of, curve_identity, curve_shape
from bandroom.dsl.clip_fields import BENDS, CURVE_FIELDS, CURVES, ROUTE_FIELDS, point_position, written_bends, written_route
from bandroom.dsl.compile import curve_at, join_points, part_at, part_of, shaped
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import ROUTE_NUMBERS, format_position, parse_pitch, parse_route, parse_tick_order, parse_time_sig
from bandroom.errors import BandroomError, require, require_whole
from bandroom.export.automation import TEXT_KINDS
from bandroom.export.effects import EFFECTS, NO_PART, targeted
from bandroom.export.exclusive_entries import SONG_ENTRIES, TRACK_ENTRIES
from bandroom.export.messages import CHANNEL_DATA, file_message
from bandroom.export.mix import MIX_LEVELS
from bandroom.export.smf import bends_beyond, end_owner, newly_past_end, sending, unmet_ends
from bandroom.jsonutil import canonical_json, is_whole, whole_range
from bandroom.midi.arrange import arrange
from bandroom.midi.numbers import (
    BANK_SELECT, BANK_SELECT_LSB, BYTE_MAX, CENTER_7_BIT, CENTER_14_BIT, CHANNELS, DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_ENTRY, DATA_ENTRY_LSB, MODE_CONTROLLERS, SELECTING,
)

LIBRARY_KINDS = ("instrument", "groove", "rhythm", "voicing", "bassline", "motif", "progression", "agent")
INVOKE_METHODS = ("direct", "computer_use", "manual")
AGENT_ROLES = ("main", "player")
_ITEM_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)*$")


@dataclass(frozen=True)
class Prepared:
    target: str | None
    payload: dict[str, Any]  # as recorded
    recorded: str  # the payload as the log holds it: including any names reported from the resulting state
    after: dict[str, Any]  # the state once the event is applied, as the next revision
    reached: Callable[[tuple[Any, ...]], bool] | None  # which kept things the call reached (``Reach``), from what it gave


def prepare(state: dict[str, Any], author: str, type_: str, payload: dict[str, Any]) -> Prepared:
    """Check an event against the state and give it as it is recorded, with the state it makes; or raise BandroomError."""
    if type_ not in EVENT_TYPES:
        raise BandroomError("UNKNOWN_EVENT", f"Unknown event type {type_!r}", hint=f"Known types: {', '.join(EVENT_TYPES)}.")
    if not isinstance(payload, dict):
        raise BandroomError("BAD_PAYLOAD", "Event payload must be an object")
    if type_ != PROJECT_CREATED:
        require_project(state)
    if role_of(state, author) is None and type_ != PROJECT_CREATED:
        raise BandroomError(
            "UNKNOWN_AGENT",
            f"Unknown author {author!r}",
            hint=f"Known agents: {', '.join([*SPECIAL_AUTHORS, *agents(state)])}.",
        )
    if type_ != WORK_LOCK_SET and type_ not in ANNOTATION_EVENTS:
        require_unlocked(state)
    revision = next_revision(state)  # the revision the event gets, which a preparer may record
    target, normalized, *handed = _PREPARERS[type_](state, revision, author, payload)
    # applied as the log holds it, and read once more for the caller: the state shares no object with anyone
    recorded = canonical_json(normalized)
    normalized = json.loads(recorded)
    deleted = handed.pop() if type_ == MIDI_PATCHED else []
    within: Reach | None = handed[0] if handed else None  # what the call reached (``Reach``)
    after = clone(state)
    apply_event(after, revision, author, type_, json.loads(recorded))
    if type_ in _CHANGES_SONG and _song_content(after) == _song_content(state):
        # the hint reads what the song keeps, so it is made only for the refusal
        raise BandroomError("NO_CHANGE", "This would change nothing in the song", hint=_unchanged_hint(state, within))
    if type_ in _CHANGES_SONG or type_ == TRACK_CREATED:
        _check_targets(after)  # before anything reads what the conductor track sends, which has the number of each target
    if type_ in (CLIPS_WRITTEN, TRACK_CREATED, TRACK_UPDATED):
        _check_bends(state, after, normalized)
    if type_ in (CLIPS_WRITTEN, TRACK_CREATED, TRACK_UPDATED, SONG_INFO_SET):
        _check_end(state, after, normalized)
    if type_ == MIDI_PATCHED:
        for part in _patched_parts(normalized):
            _check_bends(state, after, part)
            _check_end(state, after, part)
        # Like the counts, the names are for the reply only. They depend on the state after every edit.
        if deleted and (moves := passing(after, deleted)):
            normalized["passing"] = moves
            recorded = canonical_json(normalized)
    return Prepared(target, normalized, recorded, after, within)


def _check_targets(after: dict[str, Any]) -> None:
    """Every track an effect plays on can be named in the effect's message: XG gives the part one number, which the
    engine takes over all its parts, whichever port the message goes to, and the last number (``NO_PART``) means no part
    at all. A write that would put such a track there or past it is refused, whichever way it does (another port the
    file sends to moves the parts of those above it): nothing sends the effect elsewhere."""
    named = targeted(after.get("effects"))
    for entry in after["song"].get("system_exclusive", []):
        named = {**targeted(entry.get("effects")), **named}
    if not named:
        return
    names, parts = track_names_by_id(after), sending(after).own_parts
    for id_, effect in named.items():
        if (part := parts.get(id_, 0)) >= NO_PART:
            raise BandroomError("PART_OUT_OF_REACH", f"{effect} plays on {names[id_]}, whose channel would be part {part} of the studio's synthesizer, counted from 0, and the effect's message "
                                f"names parts 0-{NO_PART - 1}: {NO_PART} stands for none",
                                where=effect, hint="Nothing was written. Parts are counted 16 to a port, first over the ports the MIDI file sends to, lowest first: give the track a channel with fewer parts before it, "
                                "or take the effect off it first.")


def _unchanged_hint(state: dict[str, Any], within: Callable[[tuple[Any, ...]], bool] | None) -> str:
    """The hint of a write that changes nothing. A whole list, chart or clip written keeps in place some of what it
    holds that does not play, so a write that leaves those things out can change nothing while they still shape what
    plays: the hint names the kept things the write reached (``within``: the lists, charts and clips the call gives,
    of whose they are) that such a write keeps, by each write's own rule (``views.carried``), whatever the reason they
    do not play, and how they can be taken away: ``unset`` takes a whole list, chart or automation field, but no
    clip's notes (``_unsettable``). Things kept for another reason (a section out of the song, a transposition out of
    range) are replaced by such a write, or refused, and are not named."""
    hint = "The song already is this way; get_state shows it. Nothing was recorded."
    if within is None:
        return hint
    kept = carried(state, song_layout(state), within)
    if not kept:
        return hint
    named = lines(kept)
    shown = "; ".join(named[:3]) + ("; and more in get_state" if len(named) > 3 else "")
    hint += f" This write keeps, where they are, things it holds that do not play, which can still shape what plays ({shown})."
    if any(_unsettable(item) for item in kept):
        hint += " unset takes a kept list, chart or automation field away whole."
    if not all(_unsettable(item) for item in kept):
        hint += " Kept notes are edited in the clip once the section plays their place again; unset takes no notes."
    return hint


def _unsettable(item: NotPlayed) -> bool:
    """Whether ``unset`` takes a kept thing away with its whole list, chart or field: anything but a clip's note, as a
    clip unsets only its curves (``CLIP_UNSETTABLE``; a kept clip part's key ends with what it is, field first)."""
    return item.key[0] != "clip" or item.key[-1][0] in CLIP_UNSETTABLE


# Which kept things (by ``NotPlayed.key``) a write reached: the parts of the song's and its tracks' lists and clips it
# gives, as the preparer that resolved what the call names hands it on (a third value; a write that gives no such list
# hands on none).
Reach = Callable[[tuple[Any, ...]], bool]


# Events that change what the song is; one that leaves it as it was is refused rather than recorded.
_CHANGES_SONG = (CLIPS_WRITTEN, LYRICS_WRITTEN, EXPRESSION_WRITTEN, MIX_SET, STRUCTURE_SET, SONG_INFO_SET, EFFECTS_SET, TRACK_UPDATED, MIDI_PATCHED, MIDI_IMPORTED)


def _song_content(state: dict[str, Any]) -> dict[str, Any]:
    """The song without the record of who wrote what when: what a change must alter to count as one."""
    clips = {
        track: {section: {k: v for k, v in entry.items() if k not in ("author", "revision")} for section, entry in sections.items()}
        for track, sections in state["clips"].items()
    }
    return {**{k: v for k, v in state.items() if k not in ("revision", "clips", *ANNOTATION_KEYS)}, "clips": clips}


def _string(payload: dict[str, Any], key: str, *, where: str, required: bool = True, default: str = "") -> str:
    value = payload.get(key, None)
    if value is None:
        require(not required, "BAD_PAYLOAD", f"'{key}' is required", where=where)
        return default
    require(isinstance(value, str), "BAD_PAYLOAD", f"'{key}' must be a string", where=where)
    return value


# --- project_created ------------------------------------------------------


def _project_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    require(state["song"] is None, "PROJECT_EXISTS", "The project already exists")
    require(author in SPECIAL_AUTHORS, "FORBIDDEN", "Only a person or the system creates a project")
    title = _title(p)
    key = key_value(_string(p, "key", where="key"), "key")
    bpm = bpm_value(p.get("bpm"), "bpm")
    ts = parse_time_sig(_string(p, "time_sig", where="time_sig"), where="time_sig")
    template = p.get("template")
    require(template is None or isinstance(template, str), "BAD_PAYLOAD", "template must be a string or null", where="template")
    return None, {"title": title, "key": key, "bpm": bpm, "time_sig": str(ts), "template": template}


# --- song_info_set -------------------------------------------------------------

SONG_INFO_FIELDS = (*SONG_ALWAYS_SET, *SONG_UNSETTABLE, *SONG_PLACED, "unset")
# Channel mode messages a track may send (CC120-127).
MODE_MESSAGES = tuple(MODE_CONTROLLERS)
# Controllers one entry of a track's ``channel_messages`` may send: those no curve and no mode message sends.
CHANNEL_CONTROLLERS = tuple(sorted(SELECTING))
SMPTE_RATES = (24, 25, 29.97, 30)  # frames per second an SMPTE offset may count in
SEQUENCE_NUMBERS = (0, 65535)  # the lowest and highest sequence number: the SMF meta event FF 00 carries it in two bytes


def _song_info_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any], Reach]:
    """Change song information and its starting values. It reaches the entries of the whole lists it gives."""
    check_argument_names("Song info", p, SONG_INFO_FIELDS)
    require_role(state, author, ("human",), "change song information")
    lists = set(p) & set(SONG_PLACED)
    song = state["song"]
    out: dict[str, Any] = {}
    if p.get("title") is not None:
        out["title"] = _title(p)
    if p.get("key") is not None:
        out["key"] = key_value(p["key"], "key")
    if p.get("time_sig") is not None:
        out["time_sig"] = str(parse_time_sig(_string(p, "time_sig", where="time_sig"), where="time_sig"))
    if p.get("bpm") is not None:
        out["bpm"] = bpm_value(p["bpm"], "bpm")
    if p.get("copyright") is not None:
        out["copyright"] = text_value(p["copyright"], "copyright")
    if p.get("sequence_number") is not None:
        number = p["sequence_number"]
        require_whole(number, *SEQUENCE_NUMBERS, "BAD_META", "sequence_number", where="sequence_number")
        out["sequence_number"] = number
    if p.get("smpte_offset") is not None:
        out["smpte_offset"] = _smpte_offset(p["smpte_offset"])
    if p.get("metronome") is not None:
        out["metronome"] = metronome(p["metronome"], where="metronome")
    unset = _unsets_held(p, song, (*SONG_UNSETTABLE, *SONG_PLACED))
    layout = song_layout(state)
    if p.get(TRACK_END) is not None:
        out[TRACK_END] = _track_end(layout, p[TRACK_END], song.get(TRACK_END))
    p = _sent_back(state, layout, song, p, SONG_PLACED)
    out.update(_song_lists(state, layout, p))
    out = _written_whole(layout, song, out, SONG_PLACED)
    if p.get("synthesizer") is not None and (changed := song_synthesizer(song, p["synthesizer"])):
        out["synthesizer"] = changed
    if unset:
        out["unset"] = unset
    return "song_info", out, lambda key: key[0] == "song" and key[1] in lists


def _unsets_held(p: dict[str, Any], owner: dict[str, Any], names: tuple[str, ...]) -> list[str]:
    """The fields `unset` names (any of ``names``) that ``owner`` (the song or a track) has: those it takes away."""
    return [name for name in unset_names(p.get("unset"), names, code="BAD_PAYLOAD", given=p, hint=UNSET_LISTS) if name in owner]


def _written_whole(layout: Layout, owner: dict[str, Any], written: dict[str, Any], placed: tuple[str, ...]) -> dict[str, Any]:
    """What a write gives the song or a track (``owner``): its whole positioned lists (``placed``) joined by what the
    owner keeps but does not play (``_with_not_played``), and without what leaves the owner as it is."""
    out = {**written, **_with_not_played(layout, owner, {k: v for k, v in written.items() if k in placed})}
    return {k: v for k, v in out.items() if owner.get(k, [] if k in placed else None) != v}


def _smpte_offset(value: Any) -> dict[str, Any]:
    """Where the song starts on an SMPTE clock: frame rate, then hours, minutes, seconds, frames and hundredths of a frame."""
    keys = ("frame_rate", "hours", "minutes", "seconds", "frames", "fractional_frames")
    require(isinstance(value, dict) and not unknown_names(value, keys), "BAD_META", f"'smpte_offset' takes {', '.join(keys)}", where="smpte_offset",
             hint='For example {"frame_rate": 30, "hours": 1}; the others default to 0.')
    rate = value.get("frame_rate")
    require(rate in SMPTE_RATES and not isinstance(rate, bool), "BAD_META", f"'frame_rate' must be one of {', '.join(map(str, SMPTE_RATES))}", where="smpte_offset.frame_rate")
    out: dict[str, Any] = {"frame_rate": rate}
    for key, top in (("hours", 23), ("minutes", 59), ("seconds", 59), ("frames", -int(-rate // 1) - 1), ("fractional_frames", 99)):
        number = value.get(key, 0)
        require_whole(number, 0, top, "BAD_META", f"smpte_offset.{key}", where=f"smpte_offset.{key}")
        out[key] = number
    return out


def _timed_texts(layout: Layout, value: Any, field: str, takes: tuple[str, ...]) -> list[dict[str, Any]]:
    """Markers, cue points or texts placed in the sections: [{section, bar, beat?, tick?, text}]; a track's texts, whose
    list takes a ``kind`` (``takes``), may each say what meta event it is (``TEXT_KINDS``)."""
    out = []
    for where, item, at in _positioned(layout, value, field, code="BAD_META", takes=takes):
        kind = item.get("kind")
        require(kind is None or one_of(kind, TEXT_KINDS), "BAD_META", f"Unknown kind of text {kind!r}", where=f"{where}.kind", hint=f"Use one of: {', '.join(TEXT_KINDS)}. Left out, it is a text.")
        out.append({**at, "text": text_value(item.get("text"), f"{where}.text"), **({"kind": kind} if kind not in (None, "text") else {})})
    return out


def _placed_events(state: dict[str, Any], layout: Layout, p: dict[str, Any], *, takes: tuple[str, ...], drums: bool) -> dict[str, list[dict[str, Any]]]:
    """The song's or a track's system exclusive and sequencer-specific events and channel prefixes, where given.
    ``takes``: what an entry of the owner's list may be; ``drums``: whether the owner is a drum track."""
    out = {}
    if p.get("system_exclusive") is not None:
        out["system_exclusive"] = _system_exclusive(state, layout, p["system_exclusive"], takes=takes, drums=drums)
    if p.get("sequencer_specific") is not None:
        out["sequencer_specific"] = _sequencer_specific(layout, p["sequencer_specific"])
    if p.get("file_events") is not None:
        out["file_events"] = _file_events(layout, p["file_events"], song=takes is SONG_ENTRIES)
    if p.get("channel_prefixes") is not None:
        out["channel_prefixes"] = _channel_prefixes(layout, p["channel_prefixes"])
    return out


def _file_events(layout: Layout, value: Any, *, song: bool) -> list[dict[str, Any]]:
    """The file events that do not fit a whole message, paired note or named meta field."""
    out = []
    for where, item, at in _positioned(layout, value, "file_events", code="BAD_MIDI", takes=PLACED_TAKES["file_events"],
                                        routes=("port",) if song else TRACK_DESTINATION):
        kinds = [key for key in ("meta", "packet", "note_on", "note_off", "controller", "channel_message") if key in item]
        require(len(kinds) == 1, "BAD_MIDI", "Give one meta event, packet or note endpoint.", where=where)
        kind, = kinds
        fields = {"controller": ("value",), "note_on": ("velocity",), "note_off": ("velocity",)}
        allowed = (kind, *fields.get(kind, ("data",)))
        require(all(field in allowed or field not in item for field in PLACED_TAKES["file_events"]),
                "BAD_MIDI", f"A {kind} entry takes {', '.join(allowed)}.", where=where)
        if kind == "channel_message":
            data = item.get("data")
            require(not song and item[kind] in tuple(CHANNEL_DATA) and isinstance(data, list) and all(is_whole(n) for n in data),
                    "BAD_MIDI", "Give the channel message and its numeric data.", where=where)
            try:
                file_message(item, 0)
            except (TypeError, ValueError) as exc:
                raise BandroomError("BAD_MIDI", "Invalid channel message values.", where=where) from exc
            out.append({**at, kind: item[kind], "data": data})
            continue
        if kind == "controller":
            require(not song, "BAD_MIDI", "Channel messages belong to instrument tracks.", where=where)
            for field in (kind, "value"):
                require_whole(item.get(field), 0, DATA_BYTE_MAX, "BAD_MIDI", field, where=where)
            out.append({**at, kind: item[kind], "value": item["value"]})
            continue
        if kind in ("note_on", "note_off"):
            require(not song and "data" not in item, "BAD_MIDI", "Note endpoints belong to instrument tracks.", where=where)
            require_whole(item[kind], 0, DATA_BYTE_MAX, "BAD_MIDI", kind, where=where)
            require_whole(item.get("velocity"), int(kind == "note_on"), DATA_BYTE_MAX, "BAD_MIDI", "velocity", where=where)
            out.append({**at, kind: item[kind], "velocity": item["velocity"]})
            continue
        data = item.get("data")
        require("channel" not in at and "velocity" not in item and isinstance(data, list) and all(is_whole(b, 0, BYTE_MAX) for b in data),
                "BAD_MIDI", "Give the file event data as bytes.", where=where)
        if kind == "meta":
            require(is_whole(item[kind], 0, DATA_BYTE_MAX) and item[kind] != 0x2F, "BAD_MIDI", "Give a meta type other than End of Track.", where=where)
        else:
            require(item[kind] in ("start", "continue", "escape"), "BAD_MIDI", "A packet starts or continues a message, or escapes bytes.", where=where)
        out.append({**at, kind: item[kind], "data": data})
    return out


def _system_exclusive(state: dict[str, Any], layout: Layout, value: Any, *, takes: tuple[str, ...], drums: bool) -> list[dict[str, Any]]:
    """System exclusive messages placed in the sections: [{section, bar, beat?, tick?, port?, ...}] with what each sends,
    by name or as the bytes between F0 and F7 (each 0-127), sent as given (``exclusive_entry``). Only a track's
    ``settings`` are a channel's; every other one goes to a port as a whole.

    MIDI and SMF let a file carry any system exclusive anywhere, reset messages included, so none is refused for
    where it sits; the guide says what one does to what was sent before it."""
    out = []
    for where, item, at in _positioned(layout, value, "system_exclusive", code="BAD_SYSTEM_EXCLUSIVE", takes=tuple(dict.fromkeys((*takes, *SONG_ENTRIES, *TRACK_ENTRIES))), routes=PLACED_ROUTES["system_exclusive"]):
        require("channel" not in at or "settings" in item, "BAD_SYSTEM_EXCLUSIVE", "Only settings go to a channel; other system exclusive goes to a port", where=f"{where}.channel",
                hint="Leave channel out. Bytes name the part they reach themselves.")
        out.append({**at, **exclusive_entry(state, item, where, takes=takes, drums=drums, sent=_exclusive_bytes)})
    return out


def _channel_prefixes(layout: Layout, value: Any) -> list[dict[str, Any]]:
    """Channel prefixes (FF 20) placed in the sections: [{section, bar, ..., channel, port?}], the channel, counted from 1,
    that the texts and other events without one that follow in the same track are about, and the port it is of where it
    names one (a track's own otherwise, port 1 for the song)."""
    out = []
    for where, item, at in _positioned(layout, value, "channel_prefixes", code="BAD_META", takes=PLACED_TAKES["channel_prefixes"], routes=PLACED_ROUTES["channel_prefixes"]):
        require_whole(item.get("channel"), *ROUTE_NUMBERS["channel"], "BAD_META", f"{where}.channel", where=f"{where}.channel", hint="Channels are counted from 1.")
        out.append({**at, "channel": item["channel"]})
    return out


def _exclusive_bytes(value: Any, where: str) -> list[int]:
    return _bytes(value, DATA_BYTE_MIN, DATA_BYTE_MAX, where, "BAD_SYSTEM_EXCLUSIVE", f"Bytes between F0 and F7 are {DATA_BYTE_MIN}-{DATA_BYTE_MAX}; leave F0 and F7 out.")


def _sequencer_specific(layout: Layout, value: Any) -> list[dict[str, Any]]:
    """Sequencer-specific meta events (FF 7F) placed in the sections: [{section, bar, ..., data}], the bytes after the
    length (each 0-255, a manufacturer ID first), sent as given."""
    return [
        {**at, "data": _bytes(item.get("data"), 0, BYTE_MAX, f"{where}.data", "BAD_META", f"Give the bytes after the length, the manufacturer ID first, each 0-{BYTE_MAX}.")}
        for where, item, at in _positioned(layout, value, "sequencer_specific", code="BAD_META", takes=PLACED_TAKES["sequencer_specific"])
    ]


def _bytes(value: Any, low: int, top: int, where: str, code: str, hint: str) -> list[int]:
    """Bytes of a message kept as given, each ``low``-``top``, a whole manufacturer ID first: one byte, or three when
    the first is 0 (SMF 1.0, sequencer-specific meta event; MIDI 1.0 for system exclusive)."""
    require(
        isinstance(value, list) and len(value) >= (3 if value and value[0] == 0 else 1) and all(is_whole(b, low, top) for b in value),
        code,
        f"{where} must be a list of bytes, each {whole_range(low, top)}, a whole manufacturer ID first (three bytes when the first is 0)",
        where=where,
        hint=hint,
    )
    return value


# --- what the song and its tracks place in the sections ------------------------


def _positioned(layout: Layout, value: Any, field: str, *, code: str, takes: tuple[str, ...], routes: tuple[str, ...] = ()) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """A list of things placed in the sections, each {section, bar, beat?, tick?, tick_order?, ...}, in any order: each
    item's path, input and address as it is stored, with its ``tick_order`` where that is not the one of leaving it out,
    and the port and channel it names (``routes``: which of them it may), kept only where it names them."""
    example = f'{{"section": "{next(iter(layout.by_name), "Verse")}", "bar": 1, "{takes[0]}": ...}}'
    require(isinstance(value, list), code, f"'{field}' must be a list", where=field, hint=f"For example [{example}]; an empty list removes them.")
    require(layout.total_bars > 0 or not value, "NO_STRUCTURE", f"'{field}' needs the song's structure", where=field, hint="Nothing was written. set_structure writes the song's sections.")
    fields = (*ADDRESS_FIELDS, "tick_order", *routes, *takes)
    out: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for i, item in enumerate(value):
        if item is SENT_BACK:
            continue
        where = f"{field}[{i}]"
        require(not (isinstance(item, dict) and KEPT_SILENT in item), code, "This is no entry the song keeps silent", where=f"{where}.{KEPT_SILENT}",
                hint=f"{KEPT_SILENT} marks an entry a rebar left without a place; sent back exactly as read, it stays so. Leave {KEPT_SILENT} out to write the entry to play.")
        extra = unknown_names(item, fields) if isinstance(item, dict) else []
        require(
            isinstance(item, dict) and not extra,
            code,
            f"Each entry of '{field}' takes {', '.join(fields)}" + (f", not {', '.join(map(repr, extra))}" if extra else ""),
            where=where,
            hint=f"For example {example}.",
        )
        at = _address(layout, item, where=where, code=code, closing=field == "file_events")
        if order := parse_tick_order(item.get("tick_order"), code=code, where=f"{where}.tick_order"):
            at["tick_order"] = order
        if routes:
            parse_route(item, code=code, where=where)
            at.update({name: item[name] for name in routes if name in item})
        out.append((where, item, at))
    return out


def _with_not_played(layout: Layout, owner: dict[str, Any], written: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """Whole lists of things placed in the sections, written for the song or a track (``owner``), as they will be kept: in
    the order the song plays them, those of one place in the order given.

    A written list replaces what the owner has where the song plays as this call leaves it. What it keeps but does not
    play (``Layout.not_played``) was out of the write's reach, so it stays until the song has that place again or the
    list is taken away whole.
    """
    return {field: layout.in_order([*entries, *(item for item in owner.get(field, []) if layout.not_played(item, closing=field == "file_events"))]) for field, entries in written.items()}


def _sent_back(state: dict[str, Any], layout: Layout, owner: dict[str, Any], given: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    """What a call gives, its whole lists ``fields`` without the entries that are, as they stand, what the song or a track
    (``owner``) keeps but does not play (``fields.taken_back``): a list sent back as read keeps them, as
    ``_with_not_played`` does. The rest are checked as newly written entries."""
    out = dict(given)
    names = track_names_by_id(state)
    for field in fields:
        kept = [shown_entry(item, names, layout.names) for item in owner.get(field) or [] if layout.not_played(item, closing=field == "file_events")]
        if kept and isinstance(given.get(field), list):
            sent = taken_back([_as_shown(layout, item) for item in given[field]], [entry_identity(item) for item in kept])
            # each entry stays at the place it was given, so a refusal names it by its index in the call
            out[field] = [SENT_BACK if back else item for item, back in zip(given[field], sent)]
    return out


def _as_shown(layout: Layout, item: Any) -> str:
    """What an entry given is, its section by the name the song keeps."""
    return entry_identity({**item, "section": find_name(layout.grids, item.get("section")) or item.get("section")} if isinstance(item, dict) else item)


class _SentBack:
    """An entry of a written list that is a kept one sent back as read (``_sent_back``): in its place, not checked."""

    def __repr__(self) -> str:
        return "SENT_BACK"


SENT_BACK = _SentBack()


def _address(layout: Layout, item: dict[str, Any], *, where: str, code: str, closing: bool = False) -> dict[str, Any]:
    """The address of an entry as it is stored: a place its section plays. ``closing``: its end is one too, the start of
    the bar after its last."""
    name = layout.section(item.get("section"), where=f"{where}.section")
    section = layout.by_name[name]
    bar, (beat, tick) = item.get("bar"), beat_and_tick(item)
    if closing and is_whole(bar) and is_closing(item, section.bars):
        for part, value in (("beat", beat), ("tick", tick)):  # equal to the bar's start, which true and false are too
            require(is_whole(value), code, f"{where}.{part} must be a whole number, got {value!r}", where=f"{where}.{part}", hint="Leave it out at a section's end.")
    else:
        require_whole(bar, 1, section.bars, code, f"{where}.bar", where=f"{where}.bar",
                      hint=f"Bars are counted in the section: {name} plays {section.bars}." + (f" Its end is bar {section.bars + 1}, beat 1." if closing else ""))
        time_sig = section.grid.time_sig(bar)
        # which beats and ticks the bar has is its signature's (``TimeSig``); the check names the field and gives the hint
        require_whole(beat, *time_sig.beats, code, f"{where}.beat", where=f"{where}.beat", hint="Leave beat out for the first beat.")
        low, high = time_sig.ticks
        if not isinstance(tick, Fraction):
            require_whole(tick, low, high, code, f"{where}.tick", where=f"{where}.tick",
                          hint=f"tick places it between beats: {low}-{high} ticks after the beat ({time_sig.ticks_per_beat} to a beat here). Leave it out to be on the beat.")
        require(time_sig.holds(beat, tick), code, "The tick falls outside this bar", where=f"{where}.tick")
    return stored_address({"section": section.id, "bar": bar, "beat": beat, "tick": tick})


def _track_end(layout: Layout, value: Any, held: dict[str, Any] | None) -> dict[str, Any]:
    """Where a MIDI track of the file ends (``TRACK_END``), as it is stored; the one held, sent back as read, is itself."""
    example = f'{{"section": "{next(reversed(layout.by_name), "Verse")}", "bar": 9}}'
    require(isinstance(value, dict), "BAD_TRACK_END", f"'{TRACK_END}' must be an object", where=TRACK_END, hint=f"For example {example}; unset takes it away.")
    if held is not None and _as_shown(layout, value) == entry_identity({**held, "section": layout.names[held["section"]]}):
        return held
    refuse_unknown(value, ADDRESS_FIELDS, "BAD_TRACK_END", f"{TRACK_END} fields", where=TRACK_END, hint=f"It takes {', '.join(ADDRESS_FIELDS)}, for example {example}.")
    require(layout.total_bars > 0, "NO_STRUCTURE", f"'{TRACK_END}' needs the song's structure", where=TRACK_END, hint="Nothing was written. set_structure writes the song's sections.")
    return _address(layout, value, where=TRACK_END, code="BAD_TRACK_END", closing=True)


def _check_end(state: dict[str, Any], after: dict[str, Any], given: dict[str, Any]) -> None:
    """No track end newly written comes before the last event of its track, and no event newly written goes past the end
    its track has (``smf.newly_past_end``). An end other changes left unmet (``smf.unmet_ends``) is no reason to refuse a
    write that puts nothing after it: the file ends that track with its last event, and the reads and the build tell of
    it."""
    name = given.get("new_name", given["track"]) if "track" in given else None  # None: the song's conductor track
    owner = end_owner(after, name)
    if TRACK_END in given and owner != name:
        destination = "set_song_info" if owner is None else f"set_track on {owner}"
        raise BandroomError("BAD_TRACK_END", f"This MIDI track shares its end. Use {destination}.", where=TRACK_END)
    if TRACK_END not in (after["song"] if owner is None else after["tracks"][owner]):
        return
    decided = sending(after)
    found = unmet_ends(decided, after).get(owner)
    if found is None:
        return
    whose = "The conductor track" if owner is None else owner
    if TRACK_END in given:
        raise BandroomError("BAD_TRACK_END", f"{whose} cannot end at {found['track_end']} of the song: {found['event']} is at {found['at']}", where=TRACK_END,
                            hint="Nothing was written. A track of a MIDI file ends no earlier than its last event: end it there or later, or take what comes after away first.")
    if found := newly_past_end(decided, after, name, sending(state), state, None if name is None else given["track"]):
        raise BandroomError("BAD_TRACK_END", f"{whose} ends at {found['track_end']} of the song, and {found['event']} would be at {found['at']}, after it", where=found["event"],
                            hint=f"Nothing was written. Move its {TRACK_END} or unset it first ({'set_song_info' if owner is None else 'set_track'}).")


def _title(p: dict[str, Any]) -> str:
    """The song's title, the name of the MIDI file's first track: any text, kept whole."""
    return _string(p, "title", where="title")


def _track_name(p: dict[str, Any], key: str) -> str:
    return given_name(p.get(key), code="BAD_TRACK", what="track", where=key)


# --- library_added --------------------------------------------------------


def _library_added(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    require_role(state, author, ("human", "system"), "add library items")
    item_id = _string(p, "item_id", where="item_id")
    require(
        bool(_ITEM_ID_RE.match(item_id)),
        "BAD_ITEM_ID",
        f"Invalid item id {item_id!r}",
        where="item_id",
        hint="Use dotted names such as gm.cello or ai.main.",
    )
    kind = _string(p, "kind", where="kind")
    require(kind in LIBRARY_KINDS, "BAD_KIND", f"Unknown library kind {kind!r}", where="kind", hint=f"Use one of: {', '.join(LIBRARY_KINDS)}.")
    existing = state["library"].get(item_id)
    if existing is not None:
        require(
            existing["kind"] == kind,
            "LIBRARY_KIND",
            f"{item_id!r} is already a {existing['kind']}",
            where="kind",
            hint="New versions must keep the item's kind; pick another id for a different kind.",
        )
    body = p.get("body")
    require(isinstance(body, dict), "BAD_PAYLOAD", "'body' must be an object", where="body")
    description = _string(p, "description", where="description", required=False)
    _BODY_CHECKS.get(kind, lambda s, i, b: None)(state, item_id, body)
    version = (latest_version(state, item_id) or 0) + 1
    payload = {"item_id": item_id, "kind": kind, "version": version, "body": body, "description": description}
    return library_ref(item_id, version), payload


def check_patch(numbers: dict[str, Any], *, code: str, where: str, hint: str | None = None) -> None:
    """The numbers that choose a sound: program, bank (bank select MSB, CC0) and bank_lsb (CC32), each 0-127, and
    drums (true for a drum kit: a GS kit is chosen by its program alone, an XG or GM2 one by its bank too)."""
    for field in PATCH_NUMBERS:
        if field == "program" or field in numbers:
            value = numbers.get(field)
            require_whole(value, DATA_BYTE_MIN, DATA_BYTE_MAX, code, f"{where}.{field}", where=f"{where}.{field}", hint=hint)
    drums = numbers.get("drums", False)
    require(isinstance(drums, bool), code, "'drums' must be true or false", where=f"{where}.drums", hint=hint)


def _check_instrument(state: dict[str, Any], item_id: str, body: dict[str, Any]) -> None:
    refuse_unknown(body, (*PATCH_FIELDS, "name", "preset", "range", "soundfont", "resource", "general_midi"), "BAD_PAYLOAD", "instrument fields", where="body")
    check_patch(body, code="BAD_PAYLOAD", where="body")
    # whether its soundfont was a General MIDI one when the sound was chosen (``soundfont.general_midi``); left out when not
    require(body.get("general_midi", True) is True, "BAD_PAYLOAD", "Instrument 'general_midi' is true or left out", where="body.general_midi")
    for field in ("name", "preset"):  # the soundfont's own name for the sound: its name here, or kept beside General MIDI's
        require(isinstance(body.get(field, ""), str), "BAD_PAYLOAD", f"Instrument '{field}' must be text", where=f"body.{field}")
    if "soundfont" in body:
        font = body["soundfont"]
        require(
            isinstance(font, str) and is_soundfont_name(font),
            "BAD_PAYLOAD",
            "Instrument 'soundfont' must be a soundfont's path inside resources/, such as 'piano/Grand.sf2'",
            where="body.soundfont",
        )
    if "resource" in body:
        # the soundfont the sound is played from, as it was when chosen: its path and content (``core.tracks``)
        kept = body["resource"]
        require(isinstance(kept, dict) and set(kept) - {"bank_offset"} == {"soundfont", "sha256"}, "BAD_PAYLOAD",
                "Instrument 'resource' must be {soundfont, sha256}", where="body.resource")
        require(isinstance(kept["soundfont"], str) and is_soundfont_name(kept["soundfont"]) and kept["soundfont"] == body.get("soundfont", kept["soundfont"]),
                "BAD_PAYLOAD", "Instrument 'resource.soundfont' must be the path of the soundfont it is played from", where="body.resource.soundfont")
        if "bank_offset" in kept:
            require_whole(kept["bank_offset"], 0, DATA_BYTE_MAX, "BAD_PAYLOAD", "bank_offset", where="body.resource.bank_offset")
        sha = kept["sha256"]
        require(isinstance(sha, str) and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha), "BAD_PAYLOAD",
                "Instrument 'resource.sha256' must be the SHA-256 of the soundfont's content, 64 lowercase hexadecimal digits", where="body.resource.sha256")
    if "range" in body:
        rng = body["range"]
        require(isinstance(rng, list) and len(rng) == 2, "BAD_PAYLOAD", "'range' must be [low, high]", where="body.range")
        low, high = (parse_pitch(v, where="body.range") for v in rng)
        require(low <= high, "BAD_PAYLOAD", "'range' low must not be above high", where="body.range")


def _check_agent(state: dict[str, Any], item_id: str, body: dict[str, Any]) -> None:
    role = body.get("role")
    require(role in AGENT_ROLES, "BAD_PAYLOAD", f"Agent 'role' must be one of {AGENT_ROLES}", where="body.role")
    require(isinstance(body.get("app"), str) and body["app"], "BAD_PAYLOAD", "Agent 'app' is required", where="body.app")
    require(body.get("invoke") in INVOKE_METHODS, "BAD_PAYLOAD", f"Agent 'invoke' must be one of {INVOKE_METHODS}", where="body.invoke")
    aliases = body.get("aliases", [])
    require(
        isinstance(aliases, list) and all(isinstance(a, str) for a in aliases),
        "BAD_PAYLOAD",
        "'aliases' must be a list of strings",
        where="body.aliases",
    )
    current_main = main_agent(state)
    if role == "main":
        require(
            current_main in (None, item_id),
            "MAIN_EXISTS",
            f"{current_main} is already the main agent",
            where="body.role",
        )
    elif current_main == item_id:
        raise BandroomError("MAIN_REQUIRED", "The main agent cannot be demoted", where="body.role")


_BODY_CHECKS = {"instrument": _check_instrument, "agent": _check_agent}


# --- effects_set ----------------------------------------------------------


def _effects_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Set the song's effects. ``unset`` takes an effect back to its default as a whole, before the settings given in
    the same call; null takes one setting back to its default. Only what changes is recorded."""
    require_role(state, author, ("human",), "change the song's effects")
    refuse_unknown(p, (*EFFECTS, "unset"), "BAD_EFFECT", "effects", hint=f"The song has: {', '.join(EFFECTS)}.")
    unset = unset_names(p.get("unset"), EFFECTS, code="BAD_EFFECT", hint="Settings given for an effect in the same call are applied after it returns to its default.")
    current = {effect: settings for effect, settings in (state.get("effects") or {}).items() if effect not in unset}
    out: dict[str, Any] = {}
    taken = sorted(effect for effect in set(unset) if (state.get("effects") or {}).get(effect))
    if taken:
        out["unset"] = taken
    for effect in EFFECTS:
        if p.get(effect) is None:
            continue
        changed = changed_effect(state, effect, p[effect], current.get(effect, {}))
        if changed:
            out[effect] = changed
    return "effects", out


# --- track_created --------------------------------------------------------


def _with_library(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Instruments added to the library by a track change, so that one change is one event: each is checked as a
    library_added event would be. A sound the change gives as its id and body (each use the track tools make, the
    track's instrument and each instrument change) is pinned to a version here, the one place versions are numbered:
    the song's latest of that id when its body is that one, else one this change adds with that body, else a new one it
    adds. Returns the state with them added, for checking the rest, the change with each such use pinned, and what was
    added as recorded."""
    entries = p.get("library", [])
    require(isinstance(entries, list), "BAD_PAYLOAD", "'library' must be a list", where="library")
    out: list[dict[str, Any]] = []
    added = state

    def add(entry: Any, where: str) -> dict[str, Any]:
        nonlocal added
        require(isinstance(entry, dict) and entry.get("kind") == "instrument", "BAD_PAYLOAD", "A track change adds instruments only", where=where)
        _, normalized = _library_added(added, revision, author, entry)
        added = clone(added) if added is state else added
        add_to_library(added, revision, author, normalized)
        out.append(normalized)
        return normalized

    def pinned(value: Any) -> Any:
        if not (isinstance(value, dict) and set(value) == {"item_id", "body"}):
            return value  # a reference as given, which the rules check
        item_id, body = value["item_id"], value["body"]
        latest = latest_version(state, item_id)
        if latest is not None and library_body(state, item_id) == body:
            return library_ref(item_id, latest)
        entry = next((e for e in out if e["item_id"] == item_id and e["body"] == body), None)
        return library_ref(item_id, (entry or add({"item_id": item_id, "kind": "instrument", "body": body}, "instrument"))["version"])

    for i, entry in enumerate(entries):
        add(entry, f"library[{i}]")
    p = dict(p)
    if "instrument" in p:
        p["instrument"] = pinned(p["instrument"])
    if isinstance(p.get("instrument_changes"), list):
        p["instrument_changes"] = [{**change, "instrument": pinned(change["instrument"])} if isinstance(change, dict) and "instrument" in change else change
                                   for change in p["instrument_changes"]]
    return added, p, out


def _track_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Make a track of either kind, named apart from every other track, first the main agent's, with its own mix
    (``_mix_changed``): an instrument track with its instrument, or a vocal track (``kind`` VOCAL), empty or with what
    sings it. What only the other kind has is refused, as a change of the track refuses it (``_own_kind``)."""
    require_role(state, author, ("human",), "create tracks")
    require(p.get("kind") in (None, INSTRUMENT, VOCAL), "BAD_ARGUMENT", f"Unknown kind of track {p.get('kind')!r}", where="kind",
            hint=f"A track is an instrument track (kind '{INSTRUMENT}', the default) or a vocal track (kind '{VOCAL}').")
    made: dict[str, Any] = {"kind": VOCAL} if p.get("kind") == VOCAL else {}  # an instrument track keeps no kind
    track_name = _track_name(p, "track")
    _own_kind(track_name, made, p)
    if not is_vocal(made):
        state, p, library = _with_library(state, revision, author, p)
    require_new_track_name(state, track_name, where="track")
    owner = main_agent(state)
    require(owner is not None, "NO_MAIN", "There is no main agent to own the track")
    out: dict[str, Any] = {"track": track_name, **made, "owner": owner}
    if p.get("mix") is not None and (mix := _mix_changed(made, p["mix"])):
        out["mix"] = mix
    if is_vocal(made):
        out.update({key: vocal_setting(key, p[key]) for key in VOCAL_SETTINGS if p.get(key) is not None})
        return track_name, out
    out.update({"instrument": _track_instrument(state, p, where="instrument"), "style": _string(p, "style", where="style", required=False),
                **({"library": library} if library else {})})
    out.update(_new_destination(state, p, drums=is_drums(state, out["instrument"])))
    if p.get(SETUP_CHANNELS) is not None and (further := _setup_channels(p[SETUP_CHANNELS])):
        out[SETUP_CHANNELS] = further
    if _instrument_at_start(p) is False:
        out[INSTRUMENT_AT_START] = False
    if p.get("bend_range") is not None:
        out["bend_range"] = bend_range(p["bend_range"])
    for setting in TUNING_SETTINGS:
        if p.get(setting) is not None:
            out[setting] = tuning(setting, p[setting])
    out.update({field: text_value(p[field], field) for field in TRACK_NAMES_HELD if p.get(field) is not None})
    if p.get(TRACK_END) is not None:
        out[TRACK_END] = _track_end(song_layout(state), p[TRACK_END], None)
    out.update(group_changes({}, p, drums=is_drums(state, out["instrument"])))
    if "file_track" in p:
        out.update(_track_lists(state, song_layout(state), out, p))
    return track_name, out


def _given_route(p: dict[str, Any]) -> dict[str, int]:
    """The port and channel a track's creation or change gives, checked."""
    given = {field: p[field] for field in TRACK_DESTINATION if p.get(field) is not None}
    parse_route(given, code="BAD_CHANNEL", where="")
    return given


def _new_destination(state: dict[str, Any], p: dict[str, Any], *, drums: bool) -> dict[str, int]:
    """Where a new track goes, kept from then on: the channel it gives, on port 1 where it gives no port, whether another
    track goes there or not; with no channel, a free one (``free_destination``)."""
    given = _given_route(p)
    if "channel" in given:
        return {"port": FIRST_PORT, **given}
    return free_destination(state, drums=drums, port=given.get("port")).shown


def _setup_channels(value: Any) -> list[dict[str, int]]:
    """The further channels a track sets up at its start: [{channel, port?}], each once."""
    hint = 'For example [{"channel": 2}, {"channel": 3, "port": 2}]; with no port it is on the track\'s own. An empty list takes them away.'
    require(isinstance(value, list), "BAD_CHANNEL", f"'{SETUP_CHANNELS}' must be a list", where=SETUP_CHANNELS, hint=hint)
    out: list[dict[str, int]] = []
    for i, item in enumerate(value):
        where = f"{SETUP_CHANNELS}[{i}]"
        require(isinstance(item, dict) and "channel" in item, "BAD_CHANNEL", f"'{where}' must be an object with its channel", where=where, hint=hint)
        refuse_unknown(item, ROUTE_FIELDS, "BAD_CHANNEL", "fields", where=where, hint=hint)
        parse_route(item, code="BAD_CHANNEL", where=where)
        if item not in out:
            out.append(dict(item))
    return out


def _instrument_at_start(p: dict[str, Any]) -> bool | None:
    """Whether a track's creation or change has it send its instrument at its start (``INSTRUMENT_AT_START``); None where
    it does not say."""
    value = p.get(INSTRUMENT_AT_START)
    require(value is None or isinstance(value, bool), "BAD_PAYLOAD", f"'{INSTRUMENT_AT_START}' must be true or false, got {value!r}", where=INSTRUMENT_AT_START,
            hint="false sends no instrument, default mix or drum part at the start: the track plays what its channel has there.")
    return value


MIX_KEYS = tuple(MIX_LEVELS)


def _mix_changed(track: dict[str, Any], given: Any) -> dict[str, int | None]:
    """The mix levels a track's creation or change gives (``mix``), those that differ from the track's own: the same
    levels (``MIX_KEYS``), 0-127 each, for an instrument and a vocal track. None for a level means: back to the
    default."""
    return changed_settings(_mix(given), track.get("mix", {}))


def _mix(value: Any) -> dict[str, int | None]:
    """Mix levels as given, checked."""
    require(isinstance(value, dict), "BAD_MIX", "'mix' must be an object", where="mix", hint=f"Give any of: {', '.join(MIX_KEYS)}, each {DATA_BYTE_MIN}-{DATA_BYTE_MAX}.")
    refuse_unknown(value, MIX_KEYS, "BAD_MIX", "mix settings", where="mix", hint=f"A track's mix takes: {', '.join(MIX_KEYS)}.")
    for key, level in value.items():
        if level is not None:
            require_whole(level, DATA_BYTE_MIN, DATA_BYTE_MAX, "BAD_MIX", f"mix.{key}", where=f"mix.{key}", hint=f"null returns it to the default. For pan, 0 is left, {CENTER_7_BIT} center, {DATA_BYTE_MAX} right.")
    return dict(value)


# What each mode message takes beside its name.
_MODE_TAKES = {"mono_on": "channels", "local_control": "on"}


def _mode_messages(layout: Layout, value: Any) -> list[dict[str, Any]]:
    """Channel mode messages placed in the sections: [{section, bar, beat?, tick?, message, channels?, on?}]."""
    out = []
    for where, item, at in _positioned(layout, value, "mode_messages", code="BAD_MODE_MESSAGE", takes=TRACK_TAKES["mode_messages"], routes=PLACED_ROUTES["mode_messages"]):
        message = item.get("message")
        require(one_of(message, MODE_MESSAGES), "BAD_MODE_MESSAGE", f"Unknown mode message {message!r}", where=f"{where}.message", hint=f"Use one of: {', '.join(MODE_MESSAGES)}.")
        for name, field in _MODE_TAKES.items():
            require(message == name or field not in item, "BAD_MODE_MESSAGE", f"Only {name} takes '{field}'", where=f"{where}.{field}", hint=f"Leave {field} out.")
        entry: dict[str, Any] = {**at, "message": message}
        if message == "mono_on":
            channels = item.get("channels", 1)
            require_whole(channels, 0, CHANNELS, "BAD_MODE_MESSAGE", f"{where}.channels", where=f"{where}.channels", hint="0 asks for as many as the synthesizer has voices.")
            entry["channels"] = channels
        elif message == "local_control":
            require(isinstance(item.get("on"), bool), "BAD_MODE_MESSAGE", f"local_control is on or off, got {item.get('on')!r}", where=f"{where}.on", hint="Give on: true, or false to play only what arrives by MIDI.")
            entry["on"] = item["on"]
        out.append(entry)
    return out


def _channel_messages(layout: Layout, value: Any) -> list[dict[str, Any]]:
    """Single channel messages placed in the sections, each sent exactly as written: a controller that selects a bank or a
    parameter or enters its data (``CHANNEL_CONTROLLERS``) with its value, a program change, or a pitch bend by the
    wheel's own number. A bank select or program change may say the name of the program it chooses."""
    kinds = ("controller", "program", "pitch_bend")
    low, high = -CENTER_14_BIT, CENTER_14_BIT - 1
    out = []
    for where, item, at in _positioned(layout, value, "channel_messages", code="BAD_CHANNEL_MESSAGE", takes=TRACK_TAKES["channel_messages"], routes=PLACED_ROUTES["channel_messages"]):
        given = [kind for kind in kinds if kind in item]
        require(len(given) == 1, "BAD_CHANNEL_MESSAGE", f"An entry of 'channel_messages' sends one message: {', '.join(kinds)}", where=where,
                hint='For example {"controller": 101, "value": 0}, {"program": 5} or {"pitch_bend": -4096}, with its section and bar.')
        kind = given[0]
        require(kind == "controller" or "value" not in item, "BAD_CHANNEL_MESSAGE", f"'value' is a controller's, not a {kind}'s", where=f"{where}.value", hint=f"The number goes in {kind} itself.")
        entry: dict[str, Any] = {**at, kind: item[kind]}
        if kind == "controller":
            require(is_whole(item[kind]) and item[kind] in CHANNEL_CONTROLLERS, "BAD_CHANNEL_MESSAGE", f"Controller {item[kind]!r} is not one 'channel_messages' sends", where=f"{where}.controller",
                    hint=f"It sends {', '.join(map(str, CHANNEL_CONTROLLERS))}: bank select, data entry, increment and decrement, and parameter numbers. Other controllers are a clip's (controllers), and 120-127 are mode_messages.")
            require_whole(item.get("value"), DATA_BYTE_MIN, DATA_BYTE_MAX, "BAD_CHANNEL_MESSAGE", f"{where}.value", where=f"{where}.value", hint="A controller goes out with its value.")
            entry["value"] = item["value"]
        elif kind == "program":
            require_whole(item[kind], DATA_BYTE_MIN, DATA_BYTE_MAX, "BAD_CHANNEL_MESSAGE", f"{where}.program", where=f"{where}.program", hint="Programs are numbered from 0 here, as MIDI sends them.")
        else:
            require_whole(item[kind], low, high, "BAD_CHANNEL_MESSAGE", f"{where}.pitch_bend", where=f"{where}.pitch_bend", hint="0 is the wheel at rest. A clip's 'bend' is in semitones.")
        if item.get("program_name") is not None:
            require(kind == "program" or item.get("controller") in (BANK_SELECT, BANK_SELECT_LSB), "BAD_CHANNEL_MESSAGE", "A program name goes with a program change or a bank select", where=f"{where}.program_name", hint="Leave program_name out here.")
            entry["program_name"] = text_value(item["program_name"], f"{where}.program_name")
        out.append(entry)
    return out


# --- track_updated --------------------------------------------------------


def _track_updated(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any], Reach | None]:
    """Change a track's instrument, style, mix, bend range or name, or (the person only) its owner. It reaches the
    entries of the track's whole lists it gives.

    The person may change any track; an agent only its own tracks, and only as the main agent.
    """
    require_role(state, author, ("human",), "change tracks")
    track_name, track = _owned_track(state, author, p, person_may=True)
    _own_kind(track_name, track, p)
    if is_vocal(track):
        return track_name, _vocal_updated(state, author, track_name, track, p), None
    lists, track_id = set(p) & set(TRACK_PLACED), track["id"]
    state, p, library = _with_library(state, revision, author, p)
    out: dict[str, Any] = {"track": track_name, **({"library": library} if library else {})}
    if p.get("instrument") is not None:
        instrument = _track_instrument(state, p, where="instrument", kind=(
            is_drums(state, track["instrument"]), "A drum track stays a drum kit, and a pitched track stays pitched",
            "Drum notes are drum sounds, not pitches. Create a new track for the other kind.",
        ))
        if instrument != track["instrument"]:
            out["instrument"] = instrument
    if p.get("style") is not None:
        style = _string(p, "style", where="style")
        if style != track["style"]:
            out["style"] = style
    if p.get("mix") is not None and (changed := _mix_changed(track, p["mix"])):
        out["mix"] = changed
    layout = song_layout(state)
    p = _sent_back(state, layout, track, p, TRACK_PLACED)
    out.update({field: number for field, number in _given_route(p).items() if number != track[field]})
    if p.get(SETUP_CHANNELS) is not None and (further := _setup_channels(p[SETUP_CHANNELS])) != track.get(SETUP_CHANNELS, []):
        out[SETUP_CHANNELS] = further
    if (starts := _instrument_at_start(p)) is not None and starts != track.get(INSTRUMENT_AT_START, True):
        out[INSTRUMENT_AT_START] = starts
    if p.get("bend_range") is not None and (own_range := bend_range(p["bend_range"])) != track.get("bend_range"):
        out["bend_range"] = own_range
    placed = _track_lists(state, layout, track, p)
    out.update(_new_name(state, track_name, p))
    for field in TRACK_NAMES_HELD:
        if p.get(field) is not None:
            text = text_value(p[field], field)
            if text != track.get(field):
                out[field] = text
    if p.get(TRACK_END) is not None and (end := _track_end(layout, p[TRACK_END], track.get(TRACK_END))) != track.get(TRACK_END):
        out[TRACK_END] = end
    for setting in TUNING_SETTINGS:
        if p.get(setting) is not None:
            number = tuning(setting, p[setting])
            if number != track.get(setting):
                out[setting] = number
    out.update(group_changes(track, p, drums=is_drums(state, track["instrument"])))
    out.update(_written_whole(layout, track, placed, TRACK_PLACED))
    unset = _unsets_held(p, track, (*TRACK_UNSETTABLE, *TRACK_PLACED))
    if unset:
        out["unset"] = unset
    out.update(_new_owner(state, author, track, p))
    return track_name, out, lambda key: key[:2] == ("track", track_id) and key[2] in lists


def _track_lists(state: dict[str, Any], layout: Layout, track: dict[str, Any], p: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The lists of things an instrument track places in the sections (``TRACK_PLACED``) that a call gives, each entry
    checked and as it is stored."""
    out: dict[str, list[dict[str, Any]]] = {}
    if p.get("instrument_changes") is not None:
        out["instrument_changes"] = _instrument_changes(state, layout, track, p["instrument_changes"])
    if p.get("mode_messages") is not None:
        out["mode_messages"] = _mode_messages(layout, p["mode_messages"])
    if p.get("channel_messages") is not None:
        out["channel_messages"] = _channel_messages(layout, p["channel_messages"])
    out.update(_placed_events(state, layout, p, takes=TRACK_ENTRIES, drums=is_drums(state, track["instrument"])))
    if p.get("texts") is not None:
        out["texts"] = _timed_texts(layout, p["texts"], "texts", TRACK_TAKES["texts"])
    return out


def _song_lists(state: dict[str, Any], layout: Layout, p: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The same of the song (``SONG_PLACED``)."""
    out = {name: _timed_texts(layout, p[name], name, SONG_TAKES[name]) for name in ("markers", "cue_points", "texts") if p.get(name) is not None}
    return {**out, **_placed_events(state, layout, p, takes=SONG_ENTRIES, drums=False)}


# What an instrument track has and a vocal track has not: each a field a track's creation or change may give
# (``create_track``, ``set_track``).
_INSTRUMENT_ONLY = ("instrument", "style", "bend_range", *TRACK_DESTINATION, SETUP_CHANNELS, INSTRUMENT_AT_START, *TRACK_PLACED, *TRACK_GROUPS, *TRACK_NAMES_HELD, TRACK_END, *TUNING_SETTINGS)


def _own_kind(track_name: str, track: dict[str, Any], p: dict[str, Any]) -> None:
    """What only the other kind of track has, given for ``track`` on its creation or a change, is refused
    (``require_kind``): a vocal track has no instrument, an instrument track no ``VOCAL_SETTINGS``."""
    vocal = is_vocal(track)
    for key in _INSTRUMENT_ONLY if vocal else VOCAL_SETTINGS:
        if p.get(key) is not None:
            require_kind(track_name, track, vocal=not vocal, doing=f"has {key}", where=key)


def _new_name(state: dict[str, Any], track_name: str, p: dict[str, Any]) -> dict[str, Any]:
    """A track's new name (``new_name``) when it gives another, apart from every other track's."""
    if p.get("new_name") is None or (new_name := _track_name(p, "new_name")) == track_name:
        return {}
    require_new_track_name(state, new_name, where="new_name", keep=track_name)
    return {"new_name": new_name}


def _vocal_updated(state: dict[str, Any], author: str, track_name: str, track: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
    """A vocal track's change: its name, its mix, what sings it (``VOCAL_SETTINGS``, or `unset` to take one away) or,
    the person only, its owner. Its words are write_lyrics's; what only an instrument track has was refused
    (``_own_kind``)."""
    out: dict[str, Any] = {"track": track_name}
    if p.get("mix") is not None and (changed := _mix_changed(track, p["mix"])):
        out["mix"] = changed
    for key in VOCAL_SETTINGS:
        if p.get(key) is not None and (value := vocal_setting(key, p[key])) != track.get(key):
            out[key] = value
    out.update(_new_name(state, track_name, p))
    unset = _unsets_held(p, track, VOCAL_SETTINGS)
    if unset:
        out["unset"] = unset
    out.update(_new_owner(state, author, track, p))
    return out


def _new_owner(state: dict[str, Any], author: str, track: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
    """A track's new owner, which only the person gives: ``human`` locks it, an agent unlocks it to that agent."""
    if p.get("owner") is None:
        return {}
    owner = _owner(state, author, p)
    return {"owner": owner} if owner != track["owner"] else {}


def _owner(state: dict[str, Any], author: str, p: dict[str, Any]) -> str:
    require(author == "human", "FORBIDDEN", "Only the person locks or unlocks a track", where="owner", hint="Ask the person to do it in the studio.")
    owner = _string(p, "owner", where="owner")
    require(
        owner == "human" or role_of(state, owner) is not None,
        "UNKNOWN_AGENT",
        f"Unknown owner {owner!r}",
        where="owner",
        hint=f"The owner is 'human' (locked) or an agent: {', '.join(agents(state)) or 'none'}.",
    )
    return owner


def _track_instrument(state: dict[str, Any], given: dict[str, Any], *, where: str, kind: tuple[bool, str, str | None] | None = None) -> str:
    """The instrument a track change names, as a library reference pinned to its version. A track that has a kind
    (``kind``: whether it is drums, then the refusal's message and hint) keeps it."""
    instrument = resolve_ref(state, _string(given, "instrument", where=where), "instrument", where=where)
    if kind is not None:
        drums, message, hint = kind
        require(is_drums(state, instrument) == drums, "BAD_INSTRUMENT", message, where=where, hint=hint)
    return instrument


def _instrument_changes(state: dict[str, Any], layout: Layout, track: dict[str, Any], changes: Any) -> list[dict[str, Any]]:
    """Where a track selects another instrument, with the names the file gives there: any number at one place, each sent in
    its order. What plays before the first is the track's own instrument."""
    drums = is_drums(state, track["instrument"])
    names = ("midi_instrument_name", "program_name")
    out = []
    for where, item, at in _positioned(layout, changes, "instrument_changes", code="BAD_INSTRUMENT_CHANGE", takes=TRACK_TAKES["instrument_changes"], routes=PLACED_ROUTES["instrument_changes"]):
        instrument = _track_instrument(state, item, where=f"{where}.instrument", kind=(
            drums, "A drum track changes only to another drum kit, and a pitched track only to a pitched instrument", None,
        ))
        out.append({**at, "instrument": instrument,
                    **{name: text_value(item[name], f"{where}.{name}") for name in names if item.get(name) is not None}})
    return out


class _TooWide(NamedTuple):
    """A written bend wider than its bend range: what it is, whose, where and in which range, told apart from how its
    curve is written (``same``); its curve in the clip; the channel it goes to; how far it bends and the range, in
    semitones; the song tick it plays at, None for a point that plays nowhere; and whether a track gives that range
    (``Beyond.given``)."""

    same: tuple[Any, ...]
    curve: str
    to: Destination
    semitones: float
    bend_range: int | float
    tick: int | None
    given: bool


def _bends_too_wide(state: dict[str, Any], layout: Layout) -> list[_TooWide]:
    """The song's bends wider than their range, each held to one range: a bend that plays to the one in force on its
    channel where it plays (``smf.bends_beyond``), whichever track gave it and whatever is given elsewhere; a point that
    plays nowhere, which no place gives a range, to the widest any track gives its channel (``_widest_range``)."""
    out = []
    for track_name, beyond in bends_beyond(state).items():
        track, clips = state["tracks"][track_name], state["clips"][track_name]
        for bend in beyond:
            _, section, kind, number, place, _ = bend.source  # the channel's bend, or the key's as its curve names it
            name = layout.names[section]
            route = written_route(curve_at(clips[name]["clip"], place))
            out.append(_TooWide((track["id"], bend.tick, kind, number, route, bend.semitones, bend.bend_range), f"{clip_label(track_name, name)}.{place.path}",
                                bend.to, abs(bend.semitones), bend.bend_range, bend.tick, bend.given))
    ranges: dict[Destination, int | float] = {}
    for track_name, track in instrument_tracks(state):
        for section, entry in sorted(state["clips"].get(track_name, {}).items()):
            clip, label = entry["clip"], clip_label(track_name, section)
            wide = []
            for reach, field, i, n in written_bends(clip):
                place = Place(field, i, n)
                to = routed(track, curve_at(clip, place))
                if to not in ranges:
                    ranges[to] = _widest_range(state, to)
                if reach > ranges[to]:
                    wide.append((reach, place, to))
            plays = _bend_points_played(layout, clip, label, drums=is_drums(state, track["instrument"])) if wide else set()
            out += [_TooWide((track["id"], section, *curve_identity(place.field, curve_at(clip, place), where=label), point_position(part_at(clip, place)), reach, ranges[to]),
                             f"{label}.{place._replace(point=None).path}", to, reach, ranges[to], None, True) for reach, place, to in wide if place not in plays]
    return out


def _widest_range(state: dict[str, Any], to: Destination) -> int | float:
    """The widest bend range the song's tracks give a channel anywhere: their own where they set it up, those of their
    entries, and any at all where their channel messages enter data there. A channel none gives one has the synthesizer's."""
    ranges: list[int | float] = []
    for _, track in instrument_tracks(state):
        if any(entry.get("controller") in (DATA_ENTRY, DATA_ENTRY_LSB) and routed(track, entry) == to for entry in track.get("channel_messages", [])):
            return MAX_BEND_RANGE
        ranges += [bend_range_of(track)] if to in setup_destinations(track) else []
        ranges += [entry["settings"]["bend_range"] for entry in track.get("system_exclusive", []) if "bend_range" in entry.get("settings", {}) and routed(track, entry) == to]
    return max(ranges, default=DEFAULT_BEND_RANGE)


def _bend_points_played(layout: Layout, clip: dict[str, Any], label: str, *, drums: bool) -> set[Place]:
    """The points of a clip's bends that send a value where their section plays, as the export lays them
    (``curve_events``)."""
    if clip["section"] not in layout.by_name:
        return set()
    return {
        curve.place._replace(point=laid.point)
        for here in layout.standing({clip["section"]: layout.compile_clip(clip, where=label)}, drums=drums)
        for curve, _, outside in here.curves if curve.kind in BENDS and not outside and curve.place is not None
        for _, _, laid in curve_events(curve, here.section)
    }


# What of a track gives a channel its bend range or moves which channel that is.
_RANGE_GIVEN = ("bend_range", "system_exclusive", "channel_messages", SETUP_CHANNELS, "channel", "port")


def _check_bends(state: dict[str, Any], after: dict[str, Any], given: dict[str, Any]) -> None:
    """No bend newly written (``given`` has clips) is wider than its bend range, and no range newly given to a channel, by
    a track made or changed, is narrower than a bend held to it, whichever track's (``_bends_too_wide``). One that was so
    before is no reason to refuse a write that leaves it so; nor is a range a reset message takes from bends already
    written. The reads tell of those that play (``views.beyond_range``)."""
    clips = "clips" in given
    ranged = next((name for name in _RANGE_GIVEN if name in given or name in given.get("unset", [])), None)
    if not clips and ranged is None:
        return
    layout = song_layout(after)
    found = [bend for bend in _bends_too_wide(after, layout) if clips or bend.given]
    before = {bend.same for bend in _bends_too_wide(state, song_layout(state))} if found else set()
    bend = next((bend for bend in found if bend.same not in before), None)
    if bend is None:
        return
    bends = f"{bend.curve} bends by {round(bend.semitones, 2)} semitones"
    widen = f"set_track(track, bend_range=N), up to {MAX_BEND_RANGE}, widens the range a track gives the channels it sets up"
    if bend.tick is None:
        message = f"{bends} at a point the song does not play, more than the widest bend range the song gives {bend.to}, {bend.bend_range}"
        hint = f"{widen}. Bends a clip keeps but does not play count too, since they play again."
    else:
        message = f"{bends} at {format_position(bend.tick, layout.song_grid)} of the song, where the bend range of {bend.to} is {bend.bend_range}"
        hint = (f"A track that sets up the channel, an entry of a track's system_exclusive or data entry among its channel_messages sets the range there, for every track on the channel: {widen}, "
                "and an entry the range from its place on." if bend.given else
                "Nothing gives the channel a range there, or a reset message before it left the synthesizer's own: name the channel in a track's setup_channels, or put an entry of a track's "
                "system_exclusive before the bend or at the reset, {'settings': {}} for the track's own range or one with a bend_range.")
    raise BandroomError("BEND_TOO_WIDE", message, where=bend.curve if clips else ranged, hint=f"Nothing was written. {hint}")


# --- track_deleted --------------------------------------------------------


def _owned_track(state: dict[str, Any], author: str, p: dict[str, Any], *, person_may: bool) -> tuple[str, dict[str, Any]]:
    """The track a change names, which ``author`` may change (``require_owner``)."""
    track_name, track = track_of(state, _string(p, "track", where="track"))
    require_owner(author, track_name, track, person_may=person_may)
    return track_name, track


def _track_deleted(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Remove a track of either kind: an instrument track with its clips, a vocal track with its words and the audio
    the work keeps for it (``EventStore.append``). The person may delete any track; an agent only its own tracks, and
    only as the main agent."""
    require_role(state, author, ("human",), "delete tracks")
    track_name, track = _owned_track(state, author, p, person_may=True)
    return track_name, {"track": track_name}


# --- clips_written --------------------------------------------------------


CLIP_UNSETTABLE = CURVE_FIELDS


def _clips_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any], Reach]:
    """Write whole clips of a track. It reaches every part of the clips it gives, as written in their sections and as
    those play them (transposed)."""
    track_name, track = _owned_track(state, author, p, person_may=False)
    require_kind(track_name, track, vocal=False, doing="plays clips")
    require(state["structure"] is not None, "NO_STRUCTURE", "The song has no structure to write clips into", hint="Nothing was written. set_structure writes the song's sections.")
    clips = p.get("clips")
    require(isinstance(clips, list) and clips, "BAD_PAYLOAD", "'clips' must be a non-empty list", where="clips")
    layout = song_layout(state)
    seen: set[str] = set()
    out = []
    for i, clip in enumerate(clips):
        where = f"clips[{i}]"
        require(isinstance(clip, dict), "BAD_PAYLOAD", "Each clip must be an object", where=where)
        section = layout.section(clip.get("section"), where=f"{where}.section")
        require(section not in seen, "BAD_PAYLOAD", f"Section {section} is given twice in one call", where=f"{where}.section")
        seen.add(section)
        clip = {**clip, "section": section}  # recorded by the section's name as the song keeps it
        cleared = unset_names(clip.pop("unset", None), CLIP_UNSETTABLE, code="BAD_PAYLOAD", given=clip, where=f"{where}.unset",
                              hint="unset takes a whole automation field away, the points kept but not played included.")
        # null for the curves of the whole channel (``bend``, ``pressure``) gives none, as leaving the field out does
        clip = {field: value for field, value in clip.items() if value is not None or field not in CURVES or CURVES[field].key is not None}
        before = state["clips"].get(track_name, {}).get(section)
        previous ={field: value for field, value in before["clip"].items() if field not in cleared} if before else {}
        clip = _with_not_played_parts(layout, clip, previous, where=clip_label(track_name, section))
        out.append(compiled_clip(layout, clip, where=clip_label(track_name, section)))
    target = clip_label(track_name, ",".join(c["clip"]["section"] for c in out))
    sections = {state["structure"]["sections"][section]["id"] for section in seen}
    return target, {"track": track_name, "clips": out}, lambda key: key[0] in ("clip", "transpose") and key[1] == track["id"] and key[2] in sections


# --- lyrics_written -------------------------------------------------------


def _lyrics_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Write a vocal track's words whole, or clear them (``lyrics.written``): only the vocal track's owner
    (``require_sings``). The instrument track a fit follows is only read: its owner, lock and mute do not matter."""
    check_argument_names("Lyrics", p, LYRICS_FIELDS)
    name, _ = require_sings(state, author, p.get("track"))
    words = lyrics_written(state, sending(state), p)  # a fit is checked against the melodies as the song sends them
    return name, {"track": name, "words": words}


# --- expression_written ---------------------------------------------------


def _expression_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Write how a vocal track's notes are sung (``expression.written``): as its words, only the vocal track's owner
    (``require_sings``), and its guide is only read. What the write reads from the guide it holds already as values."""
    check_argument_names("Expression", p, EXPRESSION_FIELDS)
    name, _ = require_sings(state, author, p.get("track"))
    return name, {"track": name, **expression_written(state, sending(state), name, p)}


def require_unlocked(state: dict[str, Any]) -> None:
    require(not work_locked(state), "WORK_LOCKED", "This work is locked for both the person and the AI.", where="work",
            hint="Only the person can unlock this work in its Studio tab. Memo and mute permissions still apply.")


def _track_locks_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """All tracks at this revision, in one change. Only the resolved owner is needed for replay."""
    check_argument_names("Track locks", p, ("tracks", "locked"))
    locked = p.get("locked")
    require(isinstance(locked, bool), "BAD_ARGUMENT", "locked must be true or false", where="locked")
    owner = _owner(state, author, {"owner": "human" if locked else main_agent(state)})
    checked_track_ids(state, p.get("tracks"), every=True)
    require(any(t["owner"] != owner for t in state["tracks"].values()), "NO_CHANGE", "Every track already has that lock setting")
    return "all tracks", {"owner": owner}


def _work_lock_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    require(author == "human", "FORBIDDEN", "Only the person can lock or unlock the work", where="author")
    check_argument_names("Work lock", p, ("work_locked",))
    locked = p.get("work_locked")
    require(isinstance(locked, bool), "BAD_ARGUMENT", "work_locked must be true or false", where="work_locked")
    require(locked != work_locked(state), "NO_CHANGE", "The work lock already has that setting")
    return "work", {"work_locked": locked}


# --- mix_set ----------------------------------------------------------------


# What a mix change takes: the tracks' mixes, each by its track's name.
MIX_SET_FIELDS = ("tracks",)


def _mix_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """The person's mix of any tracks at once, instrument and vocal, as one change: each one's levels, checked as
    set_track checks them, and only the ones that change. The person sets the mix of any track (``require_owner`` lets
    the person change any track); a vocal track keeps its words, fit and voice choices. An agent sets a track's mix
    with set_track, under its owner check, so this change is the person's alone."""
    require(author == "human", "FORBIDDEN", "Only the person sets the mix of several tracks in one change", where="author",
            hint="set_track sets a track's mix.")
    check_argument_names("Mix", p, MIX_SET_FIELDS)
    out: dict[str, dict[str, dict[str, int | None]]] = {}
    given = p.get("tracks", {})
    require(isinstance(given, dict), "BAD_MIX", "'tracks' must be an object: each mix by its track's name", where="tracks")
    for name, levels in given.items():
        found, held = track_of(state, name)
        changed = _mix_changed(held, levels)
        if changed:
            out.setdefault("tracks", {}).setdefault(found, {}).update(changed)
    return (f"tracks {', '.join(out['tracks'])}" if out else None), out


def require_sings(state: dict[str, Any], author: str, name: Any) -> tuple[str, dict[str, Any]]:
    """The vocal track whose words or expression an author writes, or that an agent asks to have rendered: only
    its owner may, so a locked vocal track is written and rendered only when the person asks; the instrument it
    follows is only read."""
    found, track = vocal_named(state, name)
    require_owner(author, found, track, person_may=False)
    return found, track


def _with_not_played_parts(layout: Layout, clip: dict[str, Any], before: dict[str, Any], *, where: str) -> dict[str, Any]:
    """A clip written whole (checked first), with what the clip it replaces (``before``) keeps but does not play: the
    write reached only the places the section has now, so the notes and points kept elsewhere stay, in the order the clip
    kept them. A note or point the section has no place for that is not kept is refused.

    The kept parts are the stored ones, lane by lane (the notes; each curve, by its field and what it moves): one sent
    back as read marks a place in the lane, and the lane's kept parts fill those places in the order they were kept;
    the ones left over go after the lane's written parts. A kept note left over goes after the written notes; a kept
    point joins the curve of what it moves on the same port and channel (``curve_identity``), or a curve of its own. A
    kept point moves on with the shape it had wherever it is placed."""
    given = layout.compile_clip(clip, where=where)
    kept = [place for place, _ in layout.compile_clip(before, where=where).not_played] if before else []
    kept_parts = [part_of(before, place) for place in kept]
    sent_parts = [part_of(clip, place) for place, _ in given.not_played]
    for (_, error), back in zip(given.not_played, taken_back(sent_parts, kept_parts)):
        if not back:  # a place the section does not have
            raise error
    if not kept:
        return clip
    # each lane's kept places in the order the clip keeps them, which compiling gives (``Compiled.not_played``)
    lanes: dict[tuple[Any, ...], list[Place]] = {}
    for place, part in zip(kept, kept_parts):
        lanes.setdefault(part[:-1], []).append(place)

    def placed(place: Place, target: dict[str, Any] | None) -> Any:
        """The kept part at ``place`` as stored, in the curve ``target`` (None for a note), moving on as it did."""
        part = part_at(before, place)
        if target is None:
            return part
        shape = curve_shape(curve_at(before, place))
        return part if shape == curve_shape(target) else shaped(part, shape)

    # every part sent back as read is a place in its lane, in the order the clip gives them: the lane's kept parts fill
    # those places in the order they were kept
    out = dict(clip)
    copied: set[tuple[str, int | None]] = set()
    for (place, _), part in zip(given.not_played, sent_parts):
        stored = lanes[part[:-1]].pop(0)
        if place.field == "notes":
            if ("notes", None) not in copied:
                out["notes"] = list(out["notes"])
                copied.add(("notes", None))
            out["notes"][place.index] = placed(stored, None)
            continue
        if (place.field, place.index) not in copied:
            if (place.field, None) not in copied:
                out[place.field] = list(out[place.field])
                copied.add((place.field, None))
            curve = curve_at(out, place)
            out[place.field][place.index] = {**curve, "points": list(curve["points"])}
            copied.add((place.field, place.index))
        curve_at(out, place)["points"][place.point] = placed(stored, curve_at(clip, place))
    left_out = [place for places in lanes.values() for place in places]
    if left_out:
        out["notes"] = list(out.get("notes", []))
    for place in left_out:
        if place.field == "notes":
            out["notes"].append(placed(place, None))
            continue
        join_points(out, place.field, curve_at(before, place), [part_at(before, place)], where=place.path)
    return out


# --- midi_patched ----------------------------------------------------------


def _midi_imported(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Validate a whole import in the same order the fold applies it. Only the new tracks get material and a lock."""
    require_role(state, author, ("human",), "import MIDI")
    work = clone(state)
    structure = arrange(state, revision, author, p)
    apply_event(work, revision, author, STRUCTURE_SET, structure)
    _, song, _ = _song_info_set(work, revision, author, p["song"])
    apply_event(work, revision, author, SONG_INFO_SET, song)
    layout = song_layout(work)
    tracks = []
    for part in p["tracks"]:
        name, made = _track_created(work, revision, author, part)
        made["owner"] = "human"
        made.update({k: part[k] for k in ("file_track", "file_metadata") if k in part})
        made["clips"] = [compiled_clip(layout, clip, where=clip_label(name, clip["section"])) for clip in part["clips"]]
        apply_event(work, revision, author, TRACK_CREATED, made)
        tracks.append(made)
    return p["file"], {**{k: p[k] for k in ("file", "original", "sha256", "midi_file", "soundfont", "warnings") if k in p},
                       "structure": structure, "song": song, "tracks": tracks}


def _midi_patched(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any], list[Named]]:
    """Change, delete and copy written MIDI items (``core.midi_edit``), each checked as the write that gives its clip or
    list whole checks it. A sound a change of ``instrument_changes`` gives is pinned as set_track pins it."""
    check_argument_names("A MIDI edit", p, ("edits",))
    edits = p.get("edits")
    sets = [edit["set"] if isinstance(edit, dict) and isinstance(edit.get("set"), dict) else {} for edit in edits] if isinstance(edits, list) else []
    state, pinned, library = _with_library(state, revision, author, {"instrument_changes": sets})
    if sets:
        edits = [{**edit, "set": given} if given else edit for edit, given in zip(edits, pinned["instrument_changes"])]  # type: ignore[arg-type]
    layout = song_layout(state)

    def checked(holder: str | None, field: str, entry: dict[str, Any]) -> dict[str, Any]:
        given = {field: [entry]}
        made = _song_lists(state, layout, given) if holder is None else _track_lists(state, layout, state["tracks"][holder], given)
        return made[field][0]

    target, out, deleted = midi_patched(state, author, edits, checked)
    return target, {**out, **({"library": library} if library else {})}, deleted


def _patched_parts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """What a partial edit gives each MIDI track of the file it reaches, as ``_check_end`` and ``_check_bends`` read a
    change of that track (without a track: the song's own)."""
    tracks = sorted({*payload.get("clips", {}), *payload.get("track_positions", {})})
    parts = [{"track": track, **payload.get("track_positions", {}).get(track, {}), **({"clips": payload["clips"][track]} if track in payload.get("clips", {}) else {})} for track in tracks]
    return [*parts, *([payload.get("song_positions", {})] if "song_positions" in payload or "marks" in payload else [])]


# What checks each event and gives it as recorded: called as an event's handler is (``apply_event``), with the state,
# the revision the event gets, its author and its payload. It gives the event's target, the payload as recorded and,
# for a write that gives whole lists or clips, what it reached (``Reach``). A partial edit gives its deleted ranges.
_PREPARERS: dict[str, Callable[..., tuple[Any, ...]]] = {
    PROJECT_CREATED: _project_created,
    SONG_INFO_SET: _song_info_set,
    LIBRARY_ADDED: _library_added,
    STRUCTURE_SET: structure_set,
    EFFECTS_SET: _effects_set,
    TRACK_CREATED: _track_created,
    TRACK_UPDATED: _track_updated,
    TRACK_DELETED: _track_deleted,
    CLIPS_WRITTEN: _clips_written,
    LYRICS_WRITTEN: _lyrics_written,
    EXPRESSION_WRITTEN: _expression_written,
    MIX_SET: _mix_set,
    WORK_LOCK_SET: _work_lock_set,
    TRACK_LOCKS_SET: _track_locks_set,
    MIDI_PATCHED: _midi_patched,
    MIDI_IMPORTED: _midi_imported,
}
_PREPARERS.update(TAG_PREPARERS)
