"""Write rules: validate an event against the current state and normalize it.

This is the only place that decides who may write what. MCP tools and the web
API call into the store, which calls :func:`prepare` before recording anything.
A rejected event is never recorded.
"""

from __future__ import annotations

import re
from typing import Any

from bandroom.core.placed import nested_overlap, placed_notes
from bandroom.core.state import (
    EVENT_TYPES,
    apply_event,
    clone,
    SPECIAL_ACTORS,
    clip_is_empty,
    latest_version,
    main_resource,
    palette_body,
    performers,
    resolve_ref,
    role_of,
    section_ticks,
    bar_meters,
    repeat_meter_conflicts,
    section_grid,
    section_grids,
    section_room,
    section_rooms,
    setup_seq,
    time_sig,
)
from bandroom.dsl.compile import clip_curves, compile_clip, notes_hash
from bandroom.dsl.curves import DEFAULT_BEND_RANGE, MAX_BEND_SEMITONES
from bandroom.dsl.parse import Grid, TimeSig, format_position, parse_pitch, parse_time_sig
from bandroom.errors import BandroomError
from bandroom.export.effects import SETTINGS, types_of

PALETTE_KINDS = ("instrument", "groove", "rhythm", "voicing", "bassline", "motif", "progression", "performer")
INVOKE_METHODS = ("direct", "screen", "manual")
PERFORMER_ROLES = ("main", "player")
# Key names a MIDI key-signature meta event can carry.
KEYS = (
    "C", "G", "D", "A", "E", "B", "F#", "C#", "F", "Bb", "Eb", "Ab", "Db", "Gb", "Cb",
    "Am", "Em", "Bm", "F#m", "C#m", "G#m", "D#m", "A#m", "Dm", "Gm", "Cm", "Fm", "Bbm", "Ebm", "Abm",
)  # fmt: skip

_ITEM_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)*$")
_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def prepare(state: dict[str, Any], actor: str, type_: str, payload: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Return ``(target, normalized_payload)`` or raise BandroomError."""
    if type_ not in EVENT_TYPES:
        raise BandroomError("UNKNOWN_EVENT", f"Unknown event type {type_!r}", hint=f"Known types: {', '.join(EVENT_TYPES)}.")
    if not isinstance(payload, dict):
        raise BandroomError("BAD_PAYLOAD", "Event payload must be an object")
    if type_ != "project_created" and state["project"] is None:
        raise BandroomError("NO_PROJECT", "The project has not been created yet")
    if role_of(state, actor) is None and type_ != "project_created":
        raise BandroomError(
            "UNKNOWN_RESOURCE",
            f"Unknown actor {actor!r}",
            hint=f"Known resources: {', '.join([*SPECIAL_ACTORS, *performers(state)])}.",
        )
    target, normalized = _PREPARERS[type_](state, actor, payload)
    if type_ in _MOVES_NOTES:
        after = clone(state)
        apply_event(after, state["seq"] + 1, actor, type_, normalized)
        _check_no_nested_notes(after)
    return target, normalized


# Events after which notes may sit differently against each other: new clips, a new structure or new time signatures.
_MOVES_NOTES = ("clips_written", "skeleton_set", "song_set")


def _check_no_nested_notes(state: dict[str, Any]) -> None:
    """No note may lie inside a longer note of the same pitch on its track: a MIDI file cannot keep the two apart."""
    for track_id in sorted(state["clips"]):
        found = nested_overlap(placed_notes(state, track_id))
        if found is None:
            continue
        outer, inner = found
        name = _pitch_name(inner.pitch)
        raise BandroomError(
            "NESTED_NOTES",
            f"On {track_id}, the {name} at {inner.section} {format_position(inner.at, section_grid(state, inner.section))} "
            f"starts and ends inside a longer {name} from {outer.section} {format_position(outer.at, section_grid(state, outer.section))}",
            where=f"{track_id}@{inner.section}",
            hint=(
                "In MIDI a note's end stops the earliest note of that pitch still sounding, so the shorter note would cut the longer one. "
                "End the longer note before the shorter one starts, or let the shorter one end at or after the longer one."
            ),
        )


def _pitch_name(number: int) -> str:
    return f"{('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')[number % 12]}{number // 12 - 1}"


def _require(cond: bool, code: str, message: str, *, where: str | None = None, hint: str | None = None) -> None:
    if not cond:
        raise BandroomError(code, message, where=where, hint=hint)


def _require_role(state: dict[str, Any], actor: str, allowed: tuple[str, ...], action: str) -> None:
    role = role_of(state, actor)
    if role not in allowed:
        raise BandroomError(
            "NOT_MAIN" if "main" in allowed else "FORBIDDEN",
            f"{actor} ({role}) may not {action}",
            hint="Ask the main AI to do this." if "main" in allowed else None,
        )


def _string(payload: dict[str, Any], key: str, *, where: str, required: bool = True, default: str = "") -> str:
    value = payload.get(key, None)
    if value is None:
        _require(not required, "BAD_PAYLOAD", f"'{key}' is required", where=where)
        return default
    _require(isinstance(value, str), "BAD_PAYLOAD", f"'{key}' must be a string", where=where)
    return value


# --- project_created ------------------------------------------------------


def _project_created(state: dict[str, Any], actor: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require(state["project"] is None, "PROJECT_EXISTS", "The project already exists")
    _require(actor in SPECIAL_ACTORS, "FORBIDDEN", "Only a person or the system creates a project")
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


# --- song_set -------------------------------------------------------------

SONG_FIELDS = ("title", "key", "time_sig", "meter_changes", "key_changes")


def _song_set(state: dict[str, Any], actor: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change the song's title, key and time signature, and where in the song the time signature or key changes."""
    _require_role(state, actor, ("main", "human"), "change the song's title, key or time signature")
    unknown = set(p) - set(SONG_FIELDS)
    _require(not unknown, "BAD_PAYLOAD", f"Unknown song fields: {sorted(unknown)}", hint=f"A song takes: {', '.join(SONG_FIELDS)}.")
    project = state["project"]
    skeleton = state.get("skeleton")
    total_bars = sum(section["bars"] for section in skeleton["sections"]) if skeleton else None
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
    if p.get("meter_changes") is not None:
        out["meter_changes"] = _bar_changes(p["meter_changes"], "meter_changes", "time_sig", total_bars, lambda v, where: str(parse_time_sig(v, where=where)))
    if p.get("key_changes") is not None:
        out["key_changes"] = _bar_changes(p["key_changes"], "key_changes", "key", total_bars, _key_value)
    out = {k: v for k, v in out.items() if project.get(k, [] if k.endswith("_changes") else None) != v}
    _require(bool(out), "NO_CHANGE", "Nothing to change in the song", hint="Give a title, key, time signature or changes that differ from the current ones (get_state shows them).")
    if skeleton:
        _check_song_still_fits(state, {**project, **out})
    return "song", out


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
        code = "BAD_METER" if what == "time_sig" else "BAD_KEY"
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


def _check_song_still_fits(state: dict[str, Any], project: dict[str, Any]) -> None:
    """With new time signatures, repeated sections, clips, harmony and tempo changes must all still fit."""
    sections = state["skeleton"]["sections"]
    _check_repeats_keep_their_meter(project, sections)
    grids = section_grids(project, sections)
    rooms = section_rooms(project, sections)
    lengths = {section["name"]: section["bars"] for section in sections}
    for track_id, by_section in sorted(state["clips"].items()):
        for section, entry in sorted(by_section.items()):
            where = f"{track_id}@{section}"
            try:
                compile_clip(entry["clip"], grids[section], grids[section].bar_start(lengths[section] + 1), room=rooms[section], where=where)
            except BandroomError as exc:
                raise BandroomError(
                    "METER_CONFLICT",
                    f"With these time signatures the clip on {track_id} in {section} no longer fits: {exc.message}",
                    where=exc.where,
                    hint="Rewrite that clip for the new time signatures first, or keep the time signature there.",
                ) from exc
    for name, chords in (state["skeleton"].get("harmony") or {}).items():
        _harmony_text(name, chords, lengths[name], grids[name])
    try:
        _tempo_changes(bar_meters(project, sum(lengths[s["name"]] for s in sections)), state["skeleton"].get("tempo_map") or [])
    except BandroomError as exc:
        raise BandroomError(exc.code, f"With these time signatures a tempo change no longer fits: {exc.message}", where=exc.where, hint="Move that tempo change with set_tempo first.") from exc


# --- palette_added --------------------------------------------------------


def _palette_added(state: dict[str, Any], actor: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require_role(state, actor, ("main", "human", "system"), "add palette items")
    item_id = _string(p, "item_id", where="item_id")
    _require(
        bool(_ITEM_ID_RE.match(item_id)),
        "BAD_ITEM_ID",
        f"Invalid item id {item_id!r}",
        where="item_id",
        hint="Use dotted names such as keys.rhodes or groove.bossa_main.",
    )
    kind = _string(p, "kind", where="kind")
    _require(kind in PALETTE_KINDS, "BAD_KIND", f"Unknown palette kind {kind!r}", where="kind", hint=f"Use one of: {', '.join(PALETTE_KINDS)}.")
    existing = state["palette"].get(item_id)
    if existing is not None:
        _require(
            existing["kind"] == kind,
            "PALETTE_KIND",
            f"{item_id!r} is already a {existing['kind']}",
            where="kind",
            hint="New versions must keep the item's kind; pick another id for a different kind.",
        )
    body = p.get("body")
    _require(isinstance(body, dict), "BAD_PAYLOAD", "'body' must be an object", where="body")
    note = _string(p, "note", where="note", required=False)
    _BODY_CHECKS.get(kind, lambda s, i, b: None)(state, item_id, body)
    version = (latest_version(state, item_id) or 0) + 1
    payload = {"item_id": item_id, "kind": kind, "version": version, "body": body, "note": note}
    return f"{item_id}@{version}", payload


def _check_instrument(state: dict[str, Any], item_id: str, body: dict[str, Any]) -> None:
    unknown = set(body) - {"program", "drums", "range", "soundfont"}
    _require(not unknown, "BAD_PAYLOAD", f"Unknown instrument fields: {sorted(unknown)}", where="body")
    program = body.get("program")
    _require(
        isinstance(program, int) and not isinstance(program, bool) and 0 <= program <= 127,
        "BAD_PAYLOAD",
        "Instrument 'program' must be a General MIDI program number 0-127",
        where="body.program",
    )
    _require(isinstance(body.get("drums", False), bool), "BAD_PAYLOAD", "'drums' must be true or false", where="body.drums")
    if "range" in body:
        rng = body["range"]
        _require(isinstance(rng, list) and len(rng) == 2, "BAD_PAYLOAD", "'range' must be [low, high]", where="body.range")
        low, high = (parse_pitch(v, where="body.range") for v in rng)
        _require(low <= high, "BAD_PAYLOAD", "'range' low must not be above high", where="body.range")


def _check_performer(state: dict[str, Any], item_id: str, body: dict[str, Any]) -> None:
    role = body.get("role")
    _require(role in PERFORMER_ROLES, "BAD_PAYLOAD", f"Performer 'role' must be one of {PERFORMER_ROLES}", where="body.role")
    _require(isinstance(body.get("app"), str) and body["app"], "BAD_PAYLOAD", "Performer 'app' is required", where="body.app")
    _require(body.get("invoke") in INVOKE_METHODS, "BAD_PAYLOAD", f"Performer 'invoke' must be one of {INVOKE_METHODS}", where="body.invoke")
    aliases = body.get("aliases", [])
    _require(
        isinstance(aliases, list) and all(isinstance(a, str) for a in aliases),
        "BAD_PAYLOAD",
        "'aliases' must be a list of strings",
        where="body.aliases",
    )
    current_main = main_resource(state)
    if role == "main":
        _require(
            current_main in (None, item_id),
            "MAIN_EXISTS",
            f"{current_main} is already the main resource",
            where="body.role",
        )
    elif current_main == item_id:
        raise BandroomError("MAIN_REQUIRED", "The main resource cannot be demoted", where="body.role")


_BODY_CHECKS = {"instrument": _check_instrument, "performer": _check_performer}


# --- skeleton_set ---------------------------------------------------------


def _skeleton_set(state: dict[str, Any], actor: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require_role(state, actor, ("main", "human"), "change the song structure")
    sections = p.get("sections")
    _require(isinstance(sections, list) and sections, "BAD_PAYLOAD", "'sections' must be a non-empty list", where="sections")
    normalized: list[dict[str, Any]] = []
    lengths: dict[str, int] = {}
    copies: dict[str, Any] = {}  # new section name -> the existing section whose clips and harmony it starts with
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
            f"Section {name} appears with different lengths ({lengths[name]} and {bars} bars)",
            where=where,
            hint="Repeated sections share their clips, so they must have the same length. Use another name for a variation.",
        )
        normalized.append({"name": name, "bars": bars})
        unknown = set(section) - {"name", "bars", "copy_of", "starts_at_bar"}  # starts_at_bar: as the summary lists sections; worked out again here
        _require(not unknown, "BAD_SECTION", f"Unknown section fields: {sorted(unknown)}", where=where, hint="A section takes name, bars and copy_of.")
        if section.get("copy_of") is not None:
            source = section["copy_of"]
            _require(
                copies.setdefault(name, source) == source,
                "BAD_SECTION",
                f"Section {name} is said to copy both {copies[name]} and {source}",
                where=f"{where}.copy_of",
            )
    total_bars = sum(s["bars"] for s in normalized)
    old_skeleton = state.get("skeleton") or {}
    old_names = {s["name"] for s in old_skeleton.get("sections", [])}
    _check_repeats_keep_their_meter(state["project"], normalized)
    grids = section_grids(state["project"], normalized)
    rooms = section_rooms(state["project"], normalized)
    for name, source in sorted(copies.items()):
        where = f"sections.{name}.copy_of"
        _require(
            isinstance(source, str) and source in old_names,
            "BAD_SECTION",
            f"Section {name} cannot copy {source!r}: there is no such section in the song now",
            where=where,
            hint=f"Sections now: {', '.join(sorted(old_names)) or 'none'}.",
        )
        _require(
            name not in old_names,
            "BAD_SECTION",
            f"Section {name} already exists; only a new section can start as a copy",
            where=where,
            hint=f"To keep {name} as it is, leave copy_of out. For a new copy, pick a name the song does not use yet.",
        )
        for track_id, by_section in sorted(state["clips"].items()):
            if source in by_section:
                try:
                    compile_clip(
                        by_section[source]["clip"], grids[name], grids[name].bar_start(lengths[name] + 1), room=rooms[name], where=f"{track_id}@{source}"
                    )
                except BandroomError as exc:
                    raise BandroomError(
                        "SKELETON_CONFLICT",
                        f"Section {name} is too short for {track_id}'s clip from {source}: {exc.message}",
                        where=where,
                        hint=f"Give {name} at least as many bars as {source} has, and room after it for notes that run on.",
                    ) from exc

    harmony = p.get("harmony") or {}
    _require(isinstance(harmony, dict), "BAD_PAYLOAD", "'harmony' must map section names to chord strings", where="harmony")
    for name, chords in harmony.items():
        _require(name in lengths, "BAD_SECTION", f"Harmony given for unknown section {name!r}", where=f"harmony.{name}")
        _require(isinstance(chords, str), "BAD_PAYLOAD", "Harmony must be a string", where=f"harmony.{name}")
    harmony = {name: _harmony_text(name, chords, lengths[name], grids[name]) for name, chords in harmony.items()}
    for name, source in copies.items():  # a copied section keeps its source's harmony unless it is given its own
        if name not in harmony and source in (old_skeleton.get("harmony") or {}):
            harmony[name] = old_skeleton["harmony"][source]

    tempos = _tempo_changes(bar_meters(state["project"], total_bars), p.get("tempo_map") or [])

    _check_clips_still_fit(state, lengths, grids, rooms, moved=set(copies.values()))
    payload = {"sections": normalized, "harmony": {k: harmony[k] for k in sorted(harmony)}, "tempo_map": tempos}
    if copies:  # recorded only when used
        payload["copies"] = {k: copies[k] for k in sorted(copies)}
    return "skeleton", payload


def _harmony_text(section: str, chords: str, bars: int, grid: Grid) -> str:
    """Check one section's harmony and give it in its recorded form: bars separated by ' | ', none at the edges.

    The chord names themselves are free text. What is checked is what the bars
    and beats mean, because the automatic pedal follows them.
    """
    where = f"harmony.{section}"
    text = chords.strip()
    if text.startswith("|"):  # a bar line before the first bar or after the last one, as on a chord chart
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    written = [bar.split() for bar in text.split("|")] if text.strip() else []
    _require(
        len(written) <= bars,
        "BAD_HARMONY",
        f"Section {section} has {bars} bars, but its harmony has {len(written)}",
        where=where,
        hint="'|' separates bars. Give at most one group of chords per bar; several chords in one bar go between the same two bar lines.",
    )
    for i, bar in enumerate(written, start=1):
        if len(bar) < 2:
            continue  # one chord fills its bar whatever follows a colon
        beats = [_chord_beats(chord) for chord in bar]
        if all(b is None for b in beats):
            continue  # no beats given: the chords share the bar evenly
        _require(
            all(b is not None and b > 0 for b in beats) and abs(sum(b or 0.0 for b in beats) - grid.meter(i).numerator) < 1e-9,
            "BAD_HARMONY",
            f"Bar {i} of section {section}: the chords' beats must be given for every chord and add up to {grid.meter(i).numerator}, got '{' '.join(bar)}'",
            where=f"{where}.bar{i}",
            hint=(
                f"Either give no beats (the chords share the bar evenly) or give them for each chord, for example 'Dm7:{grid.meter(i).numerator - 1} G7:1'. "
                "A number after ':' is read as beats, so write G7, not G:7."
            ),
        )
    return " | ".join(" ".join(bar) for bar in written)


def _chord_beats(chord: str) -> float | None:
    """The beats a chord is given ("Dm7:3"), or None. Anything else after a colon belongs to the chord's name ("C:maj7")."""
    _, sep, beats = chord.rpartition(":")
    try:
        return float(beats) if sep else None
    except ValueError:
        return None


def _tempo_changes(meters: list[TimeSig], tempo_map: Any) -> list[dict[str, Any]]:
    """Check the tempo changes of a song whose bars have these time signatures and give them in their recorded form."""
    _require(isinstance(tempo_map, list), "BAD_PAYLOAD", "'tempo_map' must be a list", where="tempo_map")
    total_bars = len(meters)
    last, last_ramp = (0, 0, 0), False
    tempos = []
    for i, change in enumerate(tempo_map):
        where = f"tempo_map[{i}]"
        _require(isinstance(change, dict), "BAD_PAYLOAD", "Each tempo change must be an object", where=where)
        unknown = set(change) - {"bar", "beat", "tick", "bpm", "ramp"}
        _require(not unknown, "BAD_TEMPO", f"Unknown tempo fields: {sorted(unknown)}", where=where, hint="A tempo change takes bar, beat, tick, bpm and ramp.")
        bar, beat, tick = change.get("bar"), change.get("beat", 1), change.get("tick", 0)
        bpm, ramp = change.get("bpm"), change.get("ramp", False)
        _require(isinstance(ramp, bool), "BAD_TEMPO", "ramp must be true or false", where=f"{where}.ramp", hint="Use ramp: true for a gradual change; leave it out for a sudden one.")
        # A gradual change may arrive exactly at the end of the song: the bar after the last one, beat 1.
        at_end = ramp and bar == total_bars + 1 and beat == 1 and tick == 0
        _require(
            isinstance(bar, int) and not isinstance(bar, bool) and (1 <= bar <= total_bars or at_end),
            "BAD_TEMPO",
            f"A tempo change's bar must be within 1-{total_bars}",
            where=f"{where}.bar",
            hint=(
                f"Bars are counted over the whole song, which has {total_bars}. "
                f"Only a gradual change (ramp: true) may sit on bar {total_bars + 1}, beat 1: it arrives as the song ends."
            ),
        )
        meter = meters[min(bar, total_bars) - 1] if isinstance(bar, int) and not isinstance(bar, bool) and 1 <= bar <= total_bars + 1 and total_bars else None
        beats_per_bar = meter.numerator if meter else 4
        _require(
            isinstance(beat, int) and not isinstance(beat, bool) and 1 <= beat <= beats_per_bar,
            "BAD_TEMPO",
            f"A tempo change's beat must be within 1-{beats_per_bar}",
            where=f"{where}.beat",
            hint=f"Beats are whole numbers 1-{beats_per_bar}; leave beat out for the first beat.",
        )
        beat_ticks = meter.ticks_per_beat if meter else 480
        _require(
            isinstance(tick, int) and not isinstance(tick, bool) and 0 <= tick < beat_ticks and not (at_end and tick),
            "BAD_TEMPO",
            f"A tempo change's tick must be within 0-{beat_ticks - 1}",
            where=f"{where}.tick",
            hint=f"tick places the change between beats: 0-{beat_ticks - 1} ticks after the beat ({beat_ticks} ticks to a beat here). Leave it out to change on the beat.",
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


def _tempo_set(state: dict[str, Any], actor: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change the tempo changes only; the sections and harmony stay."""
    _require_role(state, actor, ("main", "human"), "change the song's tempo")
    skeleton = state.get("skeleton")
    _require(skeleton is not None, "NO_SKELETON", "Set the song structure before its tempo changes", hint="Call set_skeleton first.")
    total_bars = sum(section["bars"] for section in skeleton["sections"])
    return "tempo", {"tempo_map": _tempo_changes(bar_meters(state["project"], total_bars), p.get("tempo_map") or [])}


def _check_repeats_keep_their_meter(project: dict[str, Any], sections: list[dict[str, Any]]) -> None:
    """A repeated section shares its clips, so every time it appears its bars must have the same time signatures."""
    for name, first, other in repeat_meter_conflicts(project, sections):
        raise BandroomError(
            "METER_CONFLICT",
            f"Section {name} starts at bar {first} and again at bar {other}, and its bars have different time signatures there",
            where=f"sections.{name}",
            hint=f"Repeated sections share their clips. Give the appearance at bar {other} its own name (copy_of: \"{name}\"), or move the time signature change.",
        )


def _check_clips_still_fit(state: dict[str, Any], lengths: dict[str, int], grids: dict[str, Grid], rooms: dict[str, int], *, moved: set[str]) -> None:
    """A section that leaves the song must hold nothing, unless its clips move on as a copy under a new name."""
    for track_id, by_section in sorted(state["clips"].items()):
        for section, entry in sorted(by_section.items()):
            where = f"{track_id}@{section}"
            if section not in lengths:
                if section in moved or clip_is_empty(entry["clip"]):
                    continue
                raise BandroomError(
                    "SKELETON_CONFLICT",
                    f"Section {section} still has notes or curves on {track_id}",
                    where=where,
                    hint=(
                        f"Keep {section}; or empty its clips first (write_clips with \"notes\": [] and no curves on each track that plays it); "
                        f"or rename it by adding a section with \"copy_of\": \"{section}\"."
                    ),
                )
            try:
                compile_clip(entry["clip"], grids[section], grids[section].bar_start(lengths[section] + 1), room=rooms[section], where=where)
            except BandroomError as exc:
                raise BandroomError(
                    "SKELETON_CONFLICT",
                    f"The new structure breaks the clip on {track_id} in {section}: {exc.message}",
                    where=exc.where,
                    hint="Keep the section long enough and leave room after it for notes that run on, or rewrite the clip first.",
                ) from exc


# --- reverted -------------------------------------------------------------


def _reverted(state: dict[str, Any], actor: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Put the song back as it was after an earlier change. Everything recorded since stays in the log."""
    _require_role(state, actor, ("main", "human"), "restore an earlier state")
    to_seq = p.get("to_seq")
    floor = setup_seq(state)
    _require(state["seq"] > floor, "NOTHING_TO_UNDO", "There is no earlier change to go back to", hint="The song is as it was created.")
    _require(
        isinstance(to_seq, int) and not isinstance(to_seq, bool) and floor <= to_seq <= state["seq"],
        "BAD_SEQ",
        f"to_seq must be an earlier change, {floor}-{state['seq'] - 1}, got {to_seq!r}",
        where="to_seq",
        hint=f"get_history lists the changes with their seq; any of them may be named, undone ones too. {floor} is the song as it was created; it cannot go back further.",
    )
    _require(to_seq != state["seq"], "NO_CHANGE", f"The song is already as it was after change {to_seq}", where="to_seq", hint="Give an earlier seq; get_history lists them.")
    kind = p.get("kind")
    _require(kind in (None, "undo", "redo"), "BAD_PAYLOAD", f"Unknown restore kind {kind!r}", where="kind")
    out: dict[str, Any] = {"to_seq": to_seq}
    if kind:
        out["kind"] = kind
    return f"seq {to_seq}", out


# --- effects_set ----------------------------------------------------------


def _effects_set(state: dict[str, Any], actor: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Choose the song's reverb and chorus. Only what changes is recorded; null returns a setting to its default."""
    _require_role(state, actor, ("main", "human"), "change the song's effects")
    current = state.get("effects") or {}
    unknown_effects = set(p) - {"reverb", "chorus"}
    _require(not unknown_effects, "BAD_EFFECT", f"Unknown effects: {sorted(unknown_effects)}", hint="The song has a reverb and a chorus.")
    out: dict[str, Any] = {}
    for effect in ("reverb", "chorus"):
        if effect not in p:
            continue
        given = p[effect]
        if given is None:  # the whole effect back to its default
            if current.get(effect):
                out[effect] = None
            continue
        allowed = ("type", *SETTINGS[effect])
        _require(isinstance(given, dict), "BAD_EFFECT", f"'{effect}' must be an object or null", where=effect, hint=f"Give any of: {', '.join(allowed)}.")
        unknown = set(given) - set(allowed)
        _require(not unknown, "BAD_EFFECT", f"Unknown {effect} settings: {sorted(unknown)}", where=effect, hint=f"A {effect} takes: {', '.join(allowed)}.")
        changed: dict[str, Any] = {}
        for name, value in given.items():
            where = f"{effect}.{name}"
            if value is not None and name == "type":
                _require(value in types_of(effect), "BAD_EFFECT", f"Unknown {effect} type {value!r}", where=where, hint=f"Use one of: {', '.join(types_of(effect))}.")
            elif value is not None:
                top = SETTINGS[effect][name][1]
                ok = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= top
                _require(
                    ok,
                    "BAD_EFFECT",
                    f"{where} must be a whole number 0-{top} (or null for the default), got {value!r}",
                    where=where,
                    hint=f"Round to a whole number from 0 to {top}.",
                )
            if (current.get(effect) or {}).get(name) != value:
                changed[name] = value
        if changed:
            out[effect] = changed
    _require(bool(out), "NO_CHANGE", "Nothing to change in the song's effects", hint="Give a reverb or chorus setting that differs from the current one.")
    return "effects", out


# --- track_created --------------------------------------------------------


def _track_created(state: dict[str, Any], actor: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    _require_role(state, actor, ("main", "human"), "create tracks")
    track_id = _string(p, "track_id", where="track_id")
    _require(
        bool(_NAME_RE.match(track_id)),
        "BAD_TRACK",
        f"Invalid track id {track_id!r}",
        where="track_id",
        hint="Use letters, digits and underscores, starting with a letter (Piano, Drums).",
    )
    _require(
        track_id not in state["tracks"],
        "TRACK_EXISTS",
        f"Track {track_id} already exists",
        where="track_id",
        hint="Use set_track to change it, or pick another id for a second track of the same instrument (for example Piano2).",
    )
    instrument = resolve_ref(state, _string(p, "instrument", where="instrument"), "instrument", where="instrument")
    persona = _string(p, "persona", where="persona", required=False)
    owner = main_resource(state)
    _require(owner is not None, "NO_MAIN", "There is no main resource to own the track")
    out = {"track_id": track_id, "instrument": instrument, "persona": persona, "owner": owner}
    if p.get("mix") is not None:
        mix = {k: v for k, v in _mix(p["mix"]).items() if v is not None}
        if mix:
            out["mix"] = mix
    if p.get("bend_range") is not None:
        out["bend_range"] = _bend_range(p["bend_range"])
    return track_id, out


MIX_KEYS = ("volume", "pan", "reverb", "chorus")


def _mix(value: Any) -> dict[str, int | None]:
    """A track's own mix levels, 0-127 each. None for a level means: back to the instrument's default."""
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


# --- track_updated --------------------------------------------------------


def _track_updated(state: dict[str, Any], actor: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Change a track's instrument, persona, mix or bend range. The person may change any track; an AI only its own, as the main."""
    _require_role(state, actor, ("main", "human"), "change tracks")
    track_id = _string(p, "track_id", where="track_id")
    track = state["tracks"].get(track_id)
    _require(
        track is not None,
        "TRACK_MISSING",
        f"Track {track_id!r} does not exist",
        where="track_id",
        hint=f"Existing tracks: {', '.join(sorted(state['tracks'])) or 'none'}.",
    )
    if actor != "human" and track["owner"] != actor:
        raise BandroomError(
            "NOT_OWNER",
            f"{track_id} belongs to {track['owner']}",
            where="track_id",
            hint=f"The owner of {track_id} is {track['owner']}. Ask the person to change it in the track screen.",
        )
    out: dict[str, Any] = {"track_id": track_id}
    if p.get("instrument") is not None:
        instrument = resolve_ref(state, _string(p, "instrument", where="instrument"), "instrument", where="instrument")
        was_drums = bool(palette_body(state, track["instrument"]).get("drums", False))
        _require(
            bool(palette_body(state, instrument).get("drums", False)) == was_drums,
            "BAD_INSTRUMENT",
            "A drum track stays a drum kit, and a melodic track stays melodic",
            where="instrument",
            hint="Drum notes are drum sounds, not pitches. Create a new track for the other kind.",
        )
        if instrument != track["instrument"]:
            out["instrument"] = instrument
    if p.get("persona") is not None:
        persona = _string(p, "persona", where="persona")
        if persona != track["persona"]:
            out["persona"] = persona
    if p.get("mix") is not None:
        current = track.get("mix", {})
        changed = {k: v for k, v in _mix(p["mix"]).items() if current.get(k) != v}
        if changed:
            out["mix"] = changed
    if p.get("bend_range") is not None:
        bend_range = _bend_range(p["bend_range"])
        for section, entry in sorted(state["clips"].get(track_id, {}).items()):
            ticks = section_ticks(state, section) or 0
            for curve in clip_curves(entry["clip"], section_grid(state, section), ticks, where=f"{track_id}@{section}"):
                widest = max(abs(value) for _, value in curve.points) if curve.kind == "bend" else 0
                _require(
                    widest <= bend_range,
                    "BEND_TOO_WIDE",
                    f"{track_id}@{section} bends by {widest} semitones, more than a range of {bend_range}",
                    where="bend_range",
                    hint="Keep the range at least as wide as the widest bend written on this track, or rewrite that clip first.",
                )
        if bend_range != track.get("bend_range", DEFAULT_BEND_RANGE):
            out["bend_range"] = bend_range
    _require(len(out) > 1, "NO_CHANGE", f"Nothing to change on {track_id}", where="track_id", hint="Give a different instrument, persona, mix or bend_range.")
    return track_id, out


# --- clips_written --------------------------------------------------------


def _clips_written(state: dict[str, Any], actor: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    track_id = _string(p, "track", where="track")
    track = state["tracks"].get(track_id)
    _require(
        track is not None,
        "TRACK_MISSING",
        f"Track {track_id!r} does not exist",
        where="track",
        hint=f"Existing tracks: {', '.join(sorted(state['tracks'])) or 'none'}.",
    )
    if track["owner"] != actor:
        raise BandroomError(
            "NOT_OWNER",
            f"{track_id} belongs to {track['owner']}",
            where="track",
            hint=f"The owner of {track_id} is {track['owner']}. Only the owner writes to a track; tell the person what you would change.",
        )
    _require(state["skeleton"] is not None, "NO_SKELETON", "Set the song structure before writing clips", hint="Call set_skeleton first.")
    clips = p.get("clips")
    _require(isinstance(clips, list) and clips, "BAD_PAYLOAD", "'clips' must be a non-empty list", where="clips")
    seen: set[str] = set()
    out = []
    for i, clip in enumerate(clips):
        where = f"clips[{i}]"
        _require(isinstance(clip, dict), "BAD_PAYLOAD", "Each clip must be an object", where=where)
        section = clip.get("section")
        ticks = section_ticks(state, section) if isinstance(section, str) else None
        _require(
            ticks is not None,
            "SECTION_MISSING",
            f"Unknown section {section!r}",
            where=f"{where}.section",
            hint=f"Sections: {', '.join(sorted({s['name'] for s in state['skeleton']['sections']}))}.",
        )
        _require(section not in seen, "BAD_PAYLOAD", f"Section {section} appears twice in one write", where=f"{where}.section")
        seen.add(section)
        grid = section_grid(state, section)
        notes, compiler = compile_clip(clip, grid, ticks, room=section_room(state, section), where=f"{track_id}@{section}")
        bend_range = track.get("bend_range", DEFAULT_BEND_RANGE)
        for curve in clip_curves(clip, grid, ticks, where=f"{track_id}@{section}"):
            widest = max(abs(value) for _, value in curve.points) if curve.kind == "bend" else 0
            _require(
                widest <= bend_range,
                "COMPILE_ERROR",
                f"A bend of {widest} semitones is wider than {track_id}'s bend range of {bend_range}",
                where=f"{track_id}@{section}.bend",
                hint=f"Keep bends within ±{bend_range} semitones on this track, or widen its range first: set_track(track, bend_range=N), up to {MAX_BEND_SEMITONES}.",
            )
        out.append({"clip": clip, "compiled_hash": notes_hash(notes, compiler), "compiler": compiler})
    target = f"{track_id}@{','.join(c['clip']['section'] for c in out)}"
    return target, {"track": track_id, "clips": out}


_PREPARERS = {
    "project_created": _project_created,
    "song_set": _song_set,
    "palette_added": _palette_added,
    "skeleton_set": _skeleton_set,
    "tempo_set": _tempo_set,
    "effects_set": _effects_set,
    "track_created": _track_created,
    "track_updated": _track_updated,
    "clips_written": _clips_written,
    "reverted": _reverted,
}
