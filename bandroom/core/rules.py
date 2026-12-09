"""Write rules: validate an event against the current state and normalize it.

This is the only place that decides who may write what. MCP tools and the web
API call into the store, which calls :func:`prepare` before recording anything.
A rejected event is never recorded.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from bandroom.core.layout import Layout, layout_of, song_layout
from bandroom.core.tags import PREPARERS as TAG_PREPARERS
from bandroom.core.placed import nested_overlap, placed_notes
from bandroom.core.state import (
    ANNOTATION_KEYS,
    EVENT_TYPES,
    REVERTED,
    apply_event,
    clone,
    SPECIAL_AUTHORS,
    clip_is_empty,
    latest_version,
    main_agent,
    library_body,
    agents,
    resolve_ref,
    role_of,
    created_at_revision,
)
from bandroom.dsl.compile import clip_curves, compile_clip, notes_hash
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, MAX_BEND_SEMITONES
from bandroom.dsl.parse import Grid, chord_beats, format_position, parse_pitch, parse_time_sig, pitch_name
from bandroom.errors import BandroomError
from bandroom.export.effects import EFFECTS, SETTINGS, types_of
from bandroom.export.smf import MODE_CONTROLLERS

LIBRARY_KINDS = ("instrument", "groove", "rhythm", "voicing", "bassline", "motif", "progression", "agent")
INVOKE_METHODS = ("direct", "computer_use", "manual")
AGENT_ROLES = ("main", "player")
# Key names a MIDI key-signature meta event can carry.
KEYS = (
    "C", "G", "D", "A", "E", "B", "F#", "C#", "F", "Bb", "Eb", "Ab", "Db", "Gb", "Cb",
    "Am", "Em", "Bm", "F#m", "C#m", "G#m", "D#m", "A#m", "Dm", "Gm", "Cm", "Fm", "Bbm", "Ebm", "Abm",
)  # fmt: skip

_ITEM_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)*$")
_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def prepare(
    state: dict[str, Any], author: str, type_: str, payload: dict[str, Any], *, state_at: Callable[[int], dict[str, Any]] | None = None
) -> tuple[str | None, dict[str, Any]]:
    """Return ``(target, normalized_payload)`` or raise BandroomError.

    ``state_at`` gives the state after an earlier event, which a revert needs to tell whether it changes anything.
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
    if type_ in _CHANGES_SONG:
        after = clone(state)
        apply_event(after, state["revision"] + 1, author, type_, normalized, state_at=state_at)
        _require(
            _song_content(after) != _song_content(state),
            "NO_CHANGE",
            "This would change nothing in the song",
            hint="The song already is this way; get_state shows it. Nothing was recorded.",
        )
        if type_ in _MOVES_NOTES:
            _check_no_nested_notes(after)
    return target, normalized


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
        found = nested_overlap(placed_notes(state, layout, track_name))
        if found is None:
            continue
        outer, inner = found
        name = pitch_name(inner.pitch)
        inside, around = inner.occurrence.name, outer.occurrence.name
        raise BandroomError(
            "NESTED_NOTES",
            f"On {track_name}, the {name} at {inside} {format_position(inner.position, layout.grids[inside])} "
            f"starts and ends inside a longer {name} from {around} {format_position(outer.position, layout.grids[around])}",
            where=f"{track_name}@{inside}",
            hint=(
                "In MIDI a note's end stops the earliest note of that pitch still sounding, so the shorter note would cut the longer one. "
                "End the longer note before the shorter one starts, or let the shorter one end at or after the longer one."
            ),
        )


def _require(cond: bool, code: str, message: str, *, where: str | None = None, hint: str | None = None) -> None:
    if not cond:
        raise BandroomError(code, message, where=where, hint=hint)


def _require_role(state: dict[str, Any], author: str, allowed: tuple[str, ...], action: str) -> None:
    role = role_of(state, author)
    if role not in allowed:
        raise BandroomError(
            "NOT_MAIN" if "main" in allowed else "FORBIDDEN",
            f"{author} ({role}) may not {action}",
            hint="Ask the main agent to do this." if "main" in allowed else None,
        )


def _string(payload: dict[str, Any], key: str, *, where: str, required: bool = True, default: str = "") -> str:
    value = payload.get(key, None)
    if value is None:
        _require(not required, "BAD_PAYLOAD", f"'{key}' is required", where=where)
        return default
    _require(isinstance(value, str), "BAD_PAYLOAD", f"'{key}' must be a string", where=where)
    return value


# --- project_created ------------------------------------------------------


def _project_created(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require(state["song"] is None, "PROJECT_EXISTS", "The project already exists")
    _require(author in SPECIAL_AUTHORS, "FORBIDDEN", "Only a person or the system creates a project")
    title = _string(p, "title", where="title").strip()
    _require(0 < len(title) <= 200, "BAD_PAYLOAD", "Title must be 1-200 characters", where="title")
    key = _string(p, "key", where="key")
    _require(key in KEYS, "BAD_KEY", f"Unknown key {key!r}", where="key", hint=f"Use one of: {' '.join(KEYS)}.")
    bpm = p.get("bpm")
    _require(
        isinstance(bpm, (int, float)) and not isinstance(bpm, bool) and 20 <= bpm <= 400,
        "BAD_TEMPO",
        f"bpm must be a number 20-400, got {bpm!r}",
        where="bpm",
    )
    ts = parse_time_sig(_string(p, "time_sig", where="time_sig"), where="time_sig")
    template = p.get("template")
    _require(template is None or isinstance(template, str), "BAD_PAYLOAD", "template must be a string or null", where="template")
    return None, {"title": title, "key": key, "bpm": bpm, "time_sig": str(ts), "template": template}


# --- song_info_set -------------------------------------------------------------

SONG_INFO_FIELDS = (
    "title", "key", "time_sig", "time_sig_changes", "key_changes",
    "copyright", "sequence_number", "smpte_offset", "markers", "cue_points", "texts", "reset",
)
# Song info and track fields with no default value: `reset` takes them away. Lists are emptied with [].
SONG_RESETTABLE = ("copyright", "sequence_number", "smpte_offset")
TRACK_RESETTABLE = ("program_name", "device_name", "fine_tuning", "coarse_tuning", "modulation_depth_range")
# A track's tuning and modulation depth range, sent as registered parameters (RPN 1, 2 and 5): (lowest, highest, whole numbers only).
TUNING_SETTINGS = {"fine_tuning": (-100, 100, False), "coarse_tuning": (-64, 63, True), "modulation_depth_range": (0, 127, False)}
# Channel mode messages a track may send (CC120-127 but local control, which sets up a device rather than playing music).
MODE_MESSAGES = tuple(MODE_CONTROLLERS)
_SONG_LISTS = ("time_sig_changes", "key_changes", "markers", "cue_points", "texts")
SMPTE_RATES = (24, 25, 29.97, 30)  # frames per second an SMPTE offset may count in
_META_TEXT_LIMIT = 1000


def _song_info_set(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change the song's title, key and time signature, and where in the song the time signature or key changes."""
    _require_role(state, author, ("main", "human"), "change the song's title, key or time signature")
    unknown = set(p) - set(SONG_INFO_FIELDS)
    _require(not unknown, "BAD_PAYLOAD", f"Unknown song info fields: {sorted(unknown)}", hint=f"Song info takes: {', '.join(SONG_INFO_FIELDS)}.")
    song = state["song"]
    structure = state.get("structure")
    total_bars = sum(section["bars"] for section in structure["sections"]) if structure else None
    out: dict[str, Any] = {}
    if p.get("title") is not None:
        title = _string(p, "title", where="title").strip()
        _require(0 < len(title) <= 200, "BAD_PAYLOAD", "Title must be 1-200 characters", where="title")
        out["title"] = title
    if p.get("key") is not None:
        key = _string(p, "key", where="key")
        _require(key in KEYS, "BAD_KEY", f"Unknown key {key!r}", where="key", hint=f"Use one of: {' '.join(KEYS)}.")
        out["key"] = key
    if p.get("time_sig") is not None:
        out["time_sig"] = str(parse_time_sig(_string(p, "time_sig", where="time_sig"), where="time_sig"))
    if p.get("time_sig_changes") is not None:
        out["time_sig_changes"] = _bar_changes(p["time_sig_changes"], "time_sig_changes", "time_sig", total_bars, lambda v, where: str(parse_time_sig(v, where=where)))
    if p.get("key_changes") is not None:
        out["key_changes"] = _bar_changes(p["key_changes"], "key_changes", "key", total_bars, _key_value)
    if p.get("copyright") is not None:
        out["copyright"] = _meta_text(p["copyright"], "copyright")
    if p.get("sequence_number") is not None:
        number = p["sequence_number"]
        _require(_whole(number) and 0 <= number <= 65535, "BAD_META", "'sequence_number' must be a whole number 0-65535", where="sequence_number")
        out["sequence_number"] = number
    if p.get("smpte_offset") is not None:
        out["smpte_offset"] = _smpte_offset(p["smpte_offset"])
    # Markers, cue points and texts sit on the bars of the song as it will be.
    layout = layout_of({**song, **out}, structure["sections"]) if structure else Layout()
    for field in ("markers", "cue_points", "texts"):
        if p.get(field) is not None:
            out[field] = _timed_texts(layout, p[field], field)
    out = {k: v for k, v in out.items() if song.get(k, [] if k in _SONG_LISTS else None) != v}
    reset = _reset(p.get("reset"), SONG_RESETTABLE, given=p)
    if [name for name in reset if name in song]:
        out["reset"] = [name for name in reset if name in song]
    if structure and {"time_sig", "time_sig_changes"} & set(out):
        compiled = _refit_time_sigs(state, layout_of({**song, **out}, structure["sections"]))
        if compiled:
            out["compiled"] = compiled
    return "song_info", out


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _meta_text(value: Any, where: str) -> str:
    """Text carried by a MIDI meta event: copyright, marker, cue point, text, program or device name."""
    _require(
        isinstance(value, str) and value.strip() != "" and len(value) <= _META_TEXT_LIMIT,
        "BAD_META",
        f"'{where}' must be text of 1-{_META_TEXT_LIMIT} characters",
        where=where,
        hint="Use reset to take a name or copyright away, or an empty list to remove markers, cue points or texts.",
    )
    return value


def _smpte_offset(value: Any) -> dict[str, Any]:
    """Where the song starts on an SMPTE clock: frame rate, then hours, minutes, seconds, frames and hundredths of a frame."""
    keys = ("frame_rate", "hours", "minutes", "seconds", "frames", "fractional_frames")
    _require(isinstance(value, dict) and not set(value) - set(keys), "BAD_META", f"'smpte_offset' takes {', '.join(keys)}", where="smpte_offset",
             hint='For example {"frame_rate": 30, "hours": 1}; the others default to 0.')
    rate = value.get("frame_rate")
    _require(rate in SMPTE_RATES and not isinstance(rate, bool), "BAD_META", f"'frame_rate' must be one of {', '.join(map(str, SMPTE_RATES))}", where="smpte_offset.frame_rate")
    out: dict[str, Any] = {"frame_rate": rate}
    for key, top in (("hours", 23), ("minutes", 59), ("seconds", 59), ("frames", -int(-rate // 1) - 1), ("fractional_frames", 99)):
        number = value.get(key, 0)
        _require(_whole(number) and 0 <= number <= top, "BAD_META", f"'{key}' must be a whole number 0-{top}", where=f"smpte_offset.{key}")
        out[key] = number
    return out


def _timed_texts(layout: Layout, value: Any, field: str) -> list[dict[str, Any]]:
    """Markers, cue points or texts at places on the song's bars, in time order: [{bar, beat?, tick?, text}]."""
    return [{**place, "text": _meta_text(item.get("text"), f"{where}.text")} for where, item, place in _positioned(layout, value, field, code="BAD_META", takes=("text",))]


def _positioned(layout: Layout, value: Any, field: str, *, code: str, takes: tuple[str, ...], strict: bool = False) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """A list of things placed on the song's bars, each {bar, beat?, tick?, ...}, in time order.

    Returns, for each, where it is in the call, the item as given and its place as recorded (beat and tick only
    where they are not the first). ``strict``: no two share a place, and none sits at the very start.
    """
    example = f'{{"bar": 9, "{takes[0]}": ...}}'
    _require(isinstance(value, list), code, f"'{field}' must be a list", where=field, hint=f"For example [{example}]; an empty list removes them.")
    _require(layout.total_bars > 0 or not value, "NO_STRUCTURE", f"'{field}' needs the song's structure", where=field, hint="Call set_structure first.")
    out = []
    last = (1, 1, 0)
    for i, item in enumerate(value):
        where = f"{field}[{i}]"
        _require(isinstance(item, dict) and not set(item) - {"bar", "beat", "tick", *takes}, code, f"Each entry of '{field}' takes bar, beat, tick and {', '.join(takes)}", where=where)
        position = _song_position(layout, item, where=where, code=code)
        _require(
            position > last if strict else position >= last,
            code,
            f"'{field}' must be in time order" + (", one per place and after the start of the song" if strict else ""),
            where=where,
            hint="List them from first to last." + (" What the track has at the start comes from its own settings." if strict else ""),
        )
        last = position
        bar, beat, tick = position
        out.append((where, item, {"bar": bar, **({"beat": beat} if beat != 1 else {}), **({"tick": tick} if tick else {})}))
    return out


def _song_position(layout: Layout, item: dict[str, Any], *, where: str, code: str, end: str | None = None) -> tuple[int, int, int]:
    """A bar, beat and tick inside the song. ``end``: what may sit at bar total+1, beat 1, the end of the song (None: nothing may)."""
    total = layout.total_bars
    bar, beat, tick = item.get("bar"), item.get("beat", 1), item.get("tick", 0)
    at_end = end is not None and bar == total + 1
    _require(
        _whole(bar) and (1 <= bar <= total or at_end),
        code,
        f"The bar must be within 1-{total}",
        where=f"{where}.bar",
        hint=f"Bars are counted over the whole song, which has {total}." + (f" {end} may sit on bar {total + 1}, beat 1: the end of the song." if end else ""),
    )
    if at_end:
        _require(beat == 1 and tick == 0, code, f"Bar {total + 1} is the end of the song: only its beat 1, tick 0 is a place", where=f"{where}.bar", hint=f"{end} may sit on bar {total + 1}, beat 1.")
        return bar, beat, tick
    row = layout.bars[bar - 1]
    _require(_whole(beat) and 1 <= beat <= row.numerator, code, f"The beat must be within 1-{row.numerator}", where=f"{where}.beat", hint="Leave beat out for the first beat.")
    _require(
        _whole(tick) and 0 <= tick < row.beat_ticks,
        code,
        f"The tick must be within 0-{row.beat_ticks - 1}",
        where=f"{where}.tick",
        hint=f"tick places it between beats: 0-{row.beat_ticks - 1} ticks after the beat ({row.beat_ticks} to a beat here). Leave it out to be on the beat.",
    )
    return bar, beat, tick


def _reset(value: Any, allowed: tuple[str, ...], *, given: dict[str, Any]) -> list[str]:
    """The fields to take away: names from ``allowed``, not also given a new value in the same call."""
    if value is None:
        return []
    _require(isinstance(value, list) and all(name in allowed for name in value), "BAD_PAYLOAD", f"'reset' takes a list of: {', '.join(allowed)}", where="reset")
    both = [name for name in value if given.get(name) is not None]
    _require(not both, "BAD_PAYLOAD", f"{', '.join(both)} cannot be set and reset at once", where="reset")
    return sorted(set(value))


def _key_value(value: Any, where: str) -> str:
    _require(value in KEYS, "BAD_KEY", f"Unknown key {value!r}", where=where, hint=f"Use one of: {' '.join(KEYS)}.")
    return value


def _bar_changes(value: Any, field: str, what: str, total_bars: int | None, check: Any) -> list[dict[str, Any]]:
    """Changes that take effect at a bar of the song: [{"bar": n, what: value}], in order, from bar 2."""
    _require(isinstance(value, list), "BAD_PAYLOAD", f"'{field}' must be a list", where=field, hint=f'For example [{{"bar": 9, "{what}": ...}}]; an empty list removes them.')
    out, last = [], 1
    for i, change in enumerate(value):
        where = f"{field}[{i}]"
        _require(isinstance(change, dict) and set(change) == {"bar", what}, "BAD_PAYLOAD", f"Each change takes exactly bar and {what}", where=where)
        bar = change["bar"]
        code = "BAD_TIME_SIG" if what == "time_sig" else "BAD_KEY"
        _require(
            isinstance(bar, int) and not isinstance(bar, bool) and bar > last and (total_bars is None or bar <= total_bars),
            code,
            f"{where}.bar must be a bar of the song after the one before it, from 2" + (f" to {total_bars}" if total_bars else ""),
            where=f"{where}.bar",
            hint=f"Bars count over the whole song. Bar 1 is the song's own {'time signature' if what == 'time_sig' else 'key'}: set it with {what}.",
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
                notes, compiler = compile_clip(entry["clip"], layout.grids[section], layout.section_ticks(section), room=layout.rooms[section], where=f"{track_name}@{section}")
            except BandroomError as exc:
                raise conflict(track_name, section, exc) from exc
            compiled_hash = notes_hash(notes, compiler)
            if (compiled_hash, compiler) != (entry["compiled_hash"], entry["compiler"]):
                out.setdefault(track_name, {})[section] = {"compiled_hash": compiled_hash, "compiler": compiler}
    return out


# --- library_added --------------------------------------------------------


def _library_added(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require_role(state, author, ("main", "human", "system"), "add library items")
    item_id = _string(p, "item_id", where="item_id")
    _require(
        bool(_ITEM_ID_RE.match(item_id)),
        "BAD_ITEM_ID",
        f"Invalid item id {item_id!r}",
        where="item_id",
        hint="Use dotted names such as gm.cello or ai.main.",
    )
    kind = _string(p, "kind", where="kind")
    _require(kind in LIBRARY_KINDS, "BAD_KIND", f"Unknown library kind {kind!r}", where="kind", hint=f"Use one of: {', '.join(LIBRARY_KINDS)}.")
    existing = state["library"].get(item_id)
    if existing is not None:
        _require(
            existing["kind"] == kind,
            "LIBRARY_KIND",
            f"{item_id!r} is already a {existing['kind']}",
            where="kind",
            hint="New versions must keep the item's kind; pick another id for a different kind.",
        )
    body = p.get("body")
    _require(isinstance(body, dict), "BAD_PAYLOAD", "'body' must be an object", where="body")
    description = _string(p, "description", where="description", required=False)
    _BODY_CHECKS.get(kind, lambda s, i, b: None)(state, item_id, body)
    version = (latest_version(state, item_id) or 0) + 1
    payload = {"item_id": item_id, "kind": kind, "version": version, "body": body, "description": description}
    return f"{item_id}@{version}", payload


def _check_instrument(state: dict[str, Any], item_id: str, body: dict[str, Any]) -> None:
    unknown = set(body) - {"program", "bank", "bank_lsb", "name", "drums", "range", "soundfont"}
    _require(not unknown, "BAD_PAYLOAD", f"Unknown instrument fields: {sorted(unknown)}", where="body")
    program = body.get("program")
    _require(
        isinstance(program, int) and not isinstance(program, bool) and 0 <= program <= 127,
        "BAD_PAYLOAD",
        "Instrument 'program' must be a General MIDI program number 0-127",
        where="body.program",
    )
    _require(isinstance(body.get("drums", False), bool), "BAD_PAYLOAD", "'drums' must be true or false", where="body.drums")
    _require(isinstance(body.get("name", ""), str), "BAD_PAYLOAD", "Instrument 'name' must be text", where="body.name")
    if "bank" in body:
        bank = body["bank"]
        _require(
            isinstance(bank, int) and not isinstance(bank, bool) and 0 <= bank <= 127 and not body.get("drums", False),
            "BAD_PAYLOAD",
            "Instrument 'bank' must be 0-127, and a drum kit is chosen by its program, not a bank",
            where="body.bank",
        )
    if "bank_lsb" in body:
        lsb = body["bank_lsb"]
        _require(_whole(lsb) and 0 <= lsb <= 127, "BAD_PAYLOAD", "Instrument 'bank_lsb' must be 0-127", where="body.bank_lsb")
    if "soundfont" in body:
        font = body["soundfont"]
        parts = font.split("/") if isinstance(font, str) else []
        _require(
            bool(parts) and all(part and part not in (".", "..") for part in parts) and "\\" not in font
            and font.lower().endswith((".sf2", ".sf3")),
            "BAD_PAYLOAD",
            "Instrument 'soundfont' must be a soundfont's path inside soundfonts/, such as 'piano/Grand.sf2'",
            where="body.soundfont",
        )
    if "range" in body:
        rng = body["range"]
        _require(isinstance(rng, list) and len(rng) == 2, "BAD_PAYLOAD", "'range' must be [low, high]", where="body.range")
        low, high = (parse_pitch(v, where="body.range") for v in rng)
        _require(low <= high, "BAD_PAYLOAD", "'range' low must not be above high", where="body.range")


def _check_agent(state: dict[str, Any], item_id: str, body: dict[str, Any]) -> None:
    role = body.get("role")
    _require(role in AGENT_ROLES, "BAD_PAYLOAD", f"Agent 'role' must be one of {AGENT_ROLES}", where="body.role")
    _require(isinstance(body.get("app"), str) and body["app"], "BAD_PAYLOAD", "Agent 'app' is required", where="body.app")
    _require(body.get("invoke") in INVOKE_METHODS, "BAD_PAYLOAD", f"Agent 'invoke' must be one of {INVOKE_METHODS}", where="body.invoke")
    aliases = body.get("aliases", [])
    _require(
        isinstance(aliases, list) and all(isinstance(a, str) for a in aliases),
        "BAD_PAYLOAD",
        "'aliases' must be a list of strings",
        where="body.aliases",
    )
    current_main = main_agent(state)
    if role == "main":
        _require(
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
    _require_role(state, author, ("main", "human"), "change the song structure")
    unknown = set(p) - {"sections", "chords", "tempo_map"}
    _require(not unknown, "BAD_PAYLOAD", f"Unknown structure fields: {sorted(unknown)}", hint="A structure takes sections, chords and tempo_map; copy_of goes on a section.")
    sections = p.get("sections")
    _require(isinstance(sections, list) and sections, "BAD_PAYLOAD", "'sections' must be a non-empty list", where="sections")
    normalized: list[dict[str, Any]] = []
    lengths: dict[str, int] = {}
    copies: dict[str, Any] = {}  # new section name -> the existing section whose clips and chords it starts with
    for i, section in enumerate(sections):
        where = f"sections[{i}]"
        _require(isinstance(section, dict), "BAD_PAYLOAD", "Each section must be an object", where=where)
        name, bars = section.get("name"), section.get("bars")
        _require(
            isinstance(name, str) and bool(_NAME_RE.match(name)),
            "BAD_SECTION",
            f"Invalid section name {name!r}",
            where=f"{where}.name",
            hint="Use letters, digits and underscores, starting with a letter (A, B, Intro).",
        )
        _require(
            isinstance(bars, int) and not isinstance(bars, bool) and 1 <= bars <= 256,
            "BAD_SECTION",
            f"Section {name} needs 'bars' between 1 and 256",
            where=f"{where}.bars",
        )
        _require(
            lengths.setdefault(name, bars) == bars,
            "BAD_SECTION",
            f"Section {name} occurs with different lengths ({lengths[name]} and {bars} bars)",
            where=where,
            hint="Repeated sections share their clips, so they must have the same length. Use another name for a variation.",
        )
        normalized.append({"name": name, "bars": bars})
        unknown = set(section) - {"name", "bars", "copy_of", "start_bar"}  # start_bar: as the summary lists sections; worked out again here
        _require(not unknown, "BAD_SECTION", f"Unknown section fields: {sorted(unknown)}", where=where, hint="A section takes name, bars and copy_of.")
        if section.get("copy_of") is not None:
            source = section["copy_of"]
            _require(
                copies.setdefault(name, source) == source,
                "BAD_SECTION",
                f"Section {name} is said to copy both {copies[name]} and {source}",
                where=f"{where}.copy_of",
            )
    current = state.get("structure") or {"sections": [], "chords": {}, "tempo_map": []}
    current_names = {s["name"] for s in current["sections"]}
    for name, source in sorted(copies.items()):
        where = f"sections.{name}.copy_of"
        _require(
            isinstance(source, str) and source in current_names,
            "BAD_SECTION",
            f"Section {name} cannot copy {source!r}: there is no such section in the song now",
            where=where,
            hint=f"Sections now: {', '.join(sorted(current_names)) or 'none'}.",
        )
        _require(
            name not in current_names,
            "BAD_SECTION",
            f"Section {name} already exists; only a new section can start as a copy",
            where=where,
            hint=f"To keep {name} as it is, leave copy_of out. For a new copy, pick a name the song does not use yet.",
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
        chords = _kept(lambda: _chords(None, current["chords"], layout, copies), "chords", "A section's chords were kept and no longer fit", "Pass chords in this call; get_state shows the current ones.")
    else:
        chords = _chords(p["chords"], current["chords"], layout, copies)
    if p.get("tempo_map") is None:
        tempos = _kept(
            lambda: _tempo_changes(layout, current["tempo_map"]),
            "tempo_map",
            "The song's tempo changes were kept, and one of them no longer fits the new length",
            "Tempo changes stay on their bars. Pass tempo_map in this call with bars that fit the new structure (an empty list removes them); get_state shows the current ones.",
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
        chords = {name: _chord_bars(text)[: lengths[name]] for name, text in current.items() if name in lengths}
    else:
        _require(isinstance(given, dict), "BAD_PAYLOAD", "'chords' must map section names to chord strings", where="chords")
        for name, text in given.items():
            _require(name in lengths, "BAD_SECTION", f"Chords given for unknown section {name!r}", where=f"chords.{name}")
            _require(isinstance(text, str), "BAD_PAYLOAD", "Chords must be a string", where=f"chords.{name}")
        chords = {name: _chord_bars(text) for name, text in given.items()}
    for name, source in copies.items():
        if name not in chords and source in current:
            chords[name] = _chord_bars(current[source])[: lengths[name]]
    return {name: _chords_text(name, chords[name], layout.grids[name], lengths[name]) for name in sorted(chords)}


def _chord_bars(text: str) -> list[list[str]]:
    """Chords as written, bar by bar: '|' separates bars, and a bar line before the first bar or after the last is allowed, as on a chord chart."""
    text = text.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [bar.split() for bar in text.split("|")] if text.strip() else []


def _chords_text(section: str, written: list[list[str]], grid: Grid, bars: int) -> str:
    """Check one section's chords, bar by bar, and give them in their recorded form: bars separated by ' | '.

    The chord names themselves are free text. What is checked is what the bars
    and beats mean, because the automatic pedal follows them.
    """
    where = f"chords.{section}"
    _require(
        len(written) <= bars,
        "BAD_CHORDS",
        f"Section {section} has {bars} bars, but its chords cover {len(written)}",
        where=where,
        hint="'|' separates bars. Give at most one group of chords per bar; several chords in one bar go between the same two bar lines.",
    )
    for i, bar in enumerate(written, start=1):
        if len(bar) < 2:
            continue  # one chord fills its bar whatever follows a colon
        beats = [chord_beats(chord) for chord in bar]
        if all(b is None for b in beats):
            continue  # no beats given: the chords share the bar evenly
        _require(
            all(b is not None and b > 0 for b in beats) and abs(sum(b or 0.0 for b in beats) - grid.time_sig(i).numerator) < 1e-9,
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
    _require(isinstance(tempo_map, list), "BAD_TEMPO", "'tempo_map' must be a list", where="tempo_map", hint='For example [{"bar": 9, "bpm": 90}]; an empty list removes them.')
    last, last_ramp = (0, 0, 0), False
    tempos = []
    for i, change in enumerate(tempo_map):
        where = f"tempo_map[{i}]"
        _require(isinstance(change, dict), "BAD_TEMPO", "Each tempo change must be an object", where=where)
        unknown = set(change) - {"bar", "beat", "tick", "bpm", "ramp"}
        _require(not unknown, "BAD_TEMPO", f"Unknown tempo fields: {sorted(unknown)}", where=where, hint="A tempo change takes bar, beat, tick, bpm and ramp.")
        bpm, ramp = change.get("bpm"), change.get("ramp", False)
        _require(isinstance(ramp, bool), "BAD_TEMPO", "ramp must be true or false", where=f"{where}.ramp", hint="Use ramp: true for a gradual change; leave it out for a sudden one.")
        # A gradual change may arrive exactly at the end of the song.
        bar, beat, tick = _song_position(layout, change, where=where, code="BAD_TEMPO", end="Only a gradual change (ramp: true)")
        _require(
            ramp or bar <= layout.total_bars,
            "BAD_TEMPO",
            f"Only a gradual change may sit at the end of the song, bar {bar}",
            where=f"{where}.bar",
            hint=f"Bars are counted over the whole song, which has {layout.total_bars}. Only a gradual change (ramp: true) may sit on bar {bar}, beat 1: it arrives as the song ends.",
        )
        # A sudden change may share its position with the gradual one before it: arrive, then jump (ritardando, then a tempo).
        after_ramp = (bar, beat, tick) == last and last_ramp and not ramp
        _require(
            (bar, beat, tick) > last or after_ramp,
            "BAD_TEMPO",
            "Tempo changes must be in time order, one per position",
            where=where,
            hint="List them from first to last. Two changes share a position only as a gradual one followed by a sudden one.",
        )
        _require(
            isinstance(bpm, (int, float)) and not isinstance(bpm, bool) and 20 <= bpm <= 400,
            "BAD_TEMPO",
            "bpm must be 20-400",
            where=f"{where}.bpm",
            hint="bpm is quarter notes per minute, a number from 20 to 400.",
        )
        last, last_ramp = (bar, beat, tick), ramp
        entry: dict[str, Any] = {"bar": bar, "bpm": bpm}
        if beat != 1:  # recorded only where it differs from a plain change at a bar line
            entry["beat"] = beat
        if tick:
            entry["tick"] = tick
        if ramp:
            entry["ramp"] = True
        tempos.append(entry)
    return tempos


def _tempo_set(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change the tempo changes only; the sections and chords stay."""
    _require_role(state, author, ("main", "human"), "change the song's tempo")
    structure = state.get("structure")
    _require(structure is not None, "NO_STRUCTURE", "Set the song structure before its tempo changes", hint="Call set_structure first.")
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
    _require_role(state, author, ("main", "human"), "revert the song")
    to_revision = p.get("to_revision")
    floor = created_at_revision(state)
    _require(state["revision"] > floor, "NOTHING_TO_UNDO", "There is no earlier change to revert to", hint="The song is as it was created.")
    _require(
        isinstance(to_revision, int) and not isinstance(to_revision, bool) and floor <= to_revision <= state["revision"],
        "BAD_REVISION",
        f"to_revision must be an earlier change, {floor}-{state['revision'] - 1}, got {to_revision!r}",
        where="to_revision",
        hint=f"get_history lists the changes with their revision; any of them may be named, undone ones too. {floor} is the song as it was created; the song cannot be reverted further.",
    )
    step = p.get("step")
    _require(step in (None, "undo", "redo"), "BAD_PAYLOAD", f"Unknown revert step {step!r}", where="step")
    out: dict[str, Any] = {"to_revision": to_revision}
    if step:
        out["step"] = step
    return f"revision {to_revision}", out


# --- effects_set ----------------------------------------------------------


def _effects_set(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Choose the song's reverb and chorus. ``reset`` takes an effect back to its default as a whole, before the settings
    given in the same call; null takes one setting back to its default. Only what changes is recorded."""
    _require_role(state, author, ("main", "human"), "change the song's effects")
    unknown_effects = set(p) - {*EFFECTS, "reset"}
    _require(not unknown_effects, "BAD_EFFECT", f"Unknown effects: {sorted(unknown_effects)}", hint=f"The song has: {', '.join(EFFECTS)}.")
    reset = p.get("reset") or []
    _require(isinstance(reset, list) and all(effect in EFFECTS for effect in reset), "BAD_EFFECT", f"'reset' takes a list of: {', '.join(EFFECTS)}", where="reset")
    current = {effect: settings for effect, settings in (state.get("effects") or {}).items() if effect not in reset}
    out: dict[str, Any] = {}
    taken = sorted(effect for effect in set(reset) if (state.get("effects") or {}).get(effect))
    if taken:
        out["reset"] = taken
    for effect in EFFECTS:
        if p.get(effect) is None:
            continue
        given = p[effect]
        allowed = ("type", *SETTINGS[effect])
        _require(isinstance(given, dict), "BAD_EFFECT", f"'{effect}' must be an object", where=effect, hint=f"Give any of: {', '.join(allowed)}. reset: ['{effect}'] takes it back to its default.")
        unknown = set(given) - set(allowed)
        _require(not unknown, "BAD_EFFECT", f"Unknown {effect} settings: {sorted(unknown)}", where=effect, hint=f"A {effect} takes: {', '.join(allowed)}.")
        changed: dict[str, Any] = {}
        for name, value in given.items():
            where = f"{effect}.{name}"
            if value is not None and name == "type":
                _require(value in types_of(effect), "BAD_EFFECT", f"Unknown {effect} type {value!r}", where=where, hint=f"Use one of: {', '.join(types_of(effect))}.")
            elif value is not None:
                top = SETTINGS[effect][name][1]
                _require(
                    _whole(value) and 0 <= value <= top,
                    "BAD_EFFECT",
                    f"{where} must be a whole number 0-{top} (or null for the default), got {value!r}",
                    where=where,
                    hint=f"Round to a whole number from 0 to {top}.",
                )
            if current.get(effect, {}).get(name) != value:
                changed[name] = value
        if changed:
            out[effect] = changed
    return "effects", out


# --- track_created --------------------------------------------------------


def _track_created(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require_role(state, author, ("main", "human"), "create tracks")
    track_name = _string(p, "track", where="track")
    _require(
        bool(_NAME_RE.match(track_name)),
        "BAD_TRACK",
        f"Invalid track name {track_name!r}",
        where="track",
        hint="Use letters, digits and underscores, starting with a letter (Piano, Drums).",
    )
    _require(
        track_name not in state["tracks"],
        "TRACK_EXISTS",
        f"Track {track_name} already exists",
        where="track",
        hint="Use set_track to change it, or pick another id for a second track of the same instrument (for example Piano2).",
    )
    instrument = resolve_ref(state, _string(p, "instrument", where="instrument"), "instrument", where="instrument")
    style = _string(p, "style", where="style", required=False)
    owner = main_agent(state)
    _require(owner is not None, "NO_MAIN", "There is no main agent to own the track")
    out = {"track": track_name, "instrument": instrument, "style": style, "owner": owner}
    if p.get("mix") is not None:
        mix = {k: v for k, v in _mix(p["mix"]).items() if v is not None}
        if mix:
            out["mix"] = mix
    if p.get("bend_range") is not None:
        out["bend_range"] = _bend_range(p["bend_range"])
    for setting in TUNING_SETTINGS:
        if p.get(setting) is not None:
            out[setting] = _tuning(setting, p[setting])
    return track_name, out


MIX_KEYS = ("volume", "pan", "reverb", "chorus")


def _mix(value: Any) -> dict[str, int | None]:
    """A track's own mix settings, 0-127 each. None for a level means: back to the instrument's default."""
    _require(isinstance(value, dict), "BAD_MIX", "'mix' must be an object", where="mix", hint=f"Give any of: {', '.join(MIX_KEYS)}, each 0-127.")
    unknown = set(value) - set(MIX_KEYS)
    _require(not unknown, "BAD_MIX", f"Unknown mix settings: {sorted(unknown)}", where="mix", hint=f"A track's mix takes: {', '.join(MIX_KEYS)}.")
    for key, level in value.items():
        ok = level is None or (isinstance(level, int) and not isinstance(level, bool) and 0 <= level <= 127)
        _require(
            ok,
            "BAD_MIX",
            f"mix.{key} must be a whole number 0-127 (or null for the default), got {level!r}",
            where=f"mix.{key}",
            hint="Round to a whole number from 0 to 127. For pan, 0 is left, 64 center, 127 right.",
        )
    return dict(value)


def _bend_range(value: Any) -> int:
    ok = isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_BEND_SEMITONES
    _require(
        ok,
        "BAD_BEND_RANGE",
        f"bend_range must be a whole number of semitones 1-{MAX_BEND_SEMITONES}, got {value!r}",
        where="bend_range",
        hint="2 is the usual range; 12 allows an octave.",
    )
    return value


def _tuning(setting: str, value: Any) -> int | float:
    """A track's fine tuning (cents), coarse tuning (semitones) or modulation depth range (semitones)."""
    low, high, whole = TUNING_SETTINGS[setting]
    number = isinstance(value, (int, float)) and not isinstance(value, bool) and (not whole or float(value).is_integer())
    unit = "cents" if setting == "fine_tuning" else "semitones"
    _require(
        number and low <= value <= high,
        "BAD_TUNING",
        f"{setting} must be {'a whole number' if whole else 'a number'} of {unit} from {low} to {high}, got {value!r}",
        where=setting,
        hint={
            "fine_tuning": "For example 7 for a little sharp, -12.5 for a little flat. reset: ['fine_tuning'] takes it away.",
            "coarse_tuning": "For example -12 to play an octave lower. reset: ['coarse_tuning'] takes it away.",
            "modulation_depth_range": "How far full modulation moves the pitch, for example 0.5 (a quarter tone) or 1. reset: ['modulation_depth_range'] takes it away.",
        }[setting],
    )
    return int(value) if whole else value


def _mode_messages(layout: Layout, value: Any) -> list[dict[str, Any]]:
    """Channel mode messages at places on the song's bars, in time order: [{bar, beat?, tick?, message, channels?}]."""
    out = []
    for where, item, place in _positioned(layout, value, "mode_messages", code="BAD_MODE_MESSAGE", takes=("message", "channels")):
        message = item.get("message")
        _require(message in MODE_MESSAGES, "BAD_MODE_MESSAGE", f"Unknown mode message {message!r}", where=f"{where}.message", hint=f"Use one of: {', '.join(MODE_MESSAGES)}.")
        entry: dict[str, Any] = {**place, "message": message}
        if message == "mono_on":
            channels = item.get("channels", 1)
            _require(_whole(channels) and 0 <= channels <= 16, "BAD_MODE_MESSAGE", "'channels' must be 0-16 (0: as many as the synthesizer has voices)", where=f"{where}.channels")
            entry["channels"] = channels
        else:
            _require("channels" not in item, "BAD_MODE_MESSAGE", "Only mono_on takes 'channels'", where=f"{where}.channels")
        out.append(entry)
    return out


# --- track_updated --------------------------------------------------------


def _track_updated(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change a track's instrument, style, mix, bend range or name, or (the person only) its owner.

    The person may change any track; an agent only its own tracks, and only as the main agent.
    """
    _require_role(state, author, ("main", "human"), "change tracks")
    track_name = _string(p, "track", where="track")
    track = state["tracks"].get(track_name)
    _require(
        track is not None,
        "TRACK_MISSING",
        f"Track {track_name!r} does not exist",
        where="track",
        hint=f"Existing tracks: {', '.join(sorted(state['tracks'])) or 'none'}.",
    )
    if author != "human" and track["owner"] != author:
        raise BandroomError(
            "NOT_OWNER",
            f"{track_name} belongs to {track['owner']}",
            where="track",
            hint=_owner_hint(track_name, track["owner"]),
        )
    out: dict[str, Any] = {"track": track_name}
    if p.get("instrument") is not None:
        instrument = resolve_ref(state, _string(p, "instrument", where="instrument"), "instrument", where="instrument")
        was_drums = bool(library_body(state, track["instrument"]).get("drums", False))
        _require(
            bool(library_body(state, instrument).get("drums", False)) == was_drums,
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
        _check_bends(track_name, [entry["clip"] for _, entry in sorted(state["clips"].get(track_name, {}).items())], layout, bend_range, where="bend_range")
        if bend_range != track.get("bend_range", DEFAULT_BEND_RANGE):
            out["bend_range"] = bend_range
    if p.get("instrument_changes") is not None:
        changes = _instrument_changes(state, layout, track, p["instrument_changes"])
        if changes != track.get("instrument_changes", []):
            out["instrument_changes"] = changes
    if p.get("new_name") is not None:
        new_name = _string(p, "new_name", where="new_name")
        _require(
            bool(_NAME_RE.match(new_name)),
            "BAD_TRACK",
            f"Invalid track name {new_name!r}",
            where="new_name",
            hint="Use letters, digits and underscore, starting with a letter: Piano, Lead_2.",
        )
        if new_name != track_name:
            _require(new_name not in state["tracks"], "TRACK_EXISTS", f"Track {new_name!r} already exists", where="new_name", hint="Choose another name.")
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
        messages = _mode_messages(layout, p["mode_messages"])
        if messages != track.get("mode_messages", []):
            out["mode_messages"] = messages
    if p.get("texts") is not None:
        texts = _timed_texts(layout, p["texts"], "texts")
        if texts != track.get("texts", []):
            out["texts"] = texts
    reset = [name for name in _reset(p.get("reset"), TRACK_RESETTABLE, given=p) if name in track]
    if reset:
        out["reset"] = reset
    if p.get("owner") is not None:
        _require(author == "human", "FORBIDDEN", "Only the person locks or unlocks a track", where="owner", hint="Ask the person to do it in the studio.")
        owner = _string(p, "owner", where="owner")
        _require(
            owner == "human" or role_of(state, owner) is not None,
            "UNKNOWN_AGENT",
            f"Unknown owner {owner!r}",
            where="owner",
            hint=f"The owner is 'human' (locked) or an agent: {', '.join(agents(state)) or 'none'}.",
        )
        if owner != track["owner"]:
            out["owner"] = owner
    return track_name, out


def _owner_hint(track_name: str, owner: str) -> str:
    if owner == "human":
        return f"The person locked {track_name}. Tell them what you would change, or ask them to unlock it in the studio."
    return f"{track_name} belongs to {owner}. Tell the person what you would change."


def _instrument_changes(state: dict[str, Any], layout: Layout, track: dict[str, Any], changes: Any) -> list[dict[str, Any]]:
    """Where a track changes instrument during the song, in time order; its own instrument plays from the start."""
    drums = bool(library_body(state, track["instrument"]).get("drums", False))
    out = []
    for where, item, place in _positioned(layout, changes, "instrument_changes", code="BAD_INSTRUMENT_CHANGE", takes=("instrument",), strict=True):
        instrument = resolve_ref(state, _string(item, "instrument", where=f"{where}.instrument"), "instrument", where=f"{where}.instrument")
        _require(
            bool(library_body(state, instrument).get("drums", False)) == drums,
            "BAD_INSTRUMENT",
            "A drum track changes only to another drum kit, and a pitched track only to a pitched instrument",
            where=f"{where}.instrument",
        )
        out.append({**place, "instrument": instrument})
    return out


def _check_bends(track_name: str, clips: list[dict[str, Any]], layout: Layout, bend_range: int, *, where: str) -> None:
    """Every bend written in these clips of a track must stay within the track's bend range."""
    for clip in clips:
        section = clip["section"]
        for curve in clip_curves(clip, layout.grids[section], layout.section_ticks(section), where=f"{track_name}@{section}"):
            widest = max(abs(value) for _, value in curve.points) if curve.kind == "bend" else 0
            _require(
                widest <= bend_range,
                "BEND_TOO_WIDE",
                f"{track_name}@{section} bends by {widest} semitones, more than {track_name}'s bend range of {bend_range}",
                where=where,
                hint=f"Keep bends within ±{bend_range} semitones, or widen the track's range first: set_track(track, bend_range=N), up to {MAX_BEND_SEMITONES}.",
            )


# --- track_deleted --------------------------------------------------------


def _track_deleted(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Remove a track and its clips. The person may delete any track; an agent only its own tracks, and only as the main agent."""
    _require_role(state, author, ("main", "human"), "delete tracks")
    track_name = _string(p, "track", where="track")
    track = state["tracks"].get(track_name)
    _require(
        track is not None,
        "TRACK_MISSING",
        f"Track {track_name!r} does not exist",
        where="track",
        hint=f"Existing tracks: {', '.join(sorted(state['tracks'])) or 'none'}.",
    )
    if author != "human" and track["owner"] != author:
        raise BandroomError(
            "NOT_OWNER",
            f"{track_name} belongs to {track['owner']}",
            where="track",
            hint=_owner_hint(track_name, track["owner"]),
        )
    return track_name, {"track": track_name}


# --- clips_written --------------------------------------------------------


def _clips_written(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    track_name = _string(p, "track", where="track")
    track = state["tracks"].get(track_name)
    _require(
        track is not None,
        "TRACK_MISSING",
        f"Track {track_name!r} does not exist",
        where="track",
        hint=f"Existing tracks: {', '.join(sorted(state['tracks'])) or 'none'}.",
    )
    if track["owner"] != author:
        raise BandroomError(
            "NOT_OWNER",
            f"{track_name} belongs to {track['owner']}",
            where="track",
            hint=_owner_hint(track_name, track["owner"]),
        )
    _require(state["structure"] is not None, "NO_STRUCTURE", "Set the song structure before writing clips", hint="Call set_structure first.")
    clips = p.get("clips")
    _require(isinstance(clips, list) and clips, "BAD_PAYLOAD", "'clips' must be a non-empty list", where="clips")
    layout = song_layout(state)
    seen: set[str] = set()
    out = []
    for i, clip in enumerate(clips):
        where = f"clips[{i}]"
        _require(isinstance(clip, dict), "BAD_PAYLOAD", "Each clip must be an object", where=where)
        section = layout.section(clip.get("section"), where=f"{where}.section")
        _require(section not in seen, "BAD_PAYLOAD", f"Section {section} is given twice in one call", where=f"{where}.section")
        seen.add(section)
        notes, compiler = compile_clip(clip, layout.grids[section], layout.section_ticks(section), room=layout.rooms[section], where=f"{track_name}@{section}")
        _check_bends(track_name, [clip], layout, track.get("bend_range", DEFAULT_BEND_RANGE), where=f"{track_name}@{section}.bend")
        out.append({"clip": clip, "compiled_hash": notes_hash(notes, compiler), "compiler": compiler})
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
