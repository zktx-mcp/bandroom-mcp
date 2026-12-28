"""Write rules: validate an event against the current state and normalize it.

This is the only place that decides who may write what. MCP tools and the web
API call into the store, which calls :func:`prepare` before recording anything.
A rejected event is never recorded.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NamedTuple

import bandroom.core.signature as signature
from bandroom.core.keys import KEYS
from bandroom.core.matching import OneForOne
from bandroom.core.layout import FIRST_POSITION, OCCURRENCE_FIELDS, OCCURRENCE_POSITIONED, OCCURRENCE_SHAPES, WRITTEN, beat_and_tick, beyond_bars, clip_label, curve_events, entry_identity, form_fields, Layout, layout_of, new_occurrence_id, Occurrence, occurrence_position_key, occurrence_section_id, order_index, packed_address, places_entry, POSITION_FIELDS, section_grid, section_names_by_id, selector_identity, selector_key, selector_section, set_form, settings_by_selector, settings_occurrence, settings_rows, song_layout, song_position_key, stored_address, written_of
from bandroom.core.tool_input import check_argument_names, refuse_unknown, unknown_names
from bandroom.core.views import NotPlayed, carried, lines
from bandroom.core.tags import PREPARERS as TAG_PREPARERS, live_tags
from bandroom.core.state import (
    ANNOTATION_KEYS,
    SONG_ALWAYS_SET,
    SONG_PLACED,
    SONG_UNSETTABLE,
    PATCH_FIELDS,
    PATCH_NUMBERS,
    TRACK_GROUPS,
    TRACK_PLACED,
    TRACK_NAMES_HELD,
    TRACK_UNSETTABLE,
    TUNING_SETTINGS,
    EVENT_TYPES,
    CLIPS_WRITTEN,
    EFFECTS_SET,
    EXPRESSION_WRITTEN,
    LIBRARY_ADDED,
    LYRICS_WRITTEN,
    MIX_SET,
    PROJECT_CREATED,
    SONG_INFO_SET,
    STRUCTURE_SET,
    TRACK_CREATED,
    TRACK_DELETED,
    TRACK_UPDATED,
    apply_event,
    clone,
    hold,
    library_body,
    library_ref,
    next_revision,
    require_project,
    SPECIAL_AUTHORS,
    latest_version,
    main_agent,
    is_drums,
    add_to_library,
    agents,
    resolve_ref,
    role_of,
    track_names_by_id,
    written_entry,
)
from bandroom.core.expression import EXPRESSION_FIELDS, written as expression_written
from bandroom.core.lyrics import LYRICS_FIELDS, vocal_named, vocal_setting, written as lyrics_written
from bandroom.core.state import INSTRUMENT, VOCAL, VOCAL_SETTINGS, is_vocal
from bandroom.core.sounds import is_soundfont_name
from bandroom.export.smf import bends_beyond, sending
from bandroom.dsl.automation import MAX_BEND_RANGE, bend_range_of, curve_number, curve_shape
from bandroom.export.mix import MIX_LEVELS
from bandroom.dsl.clip_fields import BENDS, CURVE_FIELDS, CURVES, written_bends
from bandroom.dsl.compile import curve_at, part_at, part_of
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import chord_bars, chord_intervals, chord_text, format_position, parse_pitch, parse_time_sig, shifted
from bandroom.errors import BandroomError, require, require_whole
from bandroom.jsonutil import canonical_json, is_whole, same_value, whole_range
from bandroom.core.inputs import find_name, name_key, require_kind, require_new_track_name, require_owner, track_of
from bandroom.core.sound_settings import bend_range, changed_effect, changed_settings, exclusive_entry, group_changes, shown_entry, song_synthesizer, tuning
from bandroom.export.effects import EFFECTS
from bandroom.export.exclusive_entries import SONG_ENTRIES, TRACK_ENTRIES
from bandroom.midi.numbers import BYTE_MAX, CENTER_7_BIT, CHANNELS, DATA_BYTE_MAX, DATA_BYTE_MIN, MODE_CONTROLLERS
from bandroom.export.tempo import fits_midi

LIBRARY_KINDS = ("instrument", "groove", "rhythm", "voicing", "bassline", "motif", "progression", "agent")
INVOKE_METHODS = ("direct", "computer_use", "manual")
AGENT_ROLES = ("main", "player")
_ITEM_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)*$")


@dataclass(frozen=True)
class Prepared:
    target: str | None
    payload: dict[str, Any]  # as recorded
    recorded: str  # the payload as the log holds it: the text the state was built from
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
    revision = next_revision(state)  # the revision the event gets, which a preparer may record
    target, normalized, *handed = _PREPARERS[type_](state, revision, author, payload)
    # applied as the log holds it, and read once more for the caller: the state shares no object with anyone
    recorded = canonical_json(normalized)
    normalized = json.loads(recorded)
    within: Reach | None = handed[0] if handed else None  # what the call reached (``Reach``)
    after = clone(state)
    apply_event(after, revision, author, type_, json.loads(recorded))
    if type_ in _CHANGES_SONG and _song_content(after) == _song_content(state):
        # the hint reads what the song keeps, so it is made only for the refusal
        raise BandroomError("NO_CHANGE", "This would change nothing in the song", hint=_unchanged_hint(state, within))
    if type_ in (CLIPS_WRITTEN, TRACK_UPDATED):
        _check_bends(state, after, normalized)
    return Prepared(target, normalized, recorded, after, within)


def _unchanged_hint(state: dict[str, Any], within: Callable[[tuple[Any, ...]], bool] | None) -> str:
    """The hint of a write that changes nothing. A whole list, chart or clip written keeps in place some of what it
    holds that does not play, so a write that leaves those things out can change nothing while they still shape what
    plays: the hint names the kept things the write reached (``within``: the lists, charts and clips the call gives,
    of whose they are) that such a write keeps, by each write's own rule (``views.carried``), whatever the reason they
    do not play, and how they can be taken away: ``unset`` takes a whole list, chart or automation field, but no
    clip's notes (``_unsettable``). Things kept for another reason (a section out of the song, a setting another row
    replaces, a transposition out of range) are replaced by such a write, or refused, and are not named."""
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
_CHANGES_SONG = (CLIPS_WRITTEN, LYRICS_WRITTEN, EXPRESSION_WRITTEN, MIX_SET, STRUCTURE_SET, SONG_INFO_SET, EFFECTS_SET, TRACK_UPDATED)


def _song_content(state: dict[str, Any]) -> dict[str, Any]:
    """The song without the record of who wrote what when: what a change must alter to count as one."""
    clips = {
        track: {section: {k: v for k, v in entry.items() if k not in ("author", "revision")} for section, entry in sections.items()}
        for track, sections in state["clips"].items()
    }
    return {**{k: v for k, v in state.items() if k not in ("revision", "clips", *ANNOTATION_KEYS)}, "clips": clips}


def _require_role(state: dict[str, Any], author: str, allowed: tuple[str, ...], action: str) -> None:
    """Only the main agent and the people in ``allowed`` (the person, the system) make this change (NOT_MAIN)."""
    role = role_of(state, author)
    require(role == "main" or role in allowed, "NOT_MAIN", f"{author} ({role}) may not {action}", hint="Ask the main agent to do this.")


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
    key = _key_value(_string(p, "key", where="key"), "key")
    bpm = _bpm(p.get("bpm"), "bpm")
    ts = parse_time_sig(_string(p, "time_sig", where="time_sig"), where="time_sig")
    template = p.get("template")
    require(template is None or isinstance(template, str), "BAD_PAYLOAD", "template must be a string or null", where="template")
    return None, {"title": title, "key": key, "bpm": bpm, "time_sig": str(ts), "template": template}


# --- song_info_set -------------------------------------------------------------

SONG_INFO_FIELDS = (*SONG_ALWAYS_SET, *SONG_UNSETTABLE, *SONG_PLACED, "unset")
# `unset` also takes away whole lists of things placed on the song's bars (state.SONG_PLACED, TRACK_PLACED), what is kept but not played included.
UNSET_LISTS = "A list given as [] is emptied on the song's bars; unset takes the whole list away, what is kept but not played included."
# Channel mode messages a track may send (CC120-127 but local control, which sets up a device rather than playing music).
MODE_MESSAGES = tuple(MODE_CONTROLLERS)
SMPTE_RATES = (24, 25, 29.97, 30)  # frames per second an SMPTE offset may count in
SEQUENCE_NUMBERS = (0, 65535)  # the lowest and highest sequence number: the SMF meta event FF 00 carries it in two bytes


def _song_info_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any], Reach]:
    """Change song information and its starting values. It reaches the entries of the whole lists it gives."""
    check_argument_names("Song info", p, SONG_INFO_FIELDS)
    _require_role(state, author, ("human",), "change song information")
    lists = set(p) & set(SONG_PLACED)
    song = state["song"]
    out: dict[str, Any] = {}
    if p.get("title") is not None:
        out["title"] = _title(p)
    if p.get("key") is not None:
        out["key"] = _key_value(p["key"], "key")
    if p.get("time_sig") is not None:
        out["time_sig"] = str(parse_time_sig(_string(p, "time_sig", where="time_sig"), where="time_sig"))
    if p.get("bpm") is not None:
        out["bpm"] = _bpm(p["bpm"], "bpm")
    if p.get("copyright") is not None:
        out["copyright"] = _meta_text(p["copyright"], "copyright")
    if p.get("sequence_number") is not None:
        number = p["sequence_number"]
        require_whole(number, *SEQUENCE_NUMBERS, "BAD_META", "sequence_number", where="sequence_number")
        out["sequence_number"] = number
    if p.get("smpte_offset") is not None:
        out["smpte_offset"] = _smpte_offset(p["smpte_offset"])
    unset = _unsets_held(p, song, (*SONG_UNSETTABLE, *SONG_PLACED))
    layout = song_layout(state)
    p = _sent_back(state, layout, song, p, SONG_PLACED)
    for field in ("markers", "cue_points", "texts"):
        if p.get(field) is not None:
            out[field] = _timed_texts(layout, p[field], field)
    out.update(_placed_exclusive(state, layout, p, takes=SONG_ENTRIES, drums=False))
    out = _written_whole(layout, song, out, SONG_PLACED)
    if p.get("synthesizer") is not None and (changed := song_synthesizer(song, p["synthesizer"])):
        out["synthesizer"] = changed
    if unset:
        out["unset"] = unset
    return "song_info", out, lambda key: key[0] == "song" and key[1] in lists


def _unsets_held(p: dict[str, Any], owner: dict[str, Any], names: tuple[str, ...]) -> list[str]:
    """The fields `unset` names (any of ``names``) that ``owner`` (the song or a track) has: those it takes away."""
    return [name for name in _unset(p.get("unset"), names, code="BAD_PAYLOAD", given=p, hint=UNSET_LISTS) if name in owner]


def _written_whole(layout: Layout, owner: dict[str, Any], written: dict[str, Any], placed: tuple[str, ...]) -> dict[str, Any]:
    """What a write gives the song or a track (``owner``): its whole positioned lists (``placed``) joined by what the
    owner keeps but does not play (``_with_not_played``), and without what leaves the owner as it is."""
    out = {**written, **_with_not_played(layout, owner, {k: v for k, v in written.items() if k in placed})}
    return {k: v for k, v in out.items() if owner.get(k, [] if k in placed else None) != v}


def _meta_text(value: Any, where: str) -> str:
    """Text carried by a MIDI meta event: copyright, marker, cue point, text, program or device name. Any text, kept whole:
    a meta event may carry an empty one."""
    require(
        isinstance(value, str),
        "BAD_META",
        f"'{where}' must be text",
        where=where,
        hint="Use unset to take a name or copyright away, or an empty list to remove markers, cue points or texts.",
    )
    return value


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


def _timed_texts(layout: Layout, value: Any, field: str) -> list[dict[str, Any]]:
    """Markers, cue points or texts at positions on the song's bars, in time order: [{bar, beat?, tick?, text}]."""
    return [{**at, "text": _meta_text(item.get("text"), f"{where}.text")} for where, item, at in _positioned(layout, value, field, code="BAD_META", takes=("text",))]


def _placed_exclusive(state: dict[str, Any], layout: Layout, p: dict[str, Any], *, takes: tuple[str, ...], drums: bool) -> dict[str, list[dict[str, Any]]]:
    """The song's or a track's system exclusive and sequencer-specific events, where given. ``takes``: what an entry of
    the owner's list may be; ``drums``: whether the owner is a drum track."""
    out = {}
    if p.get("system_exclusive") is not None:
        out["system_exclusive"] = _system_exclusive(state, layout, p["system_exclusive"], takes=takes, drums=drums)
    if p.get("sequencer_specific") is not None:
        out["sequencer_specific"] = _sequencer_specific(layout, p["sequencer_specific"])
    return out


def _system_exclusive(state: dict[str, Any], layout: Layout, value: Any, *, takes: tuple[str, ...], drums: bool) -> list[dict[str, Any]]:
    """System exclusive messages at positions on the song's bars, in time order: [{bar, beat?, tick?, ...}] with what
    each sends, by name or as the bytes between F0 and F7 (each 0-127), sent as given (``exclusive_entry``).

    MIDI and SMF let a file carry any system exclusive anywhere, reset messages included, so none is refused for
    where it sits; the guide says what one does to what was sent before it."""
    return [
        {**at, **exclusive_entry(state, item, where, takes=takes, drums=drums, sent=_exclusive_bytes)}
        for where, item, at in _positioned(layout, value, "system_exclusive", code="BAD_SYSTEM_EXCLUSIVE", takes=tuple(dict.fromkeys((*takes, *SONG_ENTRIES, *TRACK_ENTRIES))))
    ]


def _exclusive_bytes(value: Any, where: str) -> list[int]:
    return _bytes(value, DATA_BYTE_MIN, DATA_BYTE_MAX, where, "BAD_SYSTEM_EXCLUSIVE", f"Bytes between F0 and F7 are {DATA_BYTE_MIN}-{DATA_BYTE_MAX}; leave F0 and F7 out.")


def _sequencer_specific(layout: Layout, value: Any) -> list[dict[str, Any]]:
    """Sequencer-specific meta events (FF 7F) at positions on the song's bars, in time order: [{bar, ..., data}], the
    bytes after the length (each 0-255, a manufacturer ID first), sent as given."""
    return [
        {**at, "data": _bytes(item.get("data"), 0, BYTE_MAX, f"{where}.data", "BAD_META", f"Give the bytes after the length, the manufacturer ID first, each 0-{BYTE_MAX}.")}
        for where, item, at in _positioned(layout, value, "sequencer_specific", code="BAD_META", takes=("data",))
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


def _named(value: Any, names: Any) -> bool:
    """One of these names (a list or an object given as the name is none of them)."""
    return isinstance(value, str) and value in names


def _positioned(
    layout: Layout,
    value: Any,
    field: str,
    *,
    code: str,
    takes: tuple[str, ...],
    one_per_position: bool = False,
    after_start: bool = False,
    order_hint: str = "",
) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """A list of things placed on the song's bars, each {bar, beat?, tick?, ...}, in time order.

    Returns each item's path, input and normalized address. A list can require
    unique positions, or positions after the start, depending on the field.
    """
    example = f'{{"bar": 9, "{takes[0]}": ...}}'
    require(isinstance(value, list), code, f"'{field}' must be a list", where=field, hint=f"For example [{example}]; an empty list removes them.")
    require(layout.total_bars > 0 or not value, "NO_STRUCTURE", f"'{field}' needs the song's structure", where=field, hint="Nothing was written. set_structure writes the song's sections.")
    out: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for i, item in enumerate(value):
        if item is SENT_BACK:
            continue
        where = f"{field}[{i}]"
        extra = unknown_names(item, (*POSITION_FIELDS, *takes)) if isinstance(item, dict) else []
        require(
            isinstance(item, dict) and not extra,
            code,
            f"Each entry of '{field}' takes {', '.join(POSITION_FIELDS)} and {', '.join(takes)}" + (f", not {', '.join(map(repr, extra))}" if extra else ""),
            where=where,
            hint=f"For example {example}.",
        )
        position = _song_position(layout, item, where=where, code=code)
        if out:
            _, before, at = out[-1]
            last = song_position_key(at)
            in_order = position > last or position == last and not one_per_position
        else:
            in_order = not after_start or position > FIRST_POSITION
        require(
            in_order,
            code,
            f"'{field}' must be in time order" + (", one per position" if one_per_position else "") + (", after the start of the song" if after_start else ""),
            where=where,
            hint=f"List them from first to last. {order_hint}".strip(),
        )
        out.append((where, item, packed_address(position)))
    return out


def _with_not_played(
    layout: Layout, owner: dict[str, Any], written: dict[str, list[dict[str, Any]]]
) -> dict[str, list[dict[str, Any]]]:
    """Whole lists of things placed on the song's bars, written for the song, a track (``owner``), as
    they will be kept.

    A written list replaces what the owner has on the song's bars as this call leaves them. What it keeps but does not
    play (``Layout.not_played``) was out of the write's reach, so it stays, in time order, until the song has that place again
    or the list is taken away whole.
    """
    return {
        field: sorted(
            [*entries, *(item for item in owner.get(field, []) if layout.not_played(item))], key=song_position_key
        )
        for field, entries in written.items()
    }


def _taken_back(given: list[Any], kept: list[Any]) -> list[bool]:
    """The one rule of a whole write over what is kept but not played, for lists and clips alike: a part given (each by
    what it is) that is a kept part is that part sent back as read, one for one; the kept parts not sent back stay.
    Gives, for each part given, whether it is a kept one sent back."""
    matcher = OneForOne((part, n) for n, part in enumerate(kept))
    return [matcher.take(part)[0] for part in given]


def _sent_back(
    state: dict[str, Any], layout: Layout, owner: dict[str, Any], given: dict[str, Any], fields: tuple[str, ...]
) -> dict[str, Any]:
    """What a call gives, its whole lists ``fields`` without the entries that are, as they stand, what the song, a track or
    the structure (``owner``) keeps but does not play (``_taken_back``): a list sent back as read keeps them, as
    ``_with_not_played`` does. The rest are checked as newly written entries."""
    out = dict(given)
    names = track_names_by_id(state)
    for field in fields:
        kept = [shown_entry(written_entry(item), names) for item in owner.get(field) or [] if layout.not_played(item)]
        if kept and isinstance(given.get(field), list):
            sent = _taken_back([entry_identity(item) for item in given[field]], [entry_identity(item) for item in kept])
            # each entry stays at the place it was given, so a refusal names it by its index in the call
            out[field] = [SENT_BACK if back else item for item, back in zip(given[field], sent)]
    return out


class _SentBack:
    """An entry of a written list that is a kept one sent back as read (``_sent_back``): in its place, not checked."""

    def __repr__(self) -> str:
        return "SENT_BACK"


SENT_BACK = _SentBack()


def _song_position(layout: Layout, item: dict[str, Any], *, where: str, code: str) -> tuple[int, int, int]:
    """A bar, beat and tick inside the song."""
    total = layout.total_bars
    bar, (beat, tick) = item.get("bar"), beat_and_tick(item)
    require_whole(bar, 1, total, code, f"{where}.bar", where=f"{where}.bar", hint=f"Bars are counted over the whole song, which has {total}.")
    row = layout.bars[shifted(bar, 1, 0)]
    # which beats and ticks the bar has is its signature's (``TimeSig``); the check names the field and gives the hint
    require_whole(beat, *row.time_sig.beats, code, f"{where}.beat", where=f"{where}.beat", hint="Leave beat out for the first beat.")
    low, high = row.time_sig.ticks
    require_whole(
        tick, low, high, code, f"{where}.tick", where=f"{where}.tick",
        hint=f"tick places it between beats: {low}-{high} ticks after the beat ({row.beat_ticks} to a beat here). Leave it out to be on the beat.",
    )
    return bar, beat, tick


def _unset(value: Any, allowed: tuple[str, ...], *, code: str, hint: str, given: dict[str, Any] | None = None, where: str = "unset") -> list[str]:
    """What ``unset`` names, for every tool that takes it: names from ``allowed``. With ``given``, none may also be
    given a new value in the same call."""
    if value is None:
        return []
    require(isinstance(value, list) and all(_named(name, allowed) for name in value), code, f"'unset' takes a list of: {', '.join(allowed)}", where=where, hint=hint)
    both = [name for name in value if given is not None and given.get(name) is not None]
    require(not both, code, f"{', '.join(both)} cannot be set and unset at once", where=where)
    return sorted(set(value))


def _title(p: dict[str, Any]) -> str:
    """The song's title, the name of the MIDI file's first track: any text, kept whole."""
    return _string(p, "title", where="title")


def _bpm(value: Any, where: str) -> int | float:
    require(
        fits_midi(value),
        "BAD_TEMPO",
        f"bpm must be a number a MIDI file's tempo can hold, from about 3.58 to 60,000,000, got {value!r}",
        where=where,
        hint="bpm is quarter notes per minute.",
    )
    return value


def _name(value: Any, *, code: str, what: str, where: str) -> str:
    """A track's or section's name: any text but empty, kept whole. Tools call the track or section by it."""
    require(isinstance(value, str) and value != "", code, f"A {what} needs a name, got {value!r}", where=where, hint="Any text but empty: Piano, Lead Vox, Verse 1.")
    return value


def _track_name(p: dict[str, Any], key: str) -> str:
    return _name(p.get(key), code="BAD_TRACK", what="track", where=key)


def _key_value(value: Any, where: str) -> str:
    require(value in KEYS, "BAD_KEY", f"Unknown key {value!r}", where=where, hint=f"Use one of: {' '.join(KEYS)}.")
    return value


def _refit_clips(state: dict, layout: Layout, copies: dict, rewritten: dict, *, revision: int, author: str | None) -> dict:
    """Update compiled hashes and record any concrete address or content edits."""
    out: dict[str, Any] = {}
    for track, by_section in sorted(state["clips"].items()):
        sources = {name: name for name in by_section}
        sources.update({name: source for name, source in copies.items() if source in by_section})
        for name, source in sorted(sources.items()):
            if name not in layout.grids:
                continue
            entry = by_section[source]
            clip = rewritten.get((track, name), {**entry["clip"], "section": name})
            compiled = _compiled_clip(layout, clip, where=clip_label(track, name))
            changed = {field: value for field, value in compiled.items() if field != "clip" and value != entry[field]}
            if (track, name) in rewritten:
                changed.update(clip=clip, revision=revision)
                if author is not None:
                    changed["author"] = author
            if changed:
                out.setdefault(track, {})[name] = changed
    return out


def _compiled_clip(layout: Layout, clip: dict, *, where: str) -> dict:
    compiled = layout.compile_clip(clip, where=where)
    return {"clip": clip, "compiled_hash": compiled.hash, "compiler": compiled.compiler}


# --- library_added --------------------------------------------------------


def _library_added(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require_role(state, author, ("human", "system"), "add library items")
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
    refuse_unknown(body, (*PATCH_FIELDS, "name", "range", "soundfont", "resource"), "BAD_PAYLOAD", "instrument fields", where="body")
    check_patch(body, code="BAD_PAYLOAD", where="body")
    require(isinstance(body.get("name", ""), str), "BAD_PAYLOAD", "Instrument 'name' must be text", where="body.name")
    if "soundfont" in body:
        font = body["soundfont"]
        require(
            isinstance(font, str) and is_soundfont_name(font),
            "BAD_PAYLOAD",
            "Instrument 'soundfont' must be a soundfont's path inside Resources/, such as 'piano/Grand.sf2'",
            where="body.soundfont",
        )
    if "resource" in body:
        # the soundfont the sound is played from, as it was when chosen: its path and content (``core.tracks``)
        kept = body["resource"]
        require(isinstance(kept, dict) and set(kept) == {"soundfont", "sha256"}, "BAD_PAYLOAD",
                "Instrument 'resource' must be {soundfont, sha256}", where="body.resource")
        require(isinstance(kept["soundfont"], str) and is_soundfont_name(kept["soundfont"]) and kept["soundfont"] == body.get("soundfont", kept["soundfont"]),
                "BAD_PAYLOAD", "Instrument 'resource.soundfont' must be the path of the soundfont it is played from", where="body.resource.soundfont")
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


# --- structure_set ---------------------------------------------------------


SECTION_UNSETTABLE = ("time_sig_changes", "bpm", "key", "chords", "pedal_lifts")
STRUCTURE_FIELDS = {
    "sections": [{"name": None, "bars": None, "written_bars": None, "copy_of": None, "time_sig": None,
                  "time_sig_changes": [{"bar": None, "time_sig": None}], "bpm": None, "key": None, "chords": None, "unset": None}],
    "occurrences": [{"section": None, "id": None, "start_bar": None, "bars": None}],
    "occurrence_settings": [{
        "occurrence": {"id": None, "last": None},
        **OCCURRENCE_SHAPES,
        "unset": None,
    }],
    "time_sig_resolution": [{"section": None, "choice": None}],
}


def _check_structure_names(value: Any, fields: Any, where: str = "") -> None:
    """Check every object's names before reading any values."""
    if isinstance(fields, dict) and isinstance(value, dict):
        check_argument_names(where or "Song structure", value, fields, where=where)
        for field in value:
            _check_structure_names(value[field], fields[field], f"{where}.{field}" if where else field)
    if isinstance(fields, list) and isinstance(value, list):
        for i, item in enumerate(value):
            _check_structure_names(item, fields[0], f"{where}[{i}]")


def _structure_rows(p: dict[str, Any], field: str, *, code: str = "BAD_PAYLOAD") -> list[dict[str, Any]]:
    rows = p.get(field, [])
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), code, f"{field} must be a list of objects", where=field)
    return rows


def _structure_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any], Reach]:
    """The structure as the call leaves it, and what kept things of the song before it the call reached (``Reach``,
    from the sections and occurrences as resolved here): the time signature changes and chords of the sections its rows
    name, and the occurrence settings it gives."""
    _check_structure_names(p, STRUCTURE_FIELDS)
    _require_role(state, author, ("human",), "change the song structure")
    current = state.get("structure") or {"sections": {}, "occurrences": [], "occurrence_settings": []}
    rows = _structure_rows(p, "sections")
    sections, edits, copies, named = _section_edits(state, current, rows)
    given_order = _structure_rows(p, "occurrences") if "occurrences" in p else current["occurrences"]
    require(bool(given_order), "BAD_PAYLOAD", "occurrences must be a non-empty list", where="occurrences",
            hint='Give the playing order, for example [{"section": "A", "id": null}] with section A defined in sections.')
    order = []
    for i, row in enumerate(given_order):
        where = f"occurrences[{i}]"
        given = row.get("section")
        name = find_name(edits, given) or find_name(sections, given)
        if name is None:
            hint = f"Use one of: {', '.join(sorted(sections))}, or define a section in sections." if sections else "Define a section in sections."
            raise BandroomError("BAD_SECTION", f"Unknown section {given!r}", where=f"{where}.section", hint=hint)
        require("id" in row, "BAD_SECTION", "An occurrence needs an id", where=f"{where}.id",
                hint="Copy the id from get_state, or use null to insert a new occurrence.")
        # read as a key from here on (``order_index``, ``_renamed``): its shape first, which id it is below
        require(row["id"] is None or isinstance(row["id"], str), "BAD_SECTION", f"An occurrence id is text or null, got {row['id']!r}",
                where=f"{where}.id", hint="Copy an id for this section from get_state, or use null to insert.")
        order.append({"section": name, "id": row["id"]})
    played = order_index(order).present  # the sections the new order plays
    renamed = _renamed(copies, current["occurrences"], order)
    for source, successor in renamed.items():
        if source in edits:  # the leaving section's own row: the copy taking its place carries any change
            row = edits.pop(source)
            named.pop(source, None)
            where = next(f"sections[{i}]" for i, given in enumerate(rows) if given is row)
            _leaving_row(source, successor, row, sections[source], current["sections"][source], where)
        del sections[source]
    for name in edits:
        require(name in current["sections"] or name in renamed.values() or name in played,
                "BAD_SECTION", f"New section {name!r} must appear in occurrences", where="sections")
    for i, name in enumerate(edits):
        section = sections[name]
        source = copies.get(name)
        if name in renamed.values():
            section["id"] = current["sections"][source]["id"]
        else:
            section.setdefault("id", f"{revision}.{i}")

    settings = settings_by_selector(current["occurrence_settings"])
    for source, name in renamed.items():
        if ("last", source) in settings:
            settings["last", name] = settings.pop(("last", source))
    stored = settings_rows(settings)  # the settings as the song keeps them, before the call's rows apply
    active = order_index(current["occurrences"]).sections
    inserted = 0
    seen = set()
    for i, row in enumerate(order):
        name, id_ = row["section"], row["id"]
        section_id = sections[name]["id"]
        where = f"occurrences[{i}].id"
        if id_ is None:
            inserted += 1
            id_ = row["id"] = new_occurrence_id(section_id, revision, inserted)
        else:
            require(occurrence_section_id(id_) == section_id and (id_ in active or ("id", id_) in settings),
                    "BAD_SECTION", f"Unknown occurrence id {id_!r} for section {name!r}", where=where,
                    hint="Copy an id for this section from get_state, or use null to insert.")
        require(id_ not in seen, "BAD_SECTION", f"Occurrence id {id_!r} is given twice", where=where,
                hint="Use each id once. Use null to insert another occurrence.")
        seen.add(id_)

    payload = {"sections": sections, "occurrences": order}
    if copies:
        payload["copy_of"] = copies
    if renamed:
        payload["renamed"] = renamed
    # Use the proposed arrangement on both sides. Retain the original authored
    # items until the signature edit has been resolved.
    original = {name: current["sections"].get(copies.get(name, name)) for name in sections}
    comparable = {
        name: _with_form({**(original[name] or section), "id": section["id"]}, section)
        for name, section in sections.items()
    }
    # The meter an appended address had is the ending the stored settings put on that occurrence, laid on the
    # proposed order: none where they put no ending there.
    endings = {o.id: o.appended_time_sig for o in layout_of({**payload, "sections": comparable, "occurrence_settings": stored}).occurrences}
    positions = _occurrence_settings(payload, settings, _structure_rows(p, "occurrence_settings"))
    old_structure = {**payload, "sections": comparable}
    old_layout = layout_of(old_structure)
    proposed = layout_of(payload)
    changed = {
        name for name in edits if original[name] is not None
        and (sections[name]["time_sig"], sections[name].get("time_sig_changes", [])) !=
            (original[name]["time_sig"], original[name].get("time_sig_changes", []))
    }
    losses = signature.find_losses(state, old_layout, proposed, old_structure, changed, copies, endings)
    rebarring = _resolved(state, author, p, edits, changed, _signature_resolution(p, sections), losses) == "rebar"
    if rebarring:
        rewritten = signature.rebar(state, payload, settings, set(edits))
    else:
        rewritten = signature.delete_losses(state, payload, losses, settings)
        if losses:
            payload["deleted"] = [loss.path for loss in losses]
        for name in changed:
            removed: dict[int, set[int]] = {}
            for loss in losses:
                if loss.section == name and loss.field == "chords":
                    removed.setdefault(loss.place.index, set()).add(loss.index)
            signature.resize_chords(sections[name], old_layout.grids[name], proposed.grids[name], removed)
        for name, edit in edits.items():
            if "chords" not in edit:
                continue
            section = sections[name]
            if name in changed and _same_chords(name, edit["chords"], original[name]):  # the chart as read: kept as resized
                continue
            text = _section_chords(name, edit["chords"], section, name in played)
            if text:
                section["chords"] = text
            else:
                section.pop("chords", None)
        gone: dict[tuple[tuple[str, str], str], set[int]] = {}
        for loss in losses:
            if loss.selector is not None:
                gone.setdefault((loss.selector, loss.field), set()).add(loss.index)
        _write_occurrence_positions(proposed, settings, positions, settings_by_selector(stored), gone)
    payload["occurrence_settings"] = settings_rows(settings)
    layout = layout_of(payload)
    if rebarring:
        signature.remap_song_positions(state, payload, old_layout, layout)
        warnings = [
            f"Review tag {name} after rebar." for name in sorted(live_tags(state))
            if signature.tag_coverage(state, old_layout, state["tags"][name]["location"])
            != signature.tag_coverage({"structure": payload}, layout, state["tags"][name]["location"])
        ]
        if warnings:
            payload["warnings"] = warnings
    else:
        signature.return_song_positions(state, payload, song_layout(state), layout)
    compiled = _refit_clips(state, layout, copies, rewritten, revision=revision, author=author if not rebarring else None)
    if compiled:
        payload["clips"] = compiled
    given_lists = (("signature", "time_sig_changes"), ("chord", "chords"))
    parts: set[tuple[Any, ...]] = {
        (kind, current["sections"][named[name]]["id"]) for name, row in edits.items() if name in named for kind, field in given_lists if field in row
    }
    parts |= {
        ("settings", *selector_identity({kind: value}, sections), field)
        for (kind, value), (row, *_) in positions.items() for field in OCCURRENCE_FIELDS if field in row
    }
    return "structure", payload, lambda key: key[:2] in parts or key[:4] in parts


def _with_form(section: dict[str, Any], form: dict[str, Any]) -> dict[str, Any]:
    """A section with the bars, written and played, of another."""
    out = dict(section)
    set_form(out, "bars", form["bars"], written_of(form))
    return out


def _rebar_takes(p: dict, edits: dict, changed: set[str]) -> bool:
    """Whether rebar can run on this request: it edits only signatures, of sections whose signature it changes."""
    return (set(p) <= {"sections", "time_sig_resolution"} and bool(edits) and edits.keys() <= changed
            and all(set(row) <= {"name", "time_sig", "time_sig_changes", "unset"} and row.get("unset", ["time_sig_changes"]) == ["time_sig_changes"] for row in edits.values()))


def _signature_resolution(p: dict, sections: dict) -> tuple[str, list[str]] | None:
    """The choice a request makes for what its signatures would take away (``time_sig_resolution``), and the sections it
    names: one choice, each section once. None when it makes none."""
    names: list[str] = []
    choices = set()
    for row in _structure_rows(p, "time_sig_resolution", code="BAD_TIME_SIG"):
        name = find_name(sections, row.get("section"))
        choice = row.get("choice")
        require(name is not None and name not in names and choice in _RESOLUTION_CHOICES,
                "BAD_TIME_SIG", "Each resolution must name a different section of the song and choose delete or rebar", where="time_sig_resolution")
        names.append(name)
        choices.add(choice)
    if not names:
        return None
    require(len(choices) == 1, "BAD_TIME_SIG", "Every resolution of a request makes the same choice", where="time_sig_resolution")
    return choices.pop(), sorted(names)


_RESOLUTION_CHOICES = ("delete", "rebar")


def _resolution_choices(p: dict, edits: dict, changed: set[str], lost: dict[str, tuple[list[str], set[str]]]) -> dict[str, list[str]]:
    """Each choice that can run on the whole request as it stands, with the sections a resent request names for it,
    decided once for the refusal, its hint and the resent request alike. Delete runs when something is lost (``lost``:
    each section that loses something, what, and the tracks of it the author may not write) and the author may delete
    all of it; it names every section that loses something. Rebar runs when the request edits only signatures
    (``_rebar_takes``), whether or not anything is lost; it names every section the request edits."""
    out: dict[str, list[str]] = {}
    if lost and not any(denied for _, denied in lost.values()):
        out["delete"] = sorted(lost)
    if _rebar_takes(p, edits, changed):
        out["rebar"] = sorted(edits)
    return out


def _resolved(state: dict, author: str, p: dict, edits: dict, changed: set[str], resolution: tuple[str, list[str]] | None,
              losses: list[signature.Loss]) -> str | None:
    """How the request is recorded with what it would lose (``losses``): with the choice it makes ("delete" or "rebar"),
    or None when it makes none and nothing is lost. Each answer is read from one record: what each section would lose,
    and the tracks of that the author may not write.

    A choice that cannot run as it is written is refused, changing nothing, in this order: a delete naming a section that
    loses nothing, or a rebar on a request it does not take or not naming every section the request edits, is
    ``BAD_TIME_SIG``; a delete naming a section where it would take away an item on a track the author may not write is
    ``NOT_OWNER``. Then what would be lost without being confirmed is asked about: all of it when the request makes no
    choice, and in each section a delete does not name; rebar loses nothing. Asking refuses the request, changing
    nothing, with what the song as it stands would lose, section by section, and for each section the choices that can
    run on the whole request (``_resolution_choices``), for the whole request to be sent again."""
    blocked = set()
    for track in {loss.track for loss in losses if loss.track is not None}:
        try:
            require_owner(author, track, state["tracks"][track], person_may=True)
        except BandroomError:
            blocked.add(track)
    lost: dict[str, tuple[list[str], set[str]]] = {}
    for loss in losses:
        paths, unwritable = lost.setdefault(loss.section, ([], set()))
        paths.append(loss.path)
        if loss.track in blocked:
            unwritable.add(loss.track)
    choices = _resolution_choices(p, edits, changed, lost)
    unconfirmed = set(lost)
    if resolution is not None:
        choice, names = resolution
        hint = _choices_hint(choices) if choices else None
        if choice == "delete":
            require(set(names) <= set(lost), "BAD_TIME_SIG", "Delete names only sections that lose something", where="time_sig_resolution", hint=hint)
            denied = sorted({track for name in names for track in lost[name][1]})
            require(not denied, "NOT_OWNER", f"Cannot delete items on {', '.join(denied)}", where="time_sig_resolution",
                    hint=f"{hint} Or have an authorized editor delete the items." if hint
                    else "Have an authorized editor delete the items, or change the request.")
            unconfirmed -= set(names)
        else:
            require(names == choices.get(choice), "BAD_TIME_SIG", "Rebar takes only signature edits, each paired with a rebar choice",
                    where="time_sig_resolution", hint=hint)
            unconfirmed = set()
    if not unconfirmed:
        return resolution[0] if resolution else None
    named = sorted(set(lost) | {section for sections in choices.values() for section in sections})
    affected = [{"section": section, "items": lost[section][0] if section in lost else [],
                 "choices": [c for c in _RESOLUTION_CHOICES if section in choices.get(c, [])]} for section in named]
    blocked_text = ", ".join(sorted(blocked))
    if choices:
        hint = (f"{_choices_hint(choices)} "
                + (f"Delete is not offered: it needs the right to write {blocked_text}. " if blocked else "")
                + "If you don't resend, the song stays as it is. See get_guide('structure').")
    else:
        hint = (f"No choice can run on this request as it is: deleting needs the right to write {blocked_text}, "
                "and rebar takes a request that only edits section signatures. Ask an authorized editor to delete the items, "
                "or change the request. The song stays as it is. See get_guide('structure').")
    raise BandroomError("TIME_SIG_RESOLUTION_REQUIRED", "The new time signatures would leave items without a position",
                        where="time_sig_resolution", hint=hint, affected=affected)


def _choices_hint(choices: dict[str, list[str]]) -> str:
    """How to resend a request with one of the choices that run on it (``_resolution_choices``)."""
    said = {
        "delete": "delete removes the listed items, and what stays keeps its written bar, beat and tick and can sound at new times if the beat unit changes",
        "rebar": "rebar redraws the barlines and keeps the sound",
    }
    return ("Resend the same request with time_sig_resolution making one choice for each section listed for it: "
            + "; ".join(f"{choice} for {', '.join(sections)} ({said[choice]})" for choice, sections in choices.items()) + ".")


def _section_edits(state: dict[str, Any], current: dict[str, Any], rows: list[dict[str, Any]]) -> tuple[dict, dict, dict, dict]:
    """The sections as the rows leave them, each row by the name it edits, the copies by their source, and the section
    each row's name named before the change, where it named one (``named``)."""
    previous = current["sections"]
    sections = {name: dict(section) for name, section in previous.items()}
    edits, copies, named = {}, {}, {}
    for i, row in enumerate(rows):
        where = f"sections[{i}]"
        given = _name(row.get("name"), code="BAD_SECTION", what="section", where=f"{where}.name")
        existing = find_name(previous, given)
        source = find_name(previous, row.get("copy_of"))
        name = existing or given
        if "copy_of" in row:
            require(source is not None and (existing is None or existing == source != given),
                    "BAD_SECTION", f"Section {given!r} cannot copy {row['copy_of']!r}; copies need a new name or a respelling of the source", where=f"sections.{given}.copy_of",
                    hint="Use copy_of with a new name and a stored source section, or leave it out when editing an existing section.")
            name = given
            copies[name] = source
        require(find_name(edits, name) is None, "BAD_PAYLOAD", f"Section {name!r} is edited twice", where=where)
        section = dict(previous.get(source or existing, {}))
        if source is not None:
            section.pop("id")
        unset = _unset(row.get("unset"), SECTION_UNSETTABLE, code="BAD_PAYLOAD", given=row, hint=UNSET_LISTS)
        for field in unset:
            section.pop(field, None)
        set_form(section, "bars", *_form_value(row, "bars", section, low=1, where=where))
        section.setdefault("time_sig", state["song"]["time_sig"])
        if "time_sig" in row:
            section["time_sig"] = str(parse_time_sig(row["time_sig"], where=f"{where}.time_sig"))
        if "time_sig_changes" in row:
            changes = _signature_changes(row["time_sig_changes"], section, where=f"{where}.time_sig_changes")
            hold(section, "time_sig_changes", changes)
        if "bpm" in row:
            section["bpm"] = _bpm(row["bpm"], f"{where}.bpm")
        if "key" in row:
            section["key"] = _key_value(row["key"], f"{where}.key")
        sections[name] = section
        edits[name] = row
        if existing is not None:
            named[name] = existing
    return sections, edits, copies, named


def _signature_changes(value: Any, section: dict[str, Any], *, where: str) -> list[dict[str, Any]]:
    require(isinstance(value, list), "BAD_TIME_SIG", "time_sig_changes must be a list", where=where)
    bars = section["bars"]
    kept = [row for row in section.get("time_sig_changes", []) if beyond_bars(section, row["bar"])]
    sent = _taken_back([same_value(row) for row in value], [same_value(row) for row in kept])
    out = {row["bar"]: row for row in kept}
    for row, back in zip(value, sent):
        if back:
            continue
        require(isinstance(row, dict), "BAD_TIME_SIG", "Each change needs bar and time_sig", where=where)
        bar = row.get("bar")
        require_whole(bar, 2, bars, "BAD_TIME_SIG", "bar", where=where)
        require(bar not in out, "BAD_TIME_SIG", f"Two time signature changes at bar {bar}", where=where)
        out[bar] = {"bar": bar, "time_sig": str(parse_time_sig(row.get("time_sig"), where=where))}
    return [out[bar] for bar in sorted(out)]


def _renamed(copies: dict[str, str], before: list[dict[str, Any]], after: list[dict[str, Any]]) -> dict[str, str]:
    """A respelling takes the identity first, otherwise the first entering copy of a leaving section."""
    was, now = order_index(before).present, order_index(after).present
    renamed = {source: name for name, source in copies.items() if name_key(name) == name_key(source)}
    for row in after:
        name = row["section"]
        if (source := copies.get(name)) in was and source not in now:
            renamed.setdefault(source, name)
    return renamed


def _leaving_row(source: str, successor: str, row: dict[str, Any], edited: dict[str, Any], stored: dict[str, Any], where: str) -> None:
    """A row for a section that leaves the order while a copy of it takes its place (``_renamed``): taken as that section
    sent back as read, and refused, changing nothing, if it would change the section (``edited``: as the row leaves it),
    since the copy carries the section on."""
    same = edited == stored and ("chords" not in row or _same_chords(source, row["chords"], stored))
    require(same, "BAD_SECTION", f"Section {source!r} leaves the order and {successor!r} takes its place, so it cannot change here",
            where=where, hint=f"Write the change on {successor!r}; send {source!r} as read or leave it out.")


def _same_chords(name: str, value: Any, section: dict[str, Any]) -> bool:
    """Whether the chords a row gives a section are the chart it keeps, bar for bar (refused unless text): the one test
    of a chart sent back as read, for a section out of the song order and for one leaving it."""
    require(isinstance(value, str), "BAD_CHORDS", "Chords must be text", where=f"chords.{name}")
    return chord_bars(value) == chord_bars(section.get("chords"))


def _section_chords(name: str, value: Any, section: dict[str, Any], active: bool) -> str:
    where = f"chords.{name}"
    if not active:
        require(_same_chords(name, value, section), "BAD_SECTION", f"Section {name!r} is not in the song order", where=where)
        return section.get("chords", "")
    require(isinstance(value, str), "BAD_CHORDS", "Chords must be text", where=where)
    bars = section["bars"]

    def parts(chart: list[list[str]]) -> tuple[list[list[str]], list[list[str]]]:
        # the bars the section plays, and those past them (``beyond_bars``, as ``views.classified`` marks them kept)
        return ([chords for n, chords in enumerate(chart, 1) if not beyond_bars(section, n)],
                [chords for n, chords in enumerate(chart, 1) if beyond_bars(section, n)])

    (played, given_past), kept = parts(chord_bars(value)), parts(chord_bars(section.get("chords")))[1]
    # bars past the section's are only the kept ones sent back as read
    require(given_past == kept[:len(given_past)],
            "BAD_CHORDS", f"Section {name} has {bars} bars, but its chords cover {len(played) + len(given_past)}", where=where,
            hint="'|' separates bars. Give at most one group of chords per bar.")
    grid = section_grid(section)
    for n, chords in enumerate(played, 1):
        beats = grid.time_sig(n).numerator
        require(chord_intervals(chords, beats) is not None, "BAD_CHORDS",
                f"Bar {n} of section {name}: the chords' beats must be given for every chord and add up to {beats}, got '{' '.join(chords)}'",
                where=f"{where}.bar{n}", hint="Leave beats out for equal shares, or give beats for every chord. Use G7 for a chord name and G:7 for a duration.")
    # a chart written whole replaces the bars the section plays and keeps those past them
    result = [*played, *([[]] * (bars - len(played))), *kept] if kept else played
    return chord_text(result)


def _form_value(given: dict[str, Any], played: str, before: dict[str, Any] | None, *, low: int, where: str,
                hint: str | None = None) -> tuple[int, int]:
    """A form value's two numbers: how many of it play (``played``) and how many are written (``WRITTEN``). What plays
    stays inside what is written: given one number, the other moves only as far as needed; given both, playing more
    than is written is refused."""
    written = WRITTEN[played]
    was_played = before.get(played) if before else None
    was_written = written_of(before, played) if before else None
    if played in given:
        require_whole(given[played], low, None, "BAD_SECTION", played, where=f"{where}.{played}", hint=hint)
    if written in given:
        require_whole(given[written], max(low, 1), None, "BAD_SECTION", written, where=f"{where}.{written}", hint=hint)
    if played in given and written in given:
        require(given[played] <= given[written], "BAD_SECTION", f"{played} {given[played]} is more than the {given[written]} written",
                where=f"{where}.{played}",
                hint=f"{played} is how much of what is written plays. Give {written} at least {played}, or give one of them and the other follows.")
        return given[played], given[written]
    if played in given:
        number = given[played]
        return number, number if was_written is None else max(was_written, number)
    if written in given:
        number = given[written]
        return number if was_played is None else min(was_played, number), number
    require_whole(was_played, low, None, "BAD_SECTION", played, where=f"{where}.{played}", hint=hint)
    return was_played, was_written


def _occurrence_settings(structure: dict, settings: dict, written: list[dict]) -> dict:
    """Apply form settings and defer positioned writes until after grid losses are resolved."""
    sections = structure["sections"]
    index = order_index(structure["occurrences"])
    active = index.sections
    names_by_id = section_names_by_id(sections)
    pending = {}
    for i, row in enumerate(written):
        where = f"occurrence_settings[{i}]"
        selector = row.get("occurrence")
        require(isinstance(selector, dict) and len(selector) == 1, "BAD_PAYLOAD", "occurrence takes exactly id or last",
                where=f"{where}.occurrence", hint='Give {"id": "<occurrence id>"} or {"last": "<section name>"}.')
        kind, value = selector_key(selector)
        selector_where = f"{where}.occurrence.{kind}"
        hint = "Use a section name from get_state for last." if kind == "last" else "Use an occurrence id from get_state."
        require(isinstance(value, str) and value != "", "BAD_SECTION", f"{kind} must be non-empty text",
                where=selector_where, hint=hint)
        if kind == "last":
            value = find_name(sections, value)
        name = selector_section({kind: value}, names_by_id)
        present = name in index.present if kind == "last" else value in active
        key = kind, value
        require(name is not None and (present or key in settings), "BAD_SECTION", f"Unknown occurrence {selector!r}",
                where=selector_where, hint=hint)
        require(key not in pending, "BAD_PAYLOAD", f"Occurrence {selector!r} is edited twice", where=f"{where}.occurrence",
                hint="Put all edits for this selector in one row.")
        before = settings.get(key, {})
        unset = _unset(row.get("unset"), OCCURRENCE_FIELDS, code="BAD_PAYLOAD", given=row, hint=UNSET_LISTS)
        pending[key] = (row, unset, present, where)
        after = settings[key] = {k: v for k, v in before.items() if k not in unset or k in OCCURRENCE_POSITIONED}
        section = sections[name]
        if not present:
            require(all(_setting_identity(k, row[k]) == _setting_identity(k, before.get(k)) for k in OCCURRENCE_FIELDS if k in row),
                    "BAD_SECTION", "An absent occurrence takes unchanged settings or unset", where=where)
            continue
        if "transpose" in row:
            value = row["transpose"]
            require(is_whole(value), "BAD_PAYLOAD", "transpose must be an integer", where=f"{where}.transpose",
                    hint="Give a whole number of semitones, such as 1, -2 or 0.")
            after["transpose"] = value
        if "repeat_bars" in row:
            repeat = row["repeat_bars"]
            if isinstance(repeat, dict) and same_value(repeat) == same_value(before.get("repeat_bars")):
                repeat = before["repeat_bars"]  # sent back as read (1 or 1.0 alike): the repeat as the song keeps it
            else:
                at = f"{where}.repeat_bars"
                require(isinstance(repeat, dict), "BAD_SECTION", "repeat_bars must be an object", where=at,
                        hint="Give from_bar, to_bar and count.")
                written = written_of(section)
                require_whole(repeat.get("from_bar"), 1, written, "BAD_SECTION", "from_bar", where=f"{at}.from_bar",
                              hint="Give the first bar of the range within the section.")
                require_whole(repeat.get("to_bar"), repeat["from_bar"], written, "BAD_SECTION", "to_bar", where=f"{at}.to_bar",
                              hint="Give the final bar of the range, from from_bar through the end of the section.")
                count, total = _form_value(repeat, "count", before.get("repeat_bars"), low=1, where=at,
                                           hint="Give the total number of traversals, including the first.")
                repeat = {"from_bar": repeat["from_bar"], "to_bar": repeat["to_bar"], **form_fields("count", count, total)}
            after["repeat_bars"] = repeat
        if "appended_bars" in row:
            appended = row["appended_bars"]
            at = f"{where}.appended_bars"
            require(isinstance(appended, dict), "BAD_SECTION", "appended_bars must be an object", where=at,
                    hint='Give the number of bars to append, for example {"bars": 1}.')
            bars, written = _form_value(appended, "bars", before.get("appended_bars"), low=0, where=at,
                                        hint="Give how many bars to append and play, or use unset to take away the appended bars.")
            require(written >= 1, "BAD_SECTION", "Appended bars need at least one written bar", where=f"{at}.bars",
                    hint="Give at least one bar, or use unset to take away the appended bars.")
            # a signature given is the one stored; left out, the row's own stays, or a new ending takes the section's
            # last played bar's
            if "time_sig" in appended:
                signature = str(parse_time_sig(appended["time_sig"], where=f"{at}.time_sig"))
            else:
                signature = before.get("appended_bars", {}).get("time_sig") or str(section_grid(section).time_sig(section["bars"]))
            after["appended_bars"] = {**form_fields("bars", bars, written), "time_sig": signature}
    structure["occurrence_settings"] = settings_rows(settings)
    return pending


def _write_occurrence_positions(layout: Layout, settings: dict, pending: dict, stored: dict, gone: dict) -> None:
    """Write the call's lists of positioned entries, once what the meter takes away is settled: each against its list as
    the song kept it (``stored``), with the entries deleted from it (``gone``: their indexes there)."""
    for (kind, value), (row, unset, present, where) in pending.items():
        key = kind, value
        fields = settings[key]
        for field in OCCURRENCE_POSITIONED:
            if field in unset:
                fields.pop(field, None)
            elif present and field in row:
                occurrence = settings_occurrence(layout, {kind: value})
                previous = stored.get(key, {}).get(field, [])
                hold(fields, field, _occurrence_list(occurrence, field, row[field], previous, gone.get((key, field), set()), f"{where}.{field}"))


def _setting_identity(field: str, value: Any) -> Any:
    """An occurrence setting by value: a list of positioned entries entry by entry (``entry_identity``), any other
    setting as itself."""
    if field in OCCURRENCE_POSITIONED and isinstance(value, list):
        return [entry_identity(item) for item in value]
    return same_value(value)


def _occurrence_position(item: dict[str, Any], *, code: str, where: str) -> dict[str, int]:
    require(("bar" in item) != ("appended_bar" in item) and not ("appended_bar" in item and "pass" in item),
            code, "Use bar with an optional pass, or appended_bar", where=where)
    bar = "bar" if "bar" in item else "appended_bar"
    given = {bar: item[bar], **({"pass": item["pass"]} if "pass" in item else {}), **dict(zip(("beat", "tick"), beat_and_tick(item)))}
    for field, value in given.items():
        require_whole(value, 0 if field == "tick" else 1, None, code, field, where=f"{where}.{field}",
                      hint="Use one-based bars, passes and beats, and a tick within the beat.")
    return stored_address(item)


def _occurrence_list(occurrence: Occurrence, field: str, given: Any, previous: list[dict], gone: set[int], where: str) -> list[dict]:
    """A written list of an occurrence's positioned entries, as it will be kept. An entry given that is one of the
    list's kept entries or one this call deletes (``gone``: indexes in ``previous``, the list as stored), as read, is
    that entry sent back (``_taken_back``): a kept one stays, a deleted one stays deleted. The rest are new entries."""
    tempo = field == "tempo_map"
    code = "BAD_TEMPO" if tempo else "BAD_KEY"
    require(isinstance(given, list), code, f"{field} must be a list", where=where)
    held = [n for n, item in enumerate(previous) if n in gone or not places_entry(occurrence, item)]
    sent = _taken_back([entry_identity(item) for item in given], [entry_identity(previous[n]) for n in held])
    out = [previous[n] for n in held if n not in gone]
    positions = set()
    for i, (item, back) in enumerate(zip(given, sent)):
        if back:
            continue
        at = f"{where}[{i}]"
        require(isinstance(item, dict), code, "Each entry must be an object", where=at)
        position = _occurrence_position(item, code=code, where=at)
        ramp = item.get("ramp", False)
        require(isinstance(ramp, bool), code, "ramp must be true or false", where=f"{at}.ramp")
        if occurrence.played_tick(position, ramp=ramp) is None:
            bar = "appended_bar" if "appended_bar" in position else "bar"
            row = occurrence.position_bar(position)
            field_at = bar if row is None else row.time_sig.outside(*beat_and_tick(position)) or "tick"
            raise BandroomError(code, "Position is outside the performed bars", where=f"{at}.{field_at}",
                                hint="Use a bar, pass, beat and tick that play. Only a ramp may arrive at a source or appended end.")
        key = occurrence_position_key({**position, "ramp": ramp})
        require(key not in positions, code, "Two entries at the same position", where=at,
                hint="Use one key or one tempo of each kind at a position.")
        positions.add(key)
        if tempo:
            out.append({**position, "bpm": _bpm(item.get("bpm"), f"{at}.bpm"), **({"ramp": True} if ramp else {})})
        else:
            out.append({**position, "key": _key_value(item.get("key"), f"{at}.key")})
    return sorted(out, key=occurrence_position_key)


# --- effects_set ----------------------------------------------------------


def _effects_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Set the song's effects. ``unset`` takes an effect back to its default as a whole, before the settings given in
    the same call; null takes one setting back to its default. Only what changes is recorded."""
    _require_role(state, author, ("human",), "change the song's effects")
    refuse_unknown(p, (*EFFECTS, "unset"), "BAD_EFFECT", "effects", hint=f"The song has: {', '.join(EFFECTS)}.")
    unset = _unset(p.get("unset"), EFFECTS, code="BAD_EFFECT", hint="Settings given for an effect in the same call are applied after it returns to its default.")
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
    _require_role(state, author, ("human",), "create tracks")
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
    if p.get("bend_range") is not None:
        out["bend_range"] = bend_range(p["bend_range"])
    for setting in TUNING_SETTINGS:
        if p.get(setting) is not None:
            out[setting] = tuning(setting, p[setting])
    out.update(group_changes({}, p, drums=is_drums(state, out["instrument"])))
    return track_name, out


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


def _mode_messages(layout: Layout, value: Any) -> list[dict[str, Any]]:
    """Channel mode messages at positions on the song's bars, in time order: [{bar, beat?, tick?, message, channels?}]."""
    out = []
    for where, item, at in _positioned(layout, value, "mode_messages", code="BAD_MODE_MESSAGE", takes=("message", "channels")):
        message = item.get("message")
        require(_named(message, MODE_MESSAGES), "BAD_MODE_MESSAGE", f"Unknown mode message {message!r}", where=f"{where}.message", hint=f"Use one of: {', '.join(MODE_MESSAGES)}.")
        entry: dict[str, Any] = {**at, "message": message}
        if message == "mono_on":
            channels = item.get("channels", 1)
            require_whole(channels, 0, CHANNELS, "BAD_MODE_MESSAGE", f"{where}.channels", where=f"{where}.channels", hint="0 asks for as many as the synthesizer has voices.")
            entry["channels"] = channels
        else:
            require("channels" not in item, "BAD_MODE_MESSAGE", "Only mono_on takes 'channels'", where=f"{where}.channels")
        out.append(entry)
    return out


# --- track_updated --------------------------------------------------------


def _track_updated(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any], Reach]:
    """Change a track's instrument, style, mix, bend range or name, or (the person only) its owner. It reaches the
    entries of the track's whole lists it gives.

    The person may change any track; an agent only its own tracks, and only as the main agent.
    """
    _require_role(state, author, ("human",), "change tracks")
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
    if p.get("bend_range") is not None and (own_range := bend_range(p["bend_range"])) != bend_range_of(track):
        out["bend_range"] = own_range
    placed: dict[str, list[dict[str, Any]]] = {}  # whole lists of things placed on the song's bars, as written
    if p.get("instrument_changes") is not None:
        placed["instrument_changes"] = _instrument_changes(state, layout, track, p["instrument_changes"])
    out.update(_new_name(state, track_name, p))
    for field in TRACK_NAMES_HELD:
        if p.get(field) is not None:
            text = _meta_text(p[field], field)
            if text != track.get(field):
                out[field] = text
    for setting in TUNING_SETTINGS:
        if p.get(setting) is not None:
            number = tuning(setting, p[setting])
            if number != track.get(setting):
                out[setting] = number
    if p.get("mode_messages") is not None:
        placed["mode_messages"] = _mode_messages(layout, p["mode_messages"])
    drums = is_drums(state, track["instrument"])
    out.update(group_changes(track, p, drums=drums))
    placed.update(_placed_exclusive(state, layout, p, takes=TRACK_ENTRIES, drums=drums))
    if p.get("texts") is not None:
        placed["texts"] = _timed_texts(layout, p["texts"], "texts")
    out.update(_written_whole(layout, track, placed, TRACK_PLACED))
    unset = _unsets_held(p, track, (*TRACK_UNSETTABLE, *TRACK_PLACED))
    if unset:
        out["unset"] = unset
    out.update(_new_owner(state, author, track, p))
    return track_name, out, lambda key: key[:2] == ("track", track_id) and key[2] in lists


# What an instrument track has and a vocal track has not: each a field a track's creation or change may give
# (``create_track``, ``set_track``).
_INSTRUMENT_ONLY = ("instrument", "style", "bend_range", "instrument_changes", "mode_messages", *TRACK_GROUPS, "texts", "system_exclusive",
                    "sequencer_specific", *TRACK_NAMES_HELD, *TUNING_SETTINGS)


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
    require(author == "human", "FORBIDDEN", "Only the person locks or unlocks a track", where="owner", hint="Ask the person to do it in the studio.")
    owner = _string(p, "owner", where="owner")
    require(
        owner == "human" or role_of(state, owner) is not None,
        "UNKNOWN_AGENT",
        f"Unknown owner {owner!r}",
        where="owner",
        hint=f"The owner is 'human' (locked) or an agent: {', '.join(agents(state)) or 'none'}.",
    )
    return {"owner": owner} if owner != track["owner"] else {}


def _track_instrument(state: dict[str, Any], given: dict[str, Any], *, where: str, kind: tuple[bool, str, str | None] | None = None) -> str:
    """The instrument a track change names, as a library reference pinned to its version. A track that has a kind
    (``kind``: whether it is drums, then the refusal's message and hint) keeps it."""
    instrument = resolve_ref(state, _string(given, "instrument", where=where), "instrument", where=where)
    if kind is not None:
        drums, message, hint = kind
        require(is_drums(state, instrument) == drums, "BAD_INSTRUMENT", message, where=where, hint=hint)
    return instrument


def _instrument_changes(state: dict[str, Any], layout: Layout, track: dict[str, Any], changes: Any) -> list[dict[str, Any]]:
    """Where a track changes instrument during the song, in time order; its own instrument plays from the start."""
    drums = is_drums(state, track["instrument"])
    out = []
    for where, item, at in _positioned(layout, changes, "instrument_changes", code="BAD_INSTRUMENT_CHANGE", takes=("instrument",), one_per_position=True, after_start=True,
        order_hint="What the track has at the start comes from its own settings.",
    ):
        instrument = _track_instrument(state, item, where=f"{where}.instrument", kind=(
            drums, "A drum track changes only to another drum kit, and a pitched track only to a pitched instrument", None,
        ))
        out.append({**at, "instrument": instrument})
    return out


class _TooWide(NamedTuple):
    """A written bend wider than its bend range: what it is, where and in which range, told apart from how its curve is
    written (``same``); its curve in the clip; how far it bends and the range, in semitones; the song tick it plays at,
    None for a point that plays nowhere; and whether the track gives that range (``Beyond.given``)."""

    same: tuple[Any, ...]
    curve: str
    semitones: float
    bend_range: int | float
    tick: int | None
    given: bool


def _bends_too_wide(state: dict[str, Any], layout: Layout, track_name: str) -> list[_TooWide]:
    """A track's bends wider than their range, each held to one range: a bend that plays to the one in force at each
    place it plays (``smf.bends_beyond``), whatever the track gives elsewhere; a point that plays nowhere, which no
    place gives a range, to the widest the track gives."""
    out = []
    for bend in bends_beyond(state, layout, track_name):
        _, occurrence, kind, number, curve, _ = bend.source  # the channel's bend, or the key's as its curve names it
        at = f"{clip_label(track_name, layout.by_id[occurrence].section)}.{(curve or Place(kind, None)).path}"
        out.append(_TooWide((bend.tick, kind, number, bend.semitones, bend.bend_range), at, abs(bend.semitones), bend.bend_range, bend.tick, bend.given))
    track = state["tracks"][track_name]
    widest = max(bend_range_of(track), *(entry.get("settings", {}).get("bend_range", 0) for entry in track.get("system_exclusive", [])), 0)
    for section, entry in sorted(state["clips"].get(track_name, {}).items()):
        clip, label = entry["clip"], clip_label(track_name, section)
        wide = [(reach, Place(field, i, n)) for reach, field, i, n in written_bends(clip) if reach > widest]
        plays = _bend_points_played(layout, clip, label, drums=is_drums(state, track["instrument"])) if wide else set()
        for reach, place in wide:
            if place not in plays:
                number = curve_number(place.field, curve_at(clip, place), where=label)
                position, value, *_ = part_at(clip, place)
                out.append(_TooWide((section, place.field, number, position, value, widest), f"{label}.{place._replace(point=None).path}", reach, widest, None, True))
    return out


def _bend_points_played(layout: Layout, clip: dict[str, Any], label: str, *, drums: bool) -> set[Place]:
    """The points of a clip's bends whose value an occurrence of its section sends, as the export lays them (``curve_events``)."""
    out: set[Place] = set()
    if not (occurrences := layout.of(clip["section"])):
        return out
    compiled = layout.compile_clip(clip, where=label)
    for occurrence in occurrences:
        for curve, _, outside in layout.standing(compiled, occurrence, drums=drums).curves:
            if curve.kind in BENDS and not outside:
                for _, value, laid in curve_events(curve, occurrence, layout.end, 0, None):
                    place = (curve.place or Place(curve.kind, None))._replace(point=laid.point)
                    if laid.point is not None and value == part_at(clip, place)[1]:
                        out.add(place)
    return out


def _check_bends(state: dict[str, Any], after: dict[str, Any], given: dict[str, Any]) -> None:
    """No bend newly written (``given`` has clips) is wider than its bend range, and no range newly given to the track is
    narrower than a bend held to it (``_bends_too_wide``). One that was so before is no reason to refuse a write that
    leaves it so; nor is a range a reset message takes from bends already written. The reads tell of those that play
    (``views.beyond_range``)."""
    clips = "clips" in given
    ranged = next((name for name in ("bend_range", "system_exclusive") if name in given or name in given.get("unset", [])), None)
    if not clips and ranged is None:
        return
    track_name, layout = given.get("new_name", given["track"]), song_layout(after)
    found = [bend for bend in _bends_too_wide(after, layout, track_name) if clips or bend.given]
    before = {bend.same for bend in _bends_too_wide(state, song_layout(state), given["track"])} if found else set()
    bend = next((bend for bend in found if bend.same not in before), None)
    if bend is None:
        return
    bends = f"{bend.curve} bends by {round(bend.semitones, 2)} semitones"
    widen = f"set_track(track, bend_range=N), up to {MAX_BEND_RANGE}, widens the track's own range"
    if bend.tick is None:
        message = f"{bends} at a point the song does not play, more than the widest bend range {track_name} gives, {bend.bend_range}"
        hint = f"{widen}. Bends a clip keeps but does not play count too, since they play again."
    else:
        message = f"{bends} at {format_position(bend.tick, layout.song_grid)} of the song, where {track_name}'s bend range is {bend.bend_range}"
        hint = (f"The track or an entry of its system_exclusive sets the range there: {widen}, and an entry's bend_range the range from its place on. " if bend.given else
                "A reset message before it leaves the synthesizer's own range: put an entry of the track's system_exclusive at the reset, {'settings': {}} for its own range or one with a bend_range. "
                ) + "A clip plays wherever its section does, so the range has to hold at each of them."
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
    _require_role(state, author, ("human",), "delete tracks")
    track_name, track = _owned_track(state, author, p, person_may=True)
    return track_name, {"track": track_name}


# --- clips_written --------------------------------------------------------


CLIP_UNSETTABLE = CURVE_FIELDS


def _clips_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any], Reach]:
    """Write whole clips of a track. It reaches every part of the clips it gives, as written in their sections and as
    each occurrence of those sections plays them (transposed)."""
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
        cleared = _unset(clip.pop("unset", None), CLIP_UNSETTABLE, code="BAD_PAYLOAD", given=clip, where=f"{where}.unset",
                         hint="unset takes a whole automation field away, the points kept but not played included.")
        before = state["clips"].get(track_name, {}).get(section)
        previous = {field: value for field, value in before["clip"].items() if field not in cleared} if before else {}
        clip = _with_not_played_parts(layout, clip, previous, where=clip_label(track_name, section))
        out.append(_compiled_clip(layout, clip, where=clip_label(track_name, section)))
    target = clip_label(track_name, ",".join(c["clip"]["section"] for c in out))
    sections = {state["structure"]["sections"][section]["id"] for section in seen}
    occurrences = {occurrence.id for section in seen for occurrence in layout.of(section)}

    def reached(key: tuple[Any, ...]) -> bool:
        return (key[:2] == ("clip", track["id"]) and key[2] in sections) or (key[:2] == ("transpose", track["id"]) and key[2] in occurrences)

    return target, {"track": track_name, "clips": out}, reached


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


def _empty_curve(source: dict[str, Any]) -> dict[str, Any]:
    """A curve with no points yet, moving as ``source`` does: the curve a kept point of ``source`` joins when the clip
    written has none of it."""
    return {"points": [], **({"shape": source["shape"]} if "shape" in source else {})}


def _with_not_played_parts(layout: Layout, clip: dict[str, Any], before: dict[str, Any], *, where: str) -> dict[str, Any]:
    """A clip written whole (checked first), with what the clip it replaces (``before``) keeps but does not play: the
    write reached only the places the section has now, so the notes and points kept elsewhere stay, in the order the clip
    kept them. A note or point the section has no place for that is not kept is refused.

    The kept parts are the stored ones, lane by lane (the notes; each curve, by its field and what it moves): one sent
    back as read marks a place in the lane, and the lane's kept parts fill those places in the order they were kept;
    the ones left over go after the lane's written parts. A kept note left over goes after the written notes; a kept
    point joins the curve of its controller, pitch or parameter, or a curve of its own. A kept point moves on with the
    shape it had wherever it is placed."""
    given = layout.compile_clip(clip, where=where)
    kept = [place for place, _ in layout.compile_clip(before, where=where).not_played] if before else []
    kept_parts = [part_of(before, place) for place in kept]
    sent_parts = [part_of(clip, place) for place, _ in given.not_played]
    for (_, error), back in zip(given.not_played, _taken_back(sent_parts, kept_parts)):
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
        if place.field == "notes":
            return part_at(before, place)
        source, value = curve_at(before, place), list(part_at(before, place))
        if len(value) == 2 and curve_shape(source) != curve_shape(target):
            value.append(curve_shape(source))
        return value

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
            if place.index is None:
                out[place.field] = {**out[place.field], "points": list(out[place.field]["points"])}
            else:
                if (place.field, None) not in copied:
                    out[place.field] = list(out[place.field])
                    copied.add((place.field, None))
                out[place.field][place.index] = {**out[place.field][place.index], "points": list(out[place.field][place.index]["points"])}
            copied.add((place.field, place.index))
        curve_at(out, place)["points"][place.point] = placed(stored, curve_at(clip, place))
    left_out = [place for places in lanes.values() for place in places]
    if left_out:
        out["notes"] = list(out.get("notes", []))
    for place in left_out:
        if place.field == "notes":
            out["notes"].append(placed(place, None))
            continue
        source = curve_at(before, place)
        key = CURVES[place.field].key
        if key is None:
            target = out[place.field] = {**out[place.field]} if out.get(place.field) is not None else _empty_curve(source)
        else:
            curves = out[place.field] = [dict(curve) for curve in out.get(place.field, [])]
            number = curve_number(place.field, source, where=place.path)
            target = next((curve for curve in curves if curve_number(place.field, curve, where=place.path) == number), None)
            if target is None:
                target = {key: source[key], **_empty_curve(source)}
                curves.append(target)
        target["points"] = [*target["points"], placed(place, target)]
    return out


# What checks each event and gives it as recorded: called as an event's handler is (``apply_event``), with the state,
# the revision the event gets, its author and its payload. It gives the event's target, the payload as recorded and,
# for a write that gives whole lists or clips, what it reached (``Reach``).
_PREPARERS: dict[str, Callable[..., tuple[Any, ...]]] = {
    PROJECT_CREATED: _project_created,
    SONG_INFO_SET: _song_info_set,
    LIBRARY_ADDED: _library_added,
    STRUCTURE_SET: _structure_set,
    EFFECTS_SET: _effects_set,
    TRACK_CREATED: _track_created,
    TRACK_UPDATED: _track_updated,
    TRACK_DELETED: _track_deleted,
    CLIPS_WRITTEN: _clips_written,
    LYRICS_WRITTEN: _lyrics_written,
    EXPRESSION_WRITTEN: _expression_written,
    MIX_SET: _mix_set,
}
_PREPARERS.update(TAG_PREPARERS)
