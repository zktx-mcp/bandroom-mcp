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
from fractions import Fraction
from typing import Any

import bandroom.core.signature as signature
from bandroom.core.keys import KEYS
from bandroom.core.matching import OneForOne
from bandroom.core.layout import ADDRESS_FIELDS, FIRST_POSITION, OCCURRENCE_FIELDS, OCCURRENCE_POSITIONED, WRITTEN, beat_and_tick, clip_label, entry_identity, form_fields, Layout, layout_of, new_occurrence_id, Occurrence, occurrence_position_key, occurrence_section_id, order_index, packed_address, among, POSITION_FIELDS, section_grid, section_names_by_id, selector_identity, selector_key, selector_section, set_form, settings_by_selector, settings_occurrence, settings_rows, song_layout, song_position_key, stored_address, written_of
from bandroom.core.tool_input import check_argument_names, refuse_unknown, unknown_names
from bandroom.core.views import not_played
from bandroom.core.tags import PREPARERS as TAG_PREPARERS, live_tags
from bandroom.core.state import (
    ANNOTATION_KEYS,
    SONG_PLACED,
    SONG_UNSETTABLE,
    PATCH_FIELDS,
    PATCH_NUMBERS,
    TRACK_PLACED,
    TRACK_NAMES_HELD,
    TRACK_TUNINGS,
    TRACK_UNSETTABLE,
    EVENT_TYPES,
    REVERTED,
    apply_event,
    clone,
    hold,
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
    created_at_revision,
    written_entry,
)
from bandroom.core.sounds import is_soundfont_name
from bandroom.dsl.automation import MAX_BEND_RANGE, bend_range_of, curve_number, curve_shape
from bandroom.export.mix import MIX_LEVELS
from bandroom.dsl.clip_fields import CURVE_FIELDS, CURVE_KEYS
from bandroom.dsl.compile import curve_at, part_at, part_of
from bandroom.dsl.parse import chord_bars, chord_intervals, chord_text, parse_pitch, parse_time_sig
from bandroom.errors import BandroomError, require, require_whole
from bandroom.jsonutil import canonical_json, is_number, is_whole, same_value, whole_range
from bandroom.core.inputs import find_name, name_key, require_new_track_name, require_owner, track_of
from bandroom.export.effects import EFFECTS, SETTINGS
from bandroom.export.system_exclusive import RESET_MESSAGES, PART_SETTINGS, TRACK_SETTING_OF, Parameter
from bandroom.midi.numbers import CENTER_7_BIT, CENTS_PER_SEMITONE, CHANNELS, DATA_BYTE_MAX, MODE_CONTROLLERS, SIGNED_7_BIT, whole_cents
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
    reached: Callable[[tuple[Any, ...]], bool] | None  # which kept things the call reached (``reached``), from what it gave


def prepare(
    state: dict[str, Any], author: str, type_: str, payload: dict[str, Any], *, state_at: Callable[[int], dict[str, Any]] | None = None
) -> Prepared:
    """Check an event against the state and give it as it is recorded, with the state it makes; or raise BandroomError.

    ``state_at`` gives the state after an earlier event, which a revert needs.
    """
    if type_ not in EVENT_TYPES:
        raise BandroomError("UNKNOWN_EVENT", f"Unknown event type {type_!r}", hint=f"Known types: {', '.join(EVENT_TYPES)}.")
    if not isinstance(payload, dict):
        raise BandroomError("BAD_PAYLOAD", "Event payload must be an object")
    if type_ != "project_created":
        require_project(state)
    if role_of(state, author) is None and type_ != "project_created":
        raise BandroomError(
            "UNKNOWN_AGENT",
            f"Unknown author {author!r}",
            hint=f"Known agents: {', '.join([*SPECIAL_AUTHORS, *agents(state)])}.",
        )
    revision = next_revision(state)  # the revision the event gets, which a preparer may record
    target, normalized = _PREPARERS[type_](state, revision, author, payload)
    # applied as the log holds it, and read once more for the caller: the state shares no object with anyone
    recorded = canonical_json(normalized)
    normalized = json.loads(recorded)
    # what the call reached, decided once here, where what it gave and what is recorded are both at hand
    within = reached(state, type_, payload, normalized)
    after = clone(state)
    apply_event(after, revision, author, type_, json.loads(recorded), state_at=state_at)
    if type_ in _CHANGES_SONG:
        require(
            _song_content(after) != _song_content(state),
            "NO_CHANGE",
            "This would change nothing in the song",
            hint=_unchanged_hint(state, within),
        )
    return Prepared(target, normalized, recorded, after, within)


def _unchanged_hint(state: dict[str, Any], within: Callable[[tuple[Any, ...]], bool] | None) -> str:
    """The hint of a write that changes nothing. A whole list or clip written leaves what is kept but not played in
    place (``_taken_back``), so a write that leaves those entries out can change nothing while they still shape what
    plays: the hint names the kept things the write reached (``within``: the lists and clips the call gives, of whose
    they are), and how to take them away."""
    hint = "The song already is this way; get_state shows it. Nothing was recorded."
    kept = not_played(state, song_layout(state), reached=within) if within else []
    if not kept:
        return hint
    shown = "; ".join(kept[:3]) + ("; and more in get_state" if len(kept) > 3 else "")
    return (f"{hint} Writing a whole list or clip keeps what it holds but does not play, which can still shape what plays "
            f"({shown}). To take a kept list or automation field away whole, name it in unset.")


def reached(state: dict[str, Any], type_: str, given: dict[str, Any], normalized: dict[str, Any]) -> Callable[[tuple[Any, ...]], bool] | None:
    """Which kept things (by ``NotPlayed.key``) a write reached: the entries of the whole lists it gives, of the song or
    of its track; every part of the clips it gives; the time signature changes, chords and occurrence settings of the
    sections and occurrences it gives. None when it reaches none."""
    if type_ == "song_info_set":
        fields = set(given) & set(SONG_PLACED)
        return lambda key: key[0] == "song" and key[1] in fields
    if type_ in ("track_updated", "clips_written"):
        track = state["tracks"][normalized["track"]]["id"]
        if type_ == "track_updated":
            fields = set(given) & set(TRACK_PLACED)
            return lambda key: key[:2] == ("track", track) and key[2] in fields
        sections = {state["structure"]["sections"][entry["clip"]["section"]]["id"] for entry in normalized["clips"]}
        return lambda key: key[:2] == ("clip", track) and key[2] in sections
    if type_ == "structure_set":
        sections = (state.get("structure") or {}).get("sections", {})
        parts: set[tuple[Any, ...]] = set()
        for row in given.get("sections") or []:
            name = find_name(sections, row.get("name")) if isinstance(row, dict) else None
            if name is not None:
                parts |= {(kind, sections[name]["id"]) for kind in ("signature", "chord") if (kind == "signature" and "time_sig_changes" in row) or (kind == "chord" and "chords" in row)}
        for row in given.get("occurrence_settings") or []:
            selector = row.get("occurrence") if isinstance(row, dict) else None
            if isinstance(selector, dict) and len(selector) == 1:
                kind, value = selector_key(selector)
                if kind == "last" and (name := find_name(sections, value)) is not None:
                    selector = {kind: name}  # the section the name finds
                parts |= {("settings", *selector_identity(selector, sections), field) for field in OCCURRENCE_FIELDS if field in row}
        return lambda key: key[:2] in parts or key[:4] in parts
    return None


# Events that change what the song is; one that leaves it as it was is refused rather than recorded.
_CHANGES_SONG = ("clips_written", "structure_set", "song_info_set", "effects_set", "track_updated", REVERTED)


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

SONG_INFO_FIELDS = (
    "title", "key", "bpm", "time_sig",
    "copyright", "sequence_number", "smpte_offset", "markers", "cue_points", "texts", "system_exclusive", "sequencer_specific", "unset",
)
# `unset` also takes away whole lists of things placed on the song's bars (state.SONG_PLACED, TRACK_PLACED), what is kept but not played included.
UNSET_LISTS = "A list given as [] is emptied on the song's bars; unset takes the whole list away, what is kept but not played included."
# A track's tuning and modulation depth range, sent as registered parameters (RPN 1, 2 and 5): (lowest, highest, whole numbers only).
TUNING_SETTINGS = dict(zip(TRACK_TUNINGS, ((-CENTS_PER_SEMITONE, CENTS_PER_SEMITONE, False), (*SIGNED_7_BIT, True), (0, DATA_BYTE_MAX, False)), strict=True))
# Channel mode messages a track may send (CC120-127 but local control, which sets up a device rather than playing music).
MODE_MESSAGES = tuple(MODE_CONTROLLERS)
SMPTE_RATES = (24, 25, 29.97, 30)  # frames per second an SMPTE offset may count in


def _song_info_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change song information and its starting values."""
    check_argument_names("Song info", p, SONG_INFO_FIELDS)
    _require_role(state, author, ("human",), "change song information")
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
        require_whole(number, 0, 65535, "BAD_META", "sequence_number", where="sequence_number")
        out["sequence_number"] = number
    if p.get("smpte_offset") is not None:
        out["smpte_offset"] = _smpte_offset(p["smpte_offset"])
    unset = _unsets_held(p, song, (*SONG_UNSETTABLE, *SONG_PLACED))
    layout = song_layout(state)
    p = _sent_back(layout, song, p, SONG_PLACED)
    for field in ("markers", "cue_points", "texts"):
        if p.get(field) is not None:
            out[field] = _timed_texts(layout, p[field], field)
    out.update(_placed_exclusive(layout, p))
    out = _written_whole(layout, song, out, SONG_PLACED)
    if unset:
        out["unset"] = unset
    return "song_info", out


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


def _placed_exclusive(layout: Layout, p: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The song's or a track's system exclusive and sequencer-specific events, where given."""
    out = {}
    if p.get("system_exclusive") is not None:
        out["system_exclusive"] = _system_exclusive(layout, p["system_exclusive"])
    if p.get("sequencer_specific") is not None:
        out["sequencer_specific"] = _sequencer_specific(layout, p["sequencer_specific"])
    return out


def _system_exclusive(layout: Layout, value: Any) -> list[dict[str, Any]]:
    """System exclusive messages at positions on the song's bars, in time order: [{bar, beat?, tick?, message}] for a
    reset message by name, or [{bar, ..., data}] for the bytes between F0 and F7 (each 0-127), sent as given.
    Bytes that are a named reset message are kept by its name, so each has one form.

    MIDI and SMF let a file carry any system exclusive anywhere, reset messages included, so none is refused for
    where it sits; the guide says what one does to what was sent before it."""
    out: list[dict[str, Any]] = []
    for where, item, at in _positioned(layout, value, "system_exclusive", code="BAD_SYSTEM_EXCLUSIVE", takes=("message", "data")):
        require(
            ("message" in item) != ("data" in item),
            "BAD_SYSTEM_EXCLUSIVE",
            "Each system exclusive entry takes either 'message' (a reset message by name) or 'data' (its bytes)",
            where=where,
            hint=f"Names: {', '.join(RESET_MESSAGES)}. Bytes go without F0 and F7, for example [65, 16, 66, 18, ...].",
        )
        if "message" in item:
            require(_named(item["message"], RESET_MESSAGES), "BAD_SYSTEM_EXCLUSIVE", f"Unknown reset message {item['message']!r}", where=f"{where}.message", hint=f"Use one of: {', '.join(RESET_MESSAGES)}; send other messages as 'data'.")
            entry = {**at, "message": item["message"]}
        else:
            data = _bytes(item["data"], DATA_BYTE_MAX, f"{where}.data", "BAD_SYSTEM_EXCLUSIVE", f"Bytes between F0 and F7 are 0-{DATA_BYTE_MAX}; leave F0 and F7 out.")
            named = next((name for name, message in RESET_MESSAGES.items() if message == data), None)
            entry = {**at, "message": named} if named else {**at, "data": data}
        out.append(entry)
    return out


def _sequencer_specific(layout: Layout, value: Any) -> list[dict[str, Any]]:
    """Sequencer-specific meta events (FF 7F) at positions on the song's bars, in time order: [{bar, ..., data}], the
    bytes after the length (each 0-255, a manufacturer ID first), sent as given."""
    return [
        {**at, "data": _bytes(item.get("data"), 255, f"{where}.data", "BAD_META", "Give the bytes after the length, the manufacturer ID first, each 0-255.")}
        for where, item, at in _positioned(layout, value, "sequencer_specific", code="BAD_META", takes=("data",))
    ]


def _bytes(value: Any, top: int, where: str, code: str, hint: str) -> list[int]:
    """Bytes of a message kept as given, each 0-``top``, a whole manufacturer ID first: one byte, or three when the
    first is 0 (SMF 1.0, sequencer-specific meta event; MIDI 1.0 for system exclusive)."""
    require(
        isinstance(value, list) and len(value) >= (3 if value and value[0] == 0 else 1) and all(is_whole(b, 0, top) for b in value),
        code,
        f"{where} must be a list of bytes, each {whole_range(0, top)}, a whole manufacturer ID first (three bytes when the first is 0)",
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
    require(layout.total_bars > 0 or not value, "NO_STRUCTURE", f"'{field}' needs the song's structure", where=field, hint="Call set_structure first.")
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


def _taken_back(given: list[Any], kept: list[Any]) -> tuple[list[bool], list[int]]:
    """The one rule of a whole write over what is kept but not played, for lists and clips alike: a part given (each by
    what it is) that is a kept part is that part sent back as read, one for one; the kept parts not sent back stay.
    Gives, for each part given, whether it is a kept one sent back, and which kept parts (their indexes) were not."""
    # a part given is matched to the last kept part of its kind not yet matched, so the first ones are those left out
    matcher = OneForOne(reversed(list((part, n) for n, part in enumerate(kept))))
    sent = [matcher.take(part)[0] for part in given]
    return sent, sorted(matcher.left())


def _sent_back(
    layout: Layout, owner: dict[str, Any], given: dict[str, Any], fields: tuple[str, ...]
) -> dict[str, Any]:
    """What a call gives, its whole lists ``fields`` without the entries that are, as they stand, what the song, a track or
    the structure (``owner``) keeps but does not play (``_taken_back``): a list sent back as read keeps them, as
    ``_with_not_played`` does. The rest are checked as newly written entries."""
    out = dict(given)
    for field in fields:
        kept = [written_entry(item) for item in owner.get(field) or [] if layout.not_played(item)]
        if kept and isinstance(given.get(field), list):
            sent, _ = _taken_back([entry_identity(item) for item in given[field]], [entry_identity(item) for item in kept])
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
    row = layout.bars[bar - 1]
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
    drums (true for a drum kit, which is chosen by its program, not a bank)."""
    for field in PATCH_NUMBERS:
        if field == "program" or field in numbers:
            value = numbers.get(field)
            require_whole(value, 0, DATA_BYTE_MAX, code, f"{where}.{field}", where=f"{where}.{field}", hint=hint)
    drums = numbers.get("drums", False)
    require(isinstance(drums, bool), code, "'drums' must be true or false", where=f"{where}.drums", hint=hint)
    require(not (drums and numbers.get("bank")), code, "A drum kit is chosen by its program, not a bank", where=f"{where}.bank", hint=hint)


def _check_instrument(state: dict[str, Any], item_id: str, body: dict[str, Any]) -> None:
    refuse_unknown(body, (*PATCH_FIELDS, "name", "range", "soundfont"), "BAD_PAYLOAD", "instrument fields", where="body")
    check_patch(body, code="BAD_PAYLOAD", where="body")
    require(isinstance(body.get("name", ""), str), "BAD_PAYLOAD", "Instrument 'name' must be text", where="body.name")
    if "soundfont" in body:
        font = body["soundfont"]
        require(
            isinstance(font, str) and is_soundfont_name(font),
            "BAD_PAYLOAD",
            "Instrument 'soundfont' must be a soundfont's path inside soundfonts/, such as 'piano/Grand.sf2'",
            where="body.soundfont",
        )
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
        "occurrence": {"id": None, "last": None}, "transpose": None,
        "repeat_bars": {"from_bar": None, "to_bar": None, "count": None, "written_count": None},
        "appended_bars": {"bars": None, "written_bars": None, "time_sig": None},
        "tempo_map": [dict.fromkeys((*ADDRESS_FIELDS, "bpm", "ramp"))],
        "key_changes": [dict.fromkeys((*ADDRESS_FIELDS, "key"))],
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


def _structure_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _check_structure_names(p, STRUCTURE_FIELDS)
    _require_role(state, author, ("human",), "change the song structure")
    current = state.get("structure") or {"sections": {}, "occurrences": [], "occurrence_settings": []}
    sections, edits, copies = _section_edits(state, current, _structure_rows(p, "sections"))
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
        order.append({"section": name, "id": row["id"]})
    played = order_index(order).present  # the sections the new order plays
    renamed = _renamed(copies, current["occurrences"], order)
    for source in renamed:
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
            require(isinstance(id_, str) and occurrence_section_id(id_) == section_id and (id_ in active or ("id", id_) in settings),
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
    positions = _occurrence_settings(payload, settings, _structure_rows(p, "occurrence_settings"))
    old_structure = {**payload, "sections": comparable}
    old_layout = layout_of(old_structure)
    proposed = layout_of(payload)
    changed = {
        name for name in edits if original[name] is not None
        and (sections[name]["time_sig"], sections[name].get("time_sig_changes", [])) !=
            (original[name]["time_sig"], original[name].get("time_sig_changes", []))
    }
    resolutions = _signature_resolutions(p, edits, changed)
    rebarring = bool(resolutions) and all(choice == "rebar" for choice in resolutions.values())
    if rebarring:
        rewritten = signature.rebar(state, payload, settings, set(resolutions))
    else:
        losses = signature.find_losses(state, old_layout, proposed, old_structure, changed, copies) if changed else []
        _authorize_losses(state, author, resolutions, losses)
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
            if name in changed and isinstance(edit["chords"], str) and chord_bars(edit["chords"]) == chord_bars(original[name].get("chords")):
                continue
            text = _section_chords(name, edit["chords"], section, name in played)
            if text:
                section["chords"] = text
            else:
                section.pop("chords", None)
        _write_occurrence_positions(proposed, settings, positions)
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
    return "structure", payload


def _with_form(section: dict[str, Any], form: dict[str, Any]) -> dict[str, Any]:
    """A section with the bars, written and played, of another."""
    out = dict(section)
    set_form(out, "bars", form["bars"], written_of(form))
    return out


def _signature_resolutions(p: dict, edits: dict, changed: set[str]) -> dict[str, str]:
    resolutions = {}
    for row in _structure_rows(p, "time_sig_resolution", code="BAD_TIME_SIG"):
        name = find_name(changed, row.get("section"))
        choice = row.get("choice")
        require(name is not None and name not in resolutions and choice in ("delete", "rebar"),
                "BAD_TIME_SIG", "Each resolution must name a different edited section and choose delete or rebar", where="time_sig_resolution")
        resolutions[name] = choice
    if "rebar" in resolutions.values():
        require(set(p) == {"sections", "time_sig_resolution"} and resolutions.keys() == edits.keys()
                and all(choice == "rebar" for choice in resolutions.values())
                and all(set(row) <= {"name", "time_sig", "time_sig_changes", "unset"} and row.get("unset", ["time_sig_changes"]) == ["time_sig_changes"] for row in edits.values()),
                "BAD_TIME_SIG", "Rebar takes only signature edits, each paired with a rebar choice", where="time_sig_resolution")
    return resolutions


def _authorize_losses(state: dict, author: str, resolutions: dict, losses: list[signature.Loss]) -> None:
    grouped: dict[str, list[signature.Loss]] = {}
    for loss in losses:
        grouped.setdefault(loss.section, []).append(loss)
    require(resolutions.keys() <= grouped.keys(), "BAD_TIME_SIG", "Delete requires affected items in that section", where="time_sig_resolution")
    affected = []
    blocked = set()
    for section, items in sorted(grouped.items()):
        unauthorized = set()
        for track in {loss.track for loss in items if loss.track is not None}:
            try:
                require_owner(author, track, state["tracks"][track], person_may=True)
            except BandroomError:
                unauthorized.add(track)
        if section not in resolutions:
            affected.append({"section": section, "items": [item.path for item in items], "choices": ["rebar"] if unauthorized else ["delete", "rebar"]})
        else:
            blocked.update(unauthorized)
    require(not blocked, "NOT_OWNER", f"Cannot delete items on {', '.join(sorted(blocked))}", where="time_sig_resolution",
            hint="Choose rebar, or have an authorized editor delete the items.")
    if affected:
        raise BandroomError("TIME_SIG_RESOLUTION_REQUIRED", "The new time signatures would leave items without a position",
                            where="time_sig_resolution",
                            hint=("Resend with a listed choice per section, or ask an authorized editor to delete. "
                                  "Choose delete to remove affected items. Survivors keep their written bar, beat and tick "
                                  "and can sound at new times if the beat unit changes. "
                                  "Choose rebar to redraw barlines and preserve the sound. "
                                  "If you don't resend, the song stays as it is. See get_guide('structure')."),
                            affected=affected)


def _section_edits(state: dict[str, Any], current: dict[str, Any], rows: list[dict[str, Any]]) -> tuple[dict, dict, dict]:
    previous = current["sections"]
    sections = {name: dict(section) for name, section in previous.items()}
    edits, copies = {}, {}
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
    return sections, edits, copies


def _signature_changes(value: Any, section: dict[str, Any], *, where: str) -> list[dict[str, Any]]:
    require(isinstance(value, list), "BAD_TIME_SIG", "time_sig_changes must be a list", where=where)
    bars = section["bars"]
    kept = [row for row in section.get("time_sig_changes", []) if not among(bars, row["bar"])]
    sent, _ = _taken_back([same_value(row) for row in value], [same_value(row) for row in kept])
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


def _section_chords(name: str, value: Any, section: dict[str, Any], active: bool) -> str:
    where = f"chords.{name}"
    require(isinstance(value, str), "BAD_CHORDS", "Chords must be text", where=where)
    written, was = chord_bars(value), chord_bars(section.get("chords"))
    if not active:
        require(written == was, "BAD_SECTION", f"Section {name!r} is not in the song order", where=where)
        return section.get("chords", "")
    bars = section["bars"]
    require(among(bars, len(written)) or written[bars:] == was[bars:len(written)],
            "BAD_CHORDS", f"Section {name} has {bars} bars, but its chords cover {len(written)}", where=where,
            hint="'|' separates bars. Give at most one group of chords per bar.")
    grid = section_grid(section)
    for n, chords in enumerate(written[:bars], 1):
        beats = grid.time_sig(n).numerator
        require(chord_intervals(chords, beats) is not None, "BAD_CHORDS",
                f"Bar {n} of section {name}: the chords' beats must be given for every chord and add up to {beats}, got '{' '.join(chords)}'",
                where=f"{where}.bar{n}", hint="Leave beats out for equal shares, or give beats for every chord. Use G7 for a chord name and G:7 for a duration.")
    result = written[:bars]
    if was[bars:]:
        result = [*result, *([[]] * (bars - len(result))), *was[bars:]]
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
            require(type(value) is int, "BAD_PAYLOAD", "transpose must be an integer", where=f"{where}.transpose",
                    hint="Give a whole number of semitones, such as 1, -2 or 0.")
            after["transpose"] = value
        if "repeat_bars" in row:
            repeat = row["repeat_bars"]
            if not isinstance(repeat, dict) or same_value(repeat) != same_value(before.get("repeat_bars")):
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
            signature = before.get("appended_bars", {}).get("time_sig") or str(section_grid(section).time_sig(section["bars"]))
            after["appended_bars"] = {**form_fields("bars", bars, written), "time_sig": signature}
    structure["occurrence_settings"] = settings_rows(settings)
    return pending


def _write_occurrence_positions(layout: Layout, settings: dict, pending: dict) -> None:
    for (kind, value), (row, unset, present, where) in pending.items():
        key = kind, value
        fields = settings[key]
        for field in OCCURRENCE_POSITIONED:
            if field in unset:
                fields.pop(field, None)
            elif present and field in row:
                occurrence = settings_occurrence(layout, {kind: value})
                hold(fields, field, _occurrence_list(occurrence, field, row[field], fields.get(field, []), f"{where}.{field}"))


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


def _occurrence_list(occurrence: Occurrence, field: str, given: Any, previous: list[dict], where: str) -> list[dict]:
    tempo = field == "tempo_map"
    code = "BAD_TEMPO" if tempo else "BAD_KEY"
    require(isinstance(given, list), code, f"{field} must be a list", where=where)
    kept = [item for item in previous if occurrence.played_tick(item, ramp=bool(item.get("ramp"))) is None]
    sent, _ = _taken_back([entry_identity(item) for item in given], [entry_identity(item) for item in kept])
    out = list(kept)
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


# --- reverted -------------------------------------------------------------


def _reverted(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Put the song back as it was after an earlier change. Everything recorded since stays in the log."""
    _require_role(state, author, ("human",), "revert the song")
    to_revision = p.get("to_revision")
    floor = created_at_revision(state)
    require(state["revision"] > floor, "NOTHING_TO_UNDO", "There is no earlier change to revert to", hint="The song is as it was created.")
    require(
        is_whole(to_revision, floor, state["revision"]),
        "BAD_REVISION",
        f"to_revision must be an earlier change, {floor}-{state['revision'] - 1}, got {to_revision!r}",
        where="to_revision",
        hint=f"get_history lists the changes with their revision; any of them may be named, undone ones too. {floor} is the song as it was created; the song cannot be reverted further.",
    )
    step = p.get("step")
    require(step in (None, "undo", "redo"), "BAD_PAYLOAD", f"Unknown revert step {step!r}", where="step")
    out: dict[str, Any] = {"to_revision": to_revision}
    if step:
        out["step"] = step
    return f"revision {to_revision}", out


# --- effects_set ----------------------------------------------------------


def _effects_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Choose the song's reverb, chorus and delay, and set its equalizer. ``unset`` takes an effect back to its default as a whole, before the settings
    given in the same call; null takes one setting back to its default. Only what changes is recorded."""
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
        given = p[effect]
        allowed = tuple(SETTINGS[effect])
        require(isinstance(given, dict), "BAD_EFFECT", f"'{effect}' must be an object", where=effect, hint=f"Give any of: {', '.join(allowed)}. unset: ['{effect}'] takes it back to its default.")
        refuse_unknown(given, allowed, "BAD_EFFECT", f"{effect} settings", where=effect, hint=f"A {effect} takes: {', '.join(allowed)}.")
        for name, value in given.items():
            if value is not None:
                _gs_value(SETTINGS[effect][name], value, f"{effect}.{name}", "BAD_EFFECT")
        changed = _changed_settings(given, current.get(effect, {}))
        if changed:
            out[effect] = changed
    return "effects", out


# --- track_created --------------------------------------------------------


def _with_library(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Instruments added to the library by a track change, so that one change is one event: each is checked as a
    library_added event would be. Returns the state with them added, for checking the rest, and them as recorded."""
    entries = p.get("library", [])
    require(isinstance(entries, list), "BAD_PAYLOAD", "'library' must be a list", where="library")
    out = []
    for i, entry in enumerate(entries):
        require(isinstance(entry, dict) and entry.get("kind") == "instrument", "BAD_PAYLOAD", "A track change adds instruments only", where=f"library[{i}]")
        _, normalized = _library_added(state, revision, author, entry)
        state = clone(state) if not out else state
        add_to_library(state, revision, author, normalized)
        out.append(normalized)
    return state, out


def _track_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require_role(state, author, ("human",), "create tracks")
    state, library = _with_library(state, revision, author, p)
    track_name = _track_name(p, "track")
    require_new_track_name(state, track_name, where="track")
    instrument = _track_instrument(state, p, where="instrument")
    style = _string(p, "style", where="style", required=False)
    owner = main_agent(state)
    require(owner is not None, "NO_MAIN", "There is no main agent to own the track")
    out = {"track": track_name, "instrument": instrument, "style": style, "owner": owner, **({"library": library} if library else {})}
    if p.get("mix") is not None and (mix := _changed_settings(_mix(p["mix"]), {})):
        out["mix"] = mix
    if p.get("bend_range") is not None:
        out["bend_range"] = _bend_range(p["bend_range"])
    for setting in TUNING_SETTINGS:
        if p.get(setting) is not None:
            out[setting] = _tuning(setting, p[setting])
    if p.get("gs") is not None and (gs := _changed_settings(_gs(p["gs"]), {})):
        out["gs"] = gs
    return track_name, out


def _changed_settings(given: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """The settings given (a mix, GS part settings, an effect's) that differ from ``current``: a new value, or None
    to take one set back to its default. A new track or effect has no current settings, so a None given changes
    nothing there."""
    return {k: v for k, v in given.items() if current.get(k) != v}


MIX_KEYS = tuple(MIX_LEVELS)


def _mix(value: Any) -> dict[str, int | None]:
    """A track's own mix settings, 0-127 each. None for a level means: back to the instrument's default."""
    require(isinstance(value, dict), "BAD_MIX", "'mix' must be an object", where="mix", hint=f"Give any of: {', '.join(MIX_KEYS)}, each 0-{DATA_BYTE_MAX}.")
    refuse_unknown(value, MIX_KEYS, "BAD_MIX", "mix settings", where="mix", hint=f"A track's mix takes: {', '.join(MIX_KEYS)}.")
    for key, level in value.items():
        if level is not None:
            require_whole(level, 0, DATA_BYTE_MAX, "BAD_MIX", f"mix.{key}", where=f"mix.{key}", hint=f"null returns it to the default. For pan, 0 is left, {CENTER_7_BIT} center, {DATA_BYTE_MAX} right.")
    return dict(value)


def _gs(value: Any) -> dict[str, Any]:
    """A track's GS part settings: settings a Roland GS synthesizer keeps for the part the track plays on. None for a
    setting means: back to the synthesizer's own."""
    require(isinstance(value, dict), "BAD_GS", "'gs' must be an object", where="gs", hint="Give the GS part settings to change, for example {\"scale_tuning\": [0, ...]} (see get_guide('channel')).")
    for name in value:
        require(
            name not in TRACK_SETTING_OF,
            "BAD_GS",
            f"'{name}' is the track's own {TRACK_SETTING_OF.get(name)}",
            where=f"gs.{name}",
            hint=f"set_track(track, {TRACK_SETTING_OF.get(name)}=...) sets it for every synthesizer.",
        )
        require(
            name in PART_SETTINGS,
            "BAD_GS",
            f"Unknown GS part setting {name!r}",
            where="gs",
            hint=f"GS part settings: {', '.join(n for n in PART_SETTINGS if '_to_' not in n)}, and <source>_to_<destination> (see get_guide('channel')).",
        )
        if value[name] is not None:
            _gs_value(PART_SETTINGS[name], value[name], f"gs.{name}", "BAD_GS")
    return dict(value)


def _gs_value(parameter: Parameter, value: Any, where: str, code: str) -> None:
    """A value for a GS parameter (a song effect's or a track's part setting)."""
    takes = parameter.takes()
    require(parameter.accepts(value), code, f"{where} must be {takes}, got {value!r}", where=where, hint="null returns it to the default.")


def _bend_range(value: Any) -> int | float:
    """How far a full bend reaches, in semitones and whole cents, as registered parameter 0 sends it."""
    ok = is_number(value, 0, MAX_BEND_RANGE) and value == whole_cents(value) / CENTS_PER_SEMITONE
    require(
        ok,
        "BAD_BEND_RANGE",
        f"bend_range must be semitones from 0 to {MAX_BEND_RANGE}, with at most two decimals (cents), got {value!r}",
        where="bend_range",
        hint="2 is the usual range; 12 allows an octave. A fraction is sent as cents: 2.5 is 2 semitones 50 cents.",
    )
    return value


def _tuning(setting: str, value: Any) -> int | float:
    """A track's fine tuning (cents), coarse tuning (semitones) or modulation depth range (semitones)."""
    low, high, whole = TUNING_SETTINGS[setting]
    unit = "cents" if setting == "fine_tuning" else "semitones"
    require(
        is_number(value, low, high, integral=whole),
        "BAD_TUNING",
        f"{setting} must be {'a whole number' if whole else 'a number'} of {unit} from {low} to {high}, got {value!r}",
        where=setting,
        hint={
            "fine_tuning": "For example 7 for a little sharp, -12.5 for a little flat. unset: ['fine_tuning'] takes it away.",
            "coarse_tuning": "For example -12 to play an octave lower. unset: ['coarse_tuning'] takes it away.",
            "modulation_depth_range": "How far full modulation moves the pitch, for example 0.5 (a quarter tone) or 1. unset: ['modulation_depth_range'] takes it away.",
        }[setting],
    )
    return int(value) if whole else value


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


def _track_updated(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change a track's instrument, style, mix, bend range or name, or (the person only) its owner.

    The person may change any track; an agent only its own tracks, and only as the main agent.
    """
    _require_role(state, author, ("human",), "change tracks")
    track_name, track = _owned_track(state, author, p, person_may=True)
    state, library = _with_library(state, revision, author, p)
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
    if p.get("mix") is not None and (changed := _changed_settings(_mix(p["mix"]), track.get("mix", {}))):
        out["mix"] = changed
    layout = song_layout(state)
    p = _sent_back(layout, track, p, TRACK_PLACED)
    if p.get("bend_range") is not None:
        bend_range = _bend_range(p["bend_range"])
        _check_bends(track_name, [entry["clip"] for _, entry in sorted(state["clips"].get(track_name, {}).items())], bend_range, where="bend_range")
        if bend_range != bend_range_of(track):
            out["bend_range"] = bend_range
    placed: dict[str, list[dict[str, Any]]] = {}  # whole lists of things placed on the song's bars, as written
    if p.get("instrument_changes") is not None:
        placed["instrument_changes"] = _instrument_changes(state, layout, track, p["instrument_changes"])
    if p.get("new_name") is not None:
        new_name = _track_name(p, "new_name")
        if new_name != track_name:
            require_new_track_name(state, new_name, where="new_name", keep=track_name)
            out["new_name"] = new_name
    for field in TRACK_NAMES_HELD:
        if p.get(field) is not None:
            text = _meta_text(p[field], field)
            if text != track.get(field):
                out[field] = text
    for setting in TUNING_SETTINGS:
        if p.get(setting) is not None:
            number = _tuning(setting, p[setting])
            if number != track.get(setting):
                out[setting] = number
    if p.get("mode_messages") is not None:
        placed["mode_messages"] = _mode_messages(layout, p["mode_messages"])
    if p.get("gs") is not None and (changed := _changed_settings(_gs(p["gs"]), track.get("gs", {}))):
        out["gs"] = changed
    placed.update(_placed_exclusive(layout, p))
    if p.get("texts") is not None:
        placed["texts"] = _timed_texts(layout, p["texts"], "texts")
    out.update(_written_whole(layout, track, placed, TRACK_PLACED))
    unset = _unsets_held(p, track, (*TRACK_UNSETTABLE, *TRACK_PLACED))
    if unset:
        out["unset"] = unset
    if p.get("owner") is not None:
        require(author == "human", "FORBIDDEN", "Only the person locks or unlocks a track", where="owner", hint="Ask the person to do it in the studio.")
        owner = _string(p, "owner", where="owner")
        require(
            owner == "human" or role_of(state, owner) is not None,
            "UNKNOWN_AGENT",
            f"Unknown owner {owner!r}",
            where="owner",
            hint=f"The owner is 'human' (locked) or an agent: {', '.join(agents(state)) or 'none'}.",
        )
        if owner != track["owner"]:
            out["owner"] = owner
    return track_name, out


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


def _check_bends(track_name: str, clips: list[dict[str, Any]], bend_range: int | float, *, where: str) -> None:
    """Every bend in these clips of a track, kept ones included, must stay within the track's bend range."""
    for clip in clips:
        widest = max((abs(point[1]) for point in (clip.get("bend") or {}).get("points", [])), default=0)
        require(
            widest <= bend_range,
            "BEND_TOO_WIDE",
            f"{clip_label(track_name, clip['section'])} bends by {widest} semitones, more than {track_name}'s bend range of {bend_range}",
            where=where,
            hint=(
                f"Keep bends within ±{bend_range} semitones, or widen the track's range first: set_track(track, bend_range=N), up to {MAX_BEND_RANGE}. "
                "Bends a clip keeps but does not play count too, since they play again."
            ),
        )


# --- track_deleted --------------------------------------------------------


def _owned_track(state: dict[str, Any], author: str, p: dict[str, Any], *, person_may: bool) -> tuple[str, dict[str, Any]]:
    """The track a change names, which ``author`` may change (``require_owner``)."""
    track_name, track = track_of(state, _string(p, "track", where="track"))
    require_owner(author, track_name, track, person_may=person_may)
    return track_name, track


def _track_deleted(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Remove a track and its clips. The person may delete any track; an agent only its own tracks, and only as the main agent."""
    _require_role(state, author, ("human",), "delete tracks")
    track_name, track = _owned_track(state, author, p, person_may=True)
    return track_name, {"track": track_name}


# --- clips_written --------------------------------------------------------


CLIP_UNSETTABLE = CURVE_FIELDS


def _clips_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    track_name, track = _owned_track(state, author, p, person_may=False)
    require(state["structure"] is not None, "NO_STRUCTURE", "Set the song structure before writing clips", hint="Call set_structure first.")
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
        _check_bends(track_name, [clip], bend_range_of(track), where=f"{clip_label(track_name, section)}.bend")
        out.append(_compiled_clip(layout, clip, where=clip_label(track_name, section)))
    target = clip_label(track_name, ",".join(c["clip"]["section"] for c in out))
    return target, {"track": track_name, "clips": out}


def _empty_curve(source: dict[str, Any]) -> dict[str, Any]:
    """A curve with no points yet, moving as ``source`` does: the curve a kept point of ``source`` joins when the clip
    written has none of it."""
    return {"points": [], **({"shape": source["shape"]} if "shape" in source else {})}


def _with_not_played_parts(layout: Layout, clip: dict[str, Any], before: dict[str, Any], *, where: str) -> dict[str, Any]:
    """A clip written whole (checked first), with what the clip it replaces (``before``) keeps but does not play: the
    write reached only the places the section has now, so the notes and points kept elsewhere stay. One sent back as read
    stays where it was sent; one left out joins the clip. A note or point the section has no place for that is not kept
    is refused.

    A kept note left out goes after the written ones; a kept point joins the curve of its controller, pitch or
    parameter, or a curve of its own, moving on with the shape it had."""
    given = layout.compile_clip(clip, where=where)
    kept = [place for place, _ in layout.compile_clip(before, where=where).not_played] if before else []
    sent, unsent = _taken_back([part_of(clip, place) for place, _ in given.not_played], [part_of(before, place) for place in kept])
    for (_, error), back in zip(given.not_played, sent):
        if not back:  # a place the section does not have
            raise error
    left_out = [kept[n] for n in unsent]
    if not left_out:
        return clip
    out = {**clip, "notes": list(clip.get("notes", []))}
    for place in left_out:
        if place.field == "notes":
            out["notes"].append(part_at(before, place))
            continue
        source = curve_at(before, place)
        value = list(part_at(before, place))
        if place.index is None:
            target = out[place.field] = {**out[place.field]} if out.get(place.field) is not None else _empty_curve(source)
        else:
            curves = out[place.field] = [dict(curve) for curve in out.get(place.field, [])]
            number = curve_number(place.field, source, where=place.path)
            target = next((curve for curve in curves if curve_number(place.field, curve, where=place.path) == number), None)
            if target is None:
                key = CURVE_KEYS[place.field]
                target = {key: source[key], **_empty_curve(source)}
                curves.append(target)
        if len(value) == 2 and curve_shape(source) != curve_shape(target):
            value.append(curve_shape(source))
        points = target["points"] = list(target["points"])
        points.append(value)
    return out


# What checks each event and gives it as recorded: called as an event's handler is (``apply_event``), with the state,
# the revision the event gets, its author and its payload.
_PREPARERS = {
    "project_created": _project_created,
    "song_info_set": _song_info_set,
    "library_added": _library_added,
    "structure_set": _structure_set,
    "effects_set": _effects_set,
    "track_created": _track_created,
    "track_updated": _track_updated,
    "track_deleted": _track_deleted,
    "clips_written": _clips_written,
    "reverted": _reverted,
}
_PREPARERS.update(TAG_PREPARERS)
