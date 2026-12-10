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
from typing import Any

from bandroom.core.layout import Layout, layout_of, song_layout
from bandroom.core.tags import PREPARERS as TAG_PREPARERS
from bandroom.core.placed import nested_overlap, placed_notes
from bandroom.core.state import (
    ANNOTATION_KEYS,
    SONG_PLACED,
    SONG_UNSETTABLE,
    TRACK_PLACED,
    EVENT_TYPES,
    REVERTED,
    apply_event,
    clone,
    SPECIAL_AUTHORS,
    clip_is_empty,
    latest_version,
    main_agent,
    is_drums,
    add_to_library,
    agents,
    resolve_ref,
    role_of,
    created_at_revision,
)
from bandroom.dsl.automation import Curve
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, MAX_BEND_RANGE
from bandroom.dsl.parse import Grid, chord_bars, chord_lengths, format_position, parse_pitch, parse_time_sig, pitch_name
from bandroom.errors import BandroomError, require, require_whole
from bandroom.jsonutil import canonical_json, is_number, is_whole, whole_range
from bandroom.core.inputs import find_name, name_key, require_new_track_name, require_owner, track_of
from bandroom.export.effects import EFFECTS, SETTINGS
from bandroom.export.system_exclusive import RESET_MESSAGES, PART_SETTINGS, TRACK_SETTING_OF, Parameter
from bandroom.export.smf import MODE_CONTROLLERS
from bandroom.export.tempo import fits_midi

LIBRARY_KINDS = ("instrument", "groove", "rhythm", "voicing", "bassline", "motif", "progression", "agent")
INVOKE_METHODS = ("direct", "computer_use", "manual")
AGENT_ROLES = ("main", "player")
# Key names a MIDI key-signature meta event can carry.
KEYS = (
    "C", "G", "D", "A", "E", "B", "F#", "C#", "F", "Bb", "Eb", "Ab", "Db", "Gb", "Cb",
    "Am", "Em", "Bm", "F#m", "C#m", "G#m", "D#m", "A#m", "Dm", "Gm", "Cm", "Fm", "Bbm", "Ebm", "Abm",
)  # fmt: skip

_ITEM_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)*$")


@dataclass(frozen=True)
class Prepared:
    target: str | None
    payload: dict[str, Any]  # as recorded
    recorded: str  # the payload as the log holds it: the text the state was built from
    after: dict[str, Any]  # the state once the event is applied, as the next revision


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
    if type_ != "project_created" and state["song"] is None:
        raise BandroomError("NO_PROJECT", "The project has not been created yet")
    if role_of(state, author) is None and type_ != "project_created":
        raise BandroomError(
            "UNKNOWN_AGENT",
            f"Unknown author {author!r}",
            hint=f"Known agents: {', '.join([*SPECIAL_AUTHORS, *agents(state)])}.",
        )
    target, normalized = _PREPARERS[type_](state, author, payload)
    # applied as the log holds it, and read once more for the caller: the state shares no object with anyone
    recorded = canonical_json(normalized)
    normalized = json.loads(recorded)
    after = clone(state)
    apply_event(after, state["revision"] + 1, author, type_, json.loads(recorded), state_at=state_at)
    if type_ in _CHANGES_SONG:
        require(
            _song_content(after) != _song_content(state),
            "NO_CHANGE",
            "This would change nothing in the song",
            hint="The song already is this way; get_state shows it. Nothing was recorded.",
        )
        if type_ in _MOVES_NOTES:
            _check_no_nested_notes(after)
    return Prepared(target, normalized, recorded, after)


# Events after which notes may sit differently against each other: new clips, a new structure or new time signatures.
_MOVES_NOTES = ("clips_written", "structure_set", "song_info_set")
# Events that change what the song is; one that leaves it as it was is refused rather than recorded.
_CHANGES_SONG = ("clips_written", "structure_set", "tempo_set", "song_info_set", "effects_set", "track_updated", REVERTED)


def _song_content(state: dict[str, Any]) -> dict[str, Any]:
    """The song without the record of who wrote what when: what a change must alter to count as one."""
    clips = {
        track: {section: {k: v for k, v in entry.items() if k not in ("author", "revision")} for section, entry in sections.items()}
        for track, sections in state["clips"].items()
    }
    return {**{k: v for k, v in state.items() if k not in ("revision", "clips", *ANNOTATION_KEYS)}, "clips": clips}


def _check_no_nested_notes(state: dict[str, Any]) -> None:
    """No note may lie inside a longer note of the same pitch on its track: a MIDI file cannot keep the two apart."""
    layout = song_layout(state)
    for track_name in sorted(state["clips"]):
        found = nested_overlap(placed_notes(layout, layout.compile_track(track_name, state["clips"][track_name])))
        if found is None:
            continue
        outer, inner = found
        name = pitch_name(inner.pitch)
        inside, around = inner.occurrence.name, outer.occurrence.name
        raise BandroomError(
            "NESTED_NOTES",
            f"On {track_name}, the {name} at {inside} {format_position(inner.note.start, layout.grids[inside])} "
            f"starts and ends inside a longer {name} from {around} {format_position(outer.note.start, layout.grids[around])}",
            where=f"{track_name}@{inside}",
            hint=(
                "In MIDI a note's end stops the earliest note of that pitch still sounding, so the shorter note would cut the longer one. "
                "End the longer note before the shorter one starts, or let the shorter one end at or after the longer one."
            ),
        )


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


def _project_created(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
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
    "title", "key", "time_sig", "time_sig_changes", "key_changes",
    "copyright", "sequence_number", "smpte_offset", "markers", "cue_points", "texts", "system_exclusive", "sequencer_specific", "unset",
)
# Track fields with no default value: `unset` takes them away (the song's: state.SONG_UNSETTABLE).
TRACK_UNSETTABLE = ("program_name", "device_name", "fine_tuning", "coarse_tuning", "modulation_depth_range", "gs")
# `unset` also takes away whole lists of things placed on the song's bars (state.SONG_PLACED, TRACK_PLACED), what is kept but not played included.
UNSET_LISTS = "A list given as [] is emptied on the song's bars; unset takes the whole list away, what is kept but not played included."
# A track's tuning and modulation depth range, sent as registered parameters (RPN 1, 2 and 5): (lowest, highest, whole numbers only).
TUNING_SETTINGS = {"fine_tuning": (-100, 100, False), "coarse_tuning": (-64, 63, True), "modulation_depth_range": (0, 127, False)}
# Channel mode messages a track may send (CC120-127 but local control, which sets up a device rather than playing music).
MODE_MESSAGES = tuple(MODE_CONTROLLERS)
SMPTE_RATES = (24, 25, 29.97, 30)  # frames per second an SMPTE offset may count in


def _song_info_set(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change the song's title, key and time signature, and where in the song the time signature or key changes."""
    _require_role(state, author, ("human",), "change the song's title, key or time signature")
    unknown = set(p) - set(SONG_INFO_FIELDS)
    require(not unknown, "BAD_PAYLOAD", f"Unknown song info fields: {sorted(unknown)}", hint=f"Song info takes: {', '.join(SONG_INFO_FIELDS)}.")
    song = state["song"]
    structure = state.get("structure")
    total_bars = sum(section["bars"] for section in structure["sections"]) if structure else None
    out: dict[str, Any] = {}
    if p.get("title") is not None:
        out["title"] = _title(p)
    if p.get("key") is not None:
        out["key"] = _key_value(p["key"], "key")
    if p.get("time_sig") is not None:
        out["time_sig"] = str(parse_time_sig(_string(p, "time_sig", where="time_sig"), where="time_sig"))
    if p.get("time_sig_changes") is not None:
        out["time_sig_changes"] = _bar_changes(
            p["time_sig_changes"], "time_sig_changes", "time_sig", total_bars, lambda v, where: str(parse_time_sig(v, where=where)), code="BAD_TIME_SIG", called="time signature"
        )
    if p.get("key_changes") is not None:
        out["key_changes"] = _bar_changes(p["key_changes"], "key_changes", "key", total_bars, _key_value, code="BAD_KEY", called="key")
    if p.get("copyright") is not None:
        out["copyright"] = _meta_text(p["copyright"], "copyright")
    if p.get("sequence_number") is not None:
        number = p["sequence_number"]
        require_whole(number, 0, 65535, "BAD_META", "sequence_number", where="sequence_number")
        out["sequence_number"] = number
    if p.get("smpte_offset") is not None:
        out["smpte_offset"] = _smpte_offset(p["smpte_offset"])
    unset = [name for name in _unset(p.get("unset"), (*SONG_UNSETTABLE, *SONG_PLACED), code="BAD_PAYLOAD", given=p, hint=UNSET_LISTS) if name in song]
    # Markers, cue points and texts sit on the bars of the song as it will be.
    will_be = {k: v for k, v in {**song, **out}.items() if k not in unset}
    layout = layout_of(will_be, structure["sections"]) if structure else Layout()
    for field in ("markers", "cue_points", "texts"):
        if p.get(field) is not None:
            out[field] = _timed_texts(layout, p[field], field)
    out.update(_placed_exclusive(layout, p))
    out.update(_with_kept(layout, song, {k: v for k, v in out.items() if k in SONG_PLACED}))
    out = {k: v for k, v in out.items() if song.get(k, [] if k in SONG_PLACED else None) != v}
    if unset:
        out["unset"] = unset
    if structure and ({"time_sig", "time_sig_changes"} & set(out) or "time_sig_changes" in unset):
        compiled = _refit_time_sigs(state, layout)
        if compiled:
            out["compiled"] = compiled
    return "song_info", out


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
    require(isinstance(value, dict) and not set(value) - set(keys), "BAD_META", f"'smpte_offset' takes {', '.join(keys)}", where="smpte_offset",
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
            data = _bytes(item["data"], 127, f"{where}.data", "BAD_SYSTEM_EXCLUSIVE", "Bytes between F0 and F7 are 0-127; leave F0 and F7 out.")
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
    end: str | None = None,
    may_share: Callable[[dict[str, Any], dict[str, Any]], bool] = lambda before, item: False,
    order_hint: str = "",
) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """A list of things placed on the song's bars, each {bar, beat?, tick?, ...}, in time order.

    Returns, for each, where it is in the call, the item as given and its position as recorded (beat and tick only
    where they are not the first). ``one_per_position``: no two share a position, except where ``may_share(before, item)``
    allows it. ``after_start``: none sits at the very start. ``end``: what may sit at the end of the song (see
    ``_song_position``).
    """
    example = f'{{"bar": 9, "{takes[0]}": ...}}'
    require(isinstance(value, list), code, f"'{field}' must be a list", where=field, hint=f"For example [{example}]; an empty list removes them.")
    require(layout.total_bars > 0 or not value, "NO_STRUCTURE", f"'{field}' needs the song's structure", where=field, hint="Call set_structure first.")
    out: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for i, item in enumerate(value):
        where = f"{field}[{i}]"
        extra = sorted(set(item) - {"bar", "beat", "tick", *takes}) if isinstance(item, dict) else []
        require(
            isinstance(item, dict) and not extra,
            code,
            f"Each entry of '{field}' takes bar, beat, tick and {', '.join(takes)}" + (f", not {', '.join(map(repr, extra))}" if extra else ""),
            where=where,
            hint=f"For example {example}.",
        )
        position = _song_position(layout, item, where=where, code=code, end=end)
        if out:
            _, before, at = out[-1]
            last = (at["bar"], at.get("beat", 1), at.get("tick", 0))
            in_order = position > last or position == last and (not one_per_position or may_share(before, item))
        else:
            in_order = not after_start or position > (1, 1, 0)
        require(
            in_order,
            code,
            f"'{field}' must be in time order" + (", one per position" if one_per_position else "") + (", after the start of the song" if after_start else ""),
            where=where,
            hint=f"List them from first to last. {order_hint}".strip(),
        )
        bar, beat, tick = position
        out.append((where, item, {"bar": bar, **({"beat": beat} if beat != 1 else {}), **({"tick": tick} if tick else {})}))
    return out


def _with_kept(layout: Layout, owner: dict[str, Any], written: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """Whole lists of things placed on the song's bars, written for the song or a track (``owner``), as they will be kept.

    A written list replaces what the owner has on the song's bars as this call leaves them. What it keeps but does not
    play (``Layout.kept``) was out of the write's reach, so it stays, in time order, until the song has that place again
    or ``unset`` takes the list away.
    """
    return {
        field: sorted([*entries, *(item for item in owner.get(field, []) if layout.kept(item))], key=lambda item: (item["bar"], item.get("beat", 1), item.get("tick", 0)))
        for field, entries in written.items()
    }


def _song_position(layout: Layout, item: dict[str, Any], *, where: str, code: str, end: str | None = None) -> tuple[int, int, int]:
    """A bar, beat and tick inside the song. ``end``: what may sit at bar total+1, beat 1, the end of the song (None: nothing may)."""
    total = layout.total_bars
    bar, beat, tick = item.get("bar"), item.get("beat", 1), item.get("tick", 0)
    require_whole(
        bar, 1, total + 1 if end else total, code, f"{where}.bar", where=f"{where}.bar",
        hint=f"Bars are counted over the whole song, which has {total}." + (f" {end} may sit on bar {total + 1}, beat 1: the end of the song." if end else ""),
    )  # fmt: skip
    if bar == total + 1:
        require(beat == 1 and tick == 0, code, f"Bar {total + 1} is the end of the song: only its beat 1, tick 0 is a position", where=f"{where}.bar", hint=f"{end} may sit on bar {total + 1}, beat 1.")
        return bar, beat, tick
    row = layout.bars[bar - 1]
    require_whole(beat, 1, row.numerator, code, f"{where}.beat", where=f"{where}.beat", hint="Leave beat out for the first beat.")
    require_whole(
        tick, 0, row.beat_ticks - 1, code, f"{where}.tick", where=f"{where}.tick",
        hint=f"tick places it between beats: 0-{row.beat_ticks - 1} ticks after the beat ({row.beat_ticks} to a beat here). Leave it out to be on the beat.",
    )
    return bar, beat, tick


def _unset(value: Any, allowed: tuple[str, ...], *, code: str, hint: str, given: dict[str, Any] | None = None) -> list[str]:
    """What ``unset`` names, for every tool that takes it: names from ``allowed``. With ``given``, none may also be
    given a new value in the same call."""
    if value is None:
        return []
    require(isinstance(value, list) and all(_named(name, allowed) for name in value), code, f"'unset' takes a list of: {', '.join(allowed)}", where="unset", hint=hint)
    both = [name for name in value if given is not None and given.get(name) is not None]
    require(not both, code, f"{', '.join(both)} cannot be set and unset at once", where="unset")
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


def _bar_changes(value: Any, field: str, what: str, total_bars: int | None, check: Any, *, code: str, called: str) -> list[dict[str, Any]]:
    """Changes that take effect at a bar of the song: [{"bar": n, what: value}], in order, from bar 2. They are set
    by bar alone, so they may come before the song has a structure. ``code`` answers every mistake in them; ``called``
    is what the song's own value at bar 1 is called."""
    require(isinstance(value, list), code, f"'{field}' must be a list", where=field, hint=f'For example [{{"bar": 9, "{what}": ...}}]; an empty list removes them.')
    out, last = [], 1
    for i, change in enumerate(value):
        where = f"{field}[{i}]"
        require(isinstance(change, dict) and set(change) == {"bar", what}, code, f"Each change takes exactly bar and {what}", where=where)
        bar = change["bar"]
        require(
            is_whole(bar) and bar > last and (total_bars is None or bar <= total_bars),
            code,
            f"{where}.bar must be a bar of the song after the one before it, from 2" + (f" to {total_bars}" if total_bars else ""),
            where=f"{where}.bar",
            hint=f"Bars count over the whole song. Bar 1 is the song's own {called}: set it with {what}.",
        )
        out.append({"bar": bar, what: check(change[what], f"{where}.{what}")})
        last = bar
    return out


def _refit_time_sigs(state: dict[str, Any], layout: Layout) -> dict[str, Any]:
    """With new time signatures, repeated sections, clips, chords and tempo changes must all still fit. Returns the clips' new compiled hashes."""

    def conflict(track_name: str, section: str, exc: BandroomError) -> BandroomError:
        return BandroomError(
            "TIME_SIG_CONFLICT",
            f"With these time signatures the clip on {track_name} in {section} no longer fits: {exc.message}",
            where=exc.where,
            hint="Rewrite that clip for the new time signatures first, or keep the time signature there.",
        )

    structure = state["structure"]
    _check_repeats_keep_their_time_sigs(layout)
    compiled = _refit_clips(state, layout, {}, conflict)
    _kept(lambda: _chords(None, structure["chords"], layout, {}), "chords", "With these time signatures a section's chords no longer fit", "Change those chords with set_structure first.")
    _kept(lambda: _tempo_changes(layout, structure["tempo_map"]), "tempo_map", "With these time signatures a tempo change no longer fits", "Move that tempo change with set_tempo first.")
    return compiled


def _kept(check: Callable[[], Any], where: str, message: str, hint: str) -> Any:
    """Check something the call keeps as it is (``where``); when it no longer fits, say so, since the caller did not give it."""
    try:
        return check()
    except BandroomError as exc:
        raise BandroomError(exc.code, f"{message}: {exc.message}", where=where, hint=hint) from exc


def _refit_clips(state: dict[str, Any], layout: Layout, copies: dict[str, str], conflict: Callable[[str, str, BandroomError], BandroomError]) -> dict[str, Any]:
    """Compile every clip again on the song's new bars, new copies included.

    A section that leaves the song must hold nothing, unless its clips move on as a copy under a new name.
    Returns what each clip compiles to now where that changed: {track: {section: {compiled_hash, compiler}}}.
    """
    moved = set(copies.values())
    out: dict[str, Any] = {}
    for track_name, by_section in sorted(state["clips"].items()):
        placed = {**by_section, **{name: by_section[source] for name, source in copies.items() if source in by_section}}
        for section, entry in sorted(placed.items()):
            if section not in layout.grids:
                if section in moved or clip_is_empty(entry["clip"]):
                    continue
                raise BandroomError(
                    "STRUCTURE_CONFLICT",
                    f"Section {section} still has notes or automation on {track_name}",
                    where=f"{track_name}@{section}",
                    hint=(
                        f"Keep {section}; or empty its clips first (write_clips with \"notes\": [] and no automation on each track that plays it); "
                        f"or rename it by adding a section with \"copy_of\": \"{section}\"."
                    ),
                )
            try:
                compiled = layout.compile_clip({**entry["clip"], "section": section}, where=f"{track_name}@{section}")
            except BandroomError as exc:
                raise conflict(track_name, section, exc) from exc
            if (compiled.hash, compiled.compiler) != (entry["compiled_hash"], entry["compiler"]):
                out.setdefault(track_name, {})[section] = {"compiled_hash": compiled.hash, "compiler": compiled.compiler}
    return out


# --- library_added --------------------------------------------------------


def _library_added(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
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
    return f"{item_id}@{version}", payload


def check_patch(numbers: dict[str, Any], *, code: str, where: str, hint: str | None = None) -> None:
    """The numbers that choose a sound: program, bank (bank select MSB, CC0) and bank_lsb (CC32), each 0-127, and
    drums (true for a drum kit, which is chosen by its program, not a bank)."""
    for field in ("program", "bank", "bank_lsb"):
        if field == "program" or field in numbers:
            value = numbers.get(field)
            require_whole(value, 0, 127, code, f"{where}.{field}", where=f"{where}.{field}", hint=hint)
    drums = numbers.get("drums", False)
    require(isinstance(drums, bool), code, "'drums' must be true or false", where=f"{where}.drums", hint=hint)
    require(not (drums and numbers.get("bank")), code, "A drum kit is chosen by its program, not a bank", where=f"{where}.bank", hint=hint)


def _check_instrument(state: dict[str, Any], item_id: str, body: dict[str, Any]) -> None:
    unknown = set(body) - {"program", "bank", "bank_lsb", "name", "drums", "range", "soundfont"}
    require(not unknown, "BAD_PAYLOAD", f"Unknown instrument fields: {sorted(unknown)}", where="body")
    check_patch(body, code="BAD_PAYLOAD", where="body")
    require(isinstance(body.get("name", ""), str), "BAD_PAYLOAD", "Instrument 'name' must be text", where="body.name")
    if "soundfont" in body:
        font = body["soundfont"]
        parts = font.split("/") if isinstance(font, str) else []
        require(
            bool(parts) and all(part and part not in (".", "..") for part in parts) and "\\" not in font
            and font.lower().endswith((".sf2", ".sf3")),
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


def _structure_set(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require_role(state, author, ("human",), "change the song structure")
    unknown = set(p) - {"sections", "chords", "tempo_map"}
    require(not unknown, "BAD_PAYLOAD", f"Unknown structure fields: {sorted(unknown)}", hint="A structure takes sections, chords and tempo_map; copy_of goes on a section.")
    sections = p.get("sections")
    require(isinstance(sections, list) and sections, "BAD_PAYLOAD", "'sections' must be a non-empty list", where="sections")
    current = state.get("structure") or {"sections": [], "chords": {}, "tempo_map": []}
    current_names = list(dict.fromkeys(s["name"] for s in current["sections"]))
    normalized: list[dict[str, Any]] = []
    lengths: dict[str, int] = {}
    copies: dict[str, str] = {}  # new section name -> the existing section whose clips and chords it starts with
    # The list calls sections by name, matched as every call matches names (name_key): names that match call one
    # section. It keeps the name the song has (or the list first gives), unless a copy of that very section gives it
    # another spelling: the copy takes its place, so this is how a section's name is respelled.
    spelling: dict[str, str] = {}
    for section in sections:
        if isinstance(section, dict) and isinstance(section.get("name"), str) and section.get("copy_of") is not None:
            itself = find_name(current_names, section["name"])
            if itself is not None and itself == find_name(current_names, section["copy_of"]):
                spelling.setdefault(name_key(itself), section["name"])
    for name in current_names:
        spelling.setdefault(name_key(name), name)
    for i, section in enumerate(sections):
        where = f"sections[{i}]"
        require(isinstance(section, dict), "BAD_PAYLOAD", "Each section must be an object", where=where)
        given = _name(section.get("name"), code="BAD_SECTION", what="section", where=f"{where}.name")
        name = spelling.setdefault(name_key(given), given)
        bars = section.get("bars")
        require_whole(bars, 1, None, "BAD_SECTION", f"{where}.bars", where=f"{where}.bars", hint=f"Every section needs its length in bars ({name}).")
        require(
            lengths.setdefault(name, bars) == bars,
            "BAD_SECTION",
            f"Section {name} occurs with different lengths ({lengths[name]} and {bars} bars)",
            where=where,
            hint="Repeated sections share their clips, so they must have the same length. Use another name for a variation.",
        )
        normalized.append({"name": name, "bars": bars})
        unknown = set(section) - {"name", "bars", "copy_of", "start_bar"}  # start_bar: as the summary lists sections; worked out again here
        require(not unknown, "BAD_SECTION", f"Unknown section fields: {sorted(unknown)}", where=where, hint="A section takes name, bars and copy_of.")
        if section.get("copy_of") is not None:
            source = find_name(current_names, section["copy_of"])
            if source is None:
                raise BandroomError(
                    "BAD_SECTION",
                    f"Section {name} cannot copy {section['copy_of']!r}: there is no such section in the song now",
                    where=f"sections.{name}.copy_of",
                    hint=f"Sections now: {', '.join(sorted(current_names)) or 'none'}.",
                )
            require(
                copies.setdefault(name, source) == source,
                "BAD_SECTION",
                f"Section {name} is said to copy both {copies[name]} and {source}",
                where=f"{where}.copy_of",
            )
    for name, source in sorted(copies.items()):
        where = f"sections.{name}.copy_of"
        itself = find_name(current_names, name)
        require(
            itself is None or itself == source != name,  # a new section, or that section respelled
            "BAD_SECTION",
            f"Section {name!r} already exists; only a new section can start as a copy",
            where=where,
            hint=f"To keep {name!r} as it is, leave copy_of out. For a new copy, pick a name the song does not use yet.",
        )
    layout = layout_of(state["song"], normalized)
    _check_repeats_keep_their_time_sigs(layout)

    def conflict(track_name: str, section: str, exc: BandroomError) -> BandroomError:
        if section in copies:
            return BandroomError(
                "STRUCTURE_CONFLICT",
                f"Section {section} is too short for {track_name}'s clip from {copies[section]}: {exc.message}",
                where=f"sections.{section}.copy_of",
                hint=f"Give {section} at least as many bars as {copies[section]} has, and room after it for notes that run on.",
            )
        return BandroomError(
            "STRUCTURE_CONFLICT",
            f"The new structure breaks the clip on {track_name} in {section}: {exc.message}",
            where=exc.where,
            hint="Keep the section long enough and leave room after it for notes that run on, or rewrite the clip first.",
        )

    compiled = _refit_clips(state, layout, copies, conflict)
    # Chords and tempo changes left out are kept: the chords as far as the new lengths reach, the tempo changes on their bars.
    if p.get("chords") is None:
        chords = _kept(lambda: _chords(None, current["chords"], layout, copies), "chords", "A section's chords were kept and no longer fit", "Pass chords in this call; get_state with detail='song' shows the current ones.")
    else:
        chords = _chords(p["chords"], current["chords"], layout, copies)
    if p.get("tempo_map") is None:
        tempos = _kept(
            lambda: _tempo_changes(layout, current["tempo_map"]),
            "tempo_map",
            "The song's tempo changes were kept, and one of them no longer fits the new length",
            "Tempo changes stay on their bars. Pass tempo_map in this call with bars that fit the new structure (an empty list removes them); get_state with detail='song' shows the current ones.",
        )
    else:
        tempos = _tempo_changes(layout, p["tempo_map"])
    payload: dict[str, Any] = {"sections": normalized, "chords": chords, "tempo_map": tempos}
    if copies:  # recorded only when used
        payload["copy_of"] = {k: copies[k] for k in sorted(copies)}
    if compiled:
        payload["compiled"] = compiled
    return "structure", payload


def _chords(given: Any, current: dict[str, str], layout: Layout, copies: dict[str, str]) -> dict[str, str]:
    """The song's chords by section. Given chords replace them all; otherwise the current ones stay for the sections that
    stay. A new copy starts with its source's chords unless given its own. Kept and copied chords are cut to the bars
    their section has now; given ones must fit as they are."""
    lengths = layout.lengths()
    if given is None:
        chords = {name: chord_bars(text)[: lengths[name]] for name, text in current.items() if name in lengths}
    else:
        require(isinstance(given, dict), "BAD_PAYLOAD", "'chords' must map section names to chord strings", where="chords")
        chords = {}
        for called, text in given.items():
            name = find_name(lengths, called)
            require(name is not None, "BAD_SECTION", f"Chords given for unknown section {called!r}", where=f"chords.{called}")
            require(name not in chords, "BAD_SECTION", f"Chords given twice for section {name}", where=f"chords.{called}")
            require(isinstance(text, str), "BAD_PAYLOAD", "Chords must be a string", where=f"chords.{called}")
            chords[name] = chord_bars(text)
    for name, source in copies.items():
        if name not in chords and source in current:
            chords[name] = chord_bars(current[source])[: lengths[name]]
    return {name: _chords_text(name, chords[name], layout.grids[name], lengths[name]) for name in sorted(chords)}


def _chords_text(section: str, written: list[list[str]], grid: Grid, bars: int) -> str:
    """Check one section's chords, bar by bar, and give them in their recorded form: bars separated by ' | '.

    The chord names themselves are free text. What is checked is what the bars
    and beats mean, because the automatic pedal follows them.
    """
    where = f"chords.{section}"
    require(
        len(written) <= bars,
        "BAD_CHORDS",
        f"Section {section} has {bars} bars, but its chords cover {len(written)}",
        where=where,
        hint="'|' separates bars. Give at most one group of chords per bar; several chords in one bar go between the same two bar lines.",
    )
    for i, bar in enumerate(written, start=1):
        require(
            chord_lengths(bar, grid.time_sig(i).numerator) is not None,
            "BAD_CHORDS",
            f"Bar {i} of section {section}: the chords' beats must be given for every chord and add up to {grid.time_sig(i).numerator}, got '{' '.join(bar)}'",
            where=f"{where}.bar{i}",
            hint=(
                f"Either give no beats (the chords share the bar evenly) or give them for each chord, for example 'Dm7:{grid.time_sig(i).numerator - 1} G7:1'. "
                "A number after ':' is read as beats, so write G7, not G:7."
            ),
        )
    return " | ".join(" ".join(bar) for bar in written)


def _tempo_changes(layout: Layout, tempo_map: Any) -> list[dict[str, Any]]:
    """Check the tempo changes of a song laid out on these bars and give them in their recorded form."""
    tempos = []
    changes = _positioned(
        layout, tempo_map, "tempo_map", code="BAD_TEMPO", takes=("bpm", "ramp"), one_per_position=True,
        end="Only a gradual change (ramp: true)",
        # A sudden change may share its position with the gradual one before it: arrive, then jump (ritardando, then a tempo).
        may_share=lambda before, item: before.get("ramp") is True and not item.get("ramp"),
        order_hint="Two changes share a position only as a gradual one followed by a sudden one.",
    )
    for where, change, at in changes:
        ramp = change.get("ramp", False)
        require(isinstance(ramp, bool), "BAD_TEMPO", "ramp must be true or false", where=f"{where}.ramp", hint="Use ramp: true for a gradual change; leave it out for a sudden one.")
        require(
            ramp or at["bar"] <= layout.total_bars,
            "BAD_TEMPO",
            f"Only a gradual change may sit at the end of the song, bar {at['bar']}",
            where=f"{where}.bar",
            hint=f"Bars are counted over the whole song, which has {layout.total_bars}. Only a gradual change (ramp: true) may sit on bar {at['bar']}, beat 1: it arrives as the song ends.",
        )
        tempos.append({**at, "bpm": _bpm(change.get("bpm"), f"{where}.bpm"), **({"ramp": True} if ramp else {})})
    return tempos


def _tempo_set(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change the tempo changes only; the sections and chords stay."""
    _require_role(state, author, ("human",), "change the song's tempo")
    structure = state.get("structure")
    require(structure is not None, "NO_STRUCTURE", "Set the song structure before its tempo changes", hint="Call set_structure first.")
    return "tempo", {"tempo_map": _tempo_changes(song_layout(state), p.get("tempo_map") or [])}


def _check_repeats_keep_their_time_sigs(layout: Layout) -> None:
    """A repeated section shares its clips, so at every occurrence its bars must have the same time signatures."""
    for name, first, other in layout.repeat_conflicts():
        raise BandroomError(
            "TIME_SIG_CONFLICT",
            f"Section {name} starts at bar {first} and again at bar {other}, and its bars have different time signatures there",
            where=f"sections.{name}",
            hint=f"Repeated sections share their clips. Give the occurrence at bar {other} its own name (copy_of: \"{name}\"), or move the time signature change.",
        )


# --- reverted -------------------------------------------------------------


def _reverted(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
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


def _effects_set(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Choose the song's reverb, chorus and delay, and set its equalizer. ``unset`` takes an effect back to its default as a whole, before the settings
    given in the same call; null takes one setting back to its default. Only what changes is recorded."""
    _require_role(state, author, ("human",), "change the song's effects")
    unknown_effects = set(p) - {*EFFECTS, "unset"}
    require(not unknown_effects, "BAD_EFFECT", f"Unknown effects: {sorted(unknown_effects)}", hint=f"The song has: {', '.join(EFFECTS)}.")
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
        unknown = set(given) - set(allowed)
        require(not unknown, "BAD_EFFECT", f"Unknown {effect} settings: {sorted(unknown)}", where=effect, hint=f"A {effect} takes: {', '.join(allowed)}.")
        changed: dict[str, Any] = {}
        for name, value in given.items():
            if value is not None:
                _gs_value(SETTINGS[effect][name], value, f"{effect}.{name}", "BAD_EFFECT")
            if current.get(effect, {}).get(name) != value:
                changed[name] = value
        if changed:
            out[effect] = changed
    return "effects", out


# --- track_created --------------------------------------------------------


def _with_library(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Instruments added to the library by a track change, so that one change is one event: each is checked as a
    library_added event would be. Returns the state with them added, for checking the rest, and them as recorded."""
    entries = p.get("library", [])
    require(isinstance(entries, list), "BAD_PAYLOAD", "'library' must be a list", where="library")
    out = []
    for i, entry in enumerate(entries):
        require(isinstance(entry, dict) and entry.get("kind") == "instrument", "BAD_PAYLOAD", "A track change adds instruments only", where=f"library[{i}]")
        _, normalized = _library_added(state, author, entry)
        state = clone(state) if not out else state
        add_to_library(state, state["revision"] + 1, author, normalized)
        out.append(normalized)
    return state, out


def _track_created(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require_role(state, author, ("human",), "create tracks")
    state, library = _with_library(state, author, p)
    track_name = _track_name(p, "track")
    require_new_track_name(state, track_name, where="track")
    instrument = resolve_ref(state, _string(p, "instrument", where="instrument"), "instrument", where="instrument")
    style = _string(p, "style", where="style", required=False)
    owner = main_agent(state)
    require(owner is not None, "NO_MAIN", "There is no main agent to own the track")
    out = {"track": track_name, "instrument": instrument, "style": style, "owner": owner, **({"library": library} if library else {})}
    if p.get("mix") is not None:
        mix = {k: v for k, v in _mix(p["mix"]).items() if v is not None}
        if mix:
            out["mix"] = mix
    if p.get("bend_range") is not None:
        out["bend_range"] = _bend_range(p["bend_range"])
    for setting in TUNING_SETTINGS:
        if p.get(setting) is not None:
            out[setting] = _tuning(setting, p[setting])
    if p.get("gs") is not None:
        gs = {k: v for k, v in _gs(p["gs"]).items() if v is not None}
        if gs:
            out["gs"] = gs
    return track_name, out


MIX_KEYS = ("volume", "pan", "reverb", "chorus", "delay")


def _mix(value: Any) -> dict[str, int | None]:
    """A track's own mix settings, 0-127 each. None for a level means: back to the instrument's default."""
    require(isinstance(value, dict), "BAD_MIX", "'mix' must be an object", where="mix", hint=f"Give any of: {', '.join(MIX_KEYS)}, each 0-127.")
    unknown = set(value) - set(MIX_KEYS)
    require(not unknown, "BAD_MIX", f"Unknown mix settings: {sorted(unknown)}", where="mix", hint=f"A track's mix takes: {', '.join(MIX_KEYS)}.")
    for key, level in value.items():
        if level is not None:
            require_whole(level, 0, 127, "BAD_MIX", f"mix.{key}", where=f"mix.{key}", hint="null returns it to the default. For pan, 0 is left, 64 center, 127 right.")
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
    ok = is_number(value, 0, MAX_BEND_RANGE) and value == round(value * 100) / 100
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
    number = is_number(value) and (not whole or float(value).is_integer())
    unit = "cents" if setting == "fine_tuning" else "semitones"
    require(
        number and low <= value <= high,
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
            require_whole(channels, 0, 16, "BAD_MODE_MESSAGE", f"{where}.channels", where=f"{where}.channels", hint="0 asks for as many as the synthesizer has voices.")
            entry["channels"] = channels
        else:
            require("channels" not in item, "BAD_MODE_MESSAGE", "Only mono_on takes 'channels'", where=f"{where}.channels")
        out.append(entry)
    return out


# --- track_updated --------------------------------------------------------


def _track_updated(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change a track's instrument, style, mix, bend range or name, or (the person only) its owner.

    The person may change any track; an agent only its own tracks, and only as the main agent.
    """
    _require_role(state, author, ("human",), "change tracks")
    track_name, track = track_of(state, _string(p, "track", where="track"))
    require_owner(author, track_name, track, person_may=True)
    state, library = _with_library(state, author, p)
    out: dict[str, Any] = {"track": track_name, **({"library": library} if library else {})}
    if p.get("instrument") is not None:
        instrument = resolve_ref(state, _string(p, "instrument", where="instrument"), "instrument", where="instrument")
        was_drums = is_drums(state, track["instrument"])
        require(
            is_drums(state, instrument) == was_drums,
            "BAD_INSTRUMENT",
            "A drum track stays a drum kit, and a pitched track stays pitched",
            where="instrument",
            hint="Drum notes are drum sounds, not pitches. Create a new track for the other kind.",
        )
        if instrument != track["instrument"]:
            out["instrument"] = instrument
    if p.get("style") is not None:
        style = _string(p, "style", where="style")
        if style != track["style"]:
            out["style"] = style
    if p.get("mix") is not None:
        current = track.get("mix", {})
        changed = {k: v for k, v in _mix(p["mix"]).items() if current.get(k) != v}
        if changed:
            out["mix"] = changed
    layout = song_layout(state)
    if p.get("bend_range") is not None:
        bend_range = _bend_range(p["bend_range"])
        written = sorted(state["clips"].get(track_name, {}).items())
        _check_bends(track_name, [(section, layout.compile_clip(entry["clip"], where=f"{track_name}@{section}").curves) for section, entry in written], bend_range, where="bend_range")
        if bend_range != track.get("bend_range", DEFAULT_BEND_RANGE):
            out["bend_range"] = bend_range
    placed: dict[str, list[dict[str, Any]]] = {}  # whole lists of things placed on the song's bars, as written
    if p.get("instrument_changes") is not None:
        placed["instrument_changes"] = _instrument_changes(state, layout, track, p["instrument_changes"])
    if p.get("new_name") is not None:
        new_name = _track_name(p, "new_name")
        if new_name != track_name:
            require_new_track_name(state, new_name, where="new_name", keep=track_name)
            out["new_name"] = new_name
    for field in ("program_name", "device_name"):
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
    if p.get("gs") is not None:
        current = track.get("gs", {})
        changed = {k: v for k, v in _gs(p["gs"]).items() if current.get(k) != v}
        if changed:
            out["gs"] = changed
    placed.update(_placed_exclusive(layout, p))
    if p.get("texts") is not None:
        placed["texts"] = _timed_texts(layout, p["texts"], "texts")
    out.update({field: entries for field, entries in _with_kept(layout, track, placed).items() if entries != track.get(field, [])})
    unset = [name for name in _unset(p.get("unset"), (*TRACK_UNSETTABLE, *TRACK_PLACED), code="BAD_PAYLOAD", given=p, hint=UNSET_LISTS) if name in track]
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



def _instrument_changes(state: dict[str, Any], layout: Layout, track: dict[str, Any], changes: Any) -> list[dict[str, Any]]:
    """Where a track changes instrument during the song, in time order; its own instrument plays from the start."""
    drums = is_drums(state, track["instrument"])
    out = []
    for where, item, at in _positioned(layout, changes, "instrument_changes", code="BAD_INSTRUMENT_CHANGE", takes=("instrument",), one_per_position=True, after_start=True,
        order_hint="What the track has at the start comes from its own settings.",
    ):
        instrument = resolve_ref(state, _string(item, "instrument", where=f"{where}.instrument"), "instrument", where=f"{where}.instrument")
        require(
            is_drums(state, instrument) == drums,
            "BAD_INSTRUMENT",
            "A drum track changes only to another drum kit, and a pitched track only to a pitched instrument",
            where=f"{where}.instrument",
        )
        out.append({**at, "instrument": instrument})
    return out


def _check_bends(track_name: str, curves_by_section: list[tuple[str, tuple[Curve, ...]]], bend_range: int | float, *, where: str) -> None:
    """Every bend in these clips of a track (their compiled curves, by section) must stay within the track's bend range."""
    for section, curves in curves_by_section:
        for curve in curves:
            widest = max(abs(value) for _, value in curve.points) if curve.kind == "bend" else 0
            require(
                widest <= bend_range,
                "BEND_TOO_WIDE",
                f"{track_name}@{section} bends by {widest} semitones, more than {track_name}'s bend range of {bend_range}",
                where=where,
                hint=f"Keep bends within ±{bend_range} semitones, or widen the track's range first: set_track(track, bend_range=N), up to {MAX_BEND_RANGE}.",
            )


# --- track_deleted --------------------------------------------------------


def _track_deleted(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Remove a track and its clips. The person may delete any track; an agent only its own tracks, and only as the main agent."""
    _require_role(state, author, ("human",), "delete tracks")
    track_name, track = track_of(state, _string(p, "track", where="track"))
    require_owner(author, track_name, track, person_may=True)
    return track_name, {"track": track_name}


# --- clips_written --------------------------------------------------------


def _clips_written(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    track_name, track = track_of(state, _string(p, "track", where="track"))
    require_owner(author, track_name, track, person_may=False)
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
        compiled = layout.compile_clip(clip, where=f"{track_name}@{section}")
        _check_bends(track_name, [(section, compiled.curves)], track.get("bend_range", DEFAULT_BEND_RANGE), where=f"{track_name}@{section}.bend")
        out.append({"clip": clip, "compiled_hash": compiled.hash, "compiler": compiled.compiler})
    target = f"{track_name}@{','.join(c['clip']['section'] for c in out)}"
    return target, {"track": track_name, "clips": out}


_PREPARERS = {
    "project_created": _project_created,
    "song_info_set": _song_info_set,
    "library_added": _library_added,
    "structure_set": _structure_set,
    "tempo_set": _tempo_set,
    "effects_set": _effects_set,
    "track_created": _track_created,
    "track_updated": _track_updated,
    "track_deleted": _track_deleted,
    "clips_written": _clips_written,
    "reverted": _reverted,
}
_PREPARERS.update(TAG_PREPARERS)
