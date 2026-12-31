"""Checks of what a song and its tracks set on the synthesizer by name: the song's effects, a track's GS and XG part
settings, the synthesizer's own settings, and the entries of a ``system_exclusive`` list.

What each takes and which bytes it sends are decided in ``bandroom/export`` (``effects``, ``effect_types``,
``system_exclusive``, ``synthesizer``, ``exclusive_entries``); who may write them, in ``rules.py``, which calls this.

An effect that plays on one track keeps that track's id, so it stays that track's whatever the track is called, and is
no other's once it is gone. It is given and read by the track's name; one whose track is gone reads as
``{"gone_track": id}``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NamedTuple, Protocol

from bandroom.core.inputs import require_kind, track_of
from bandroom.core.layout import named_entry
from bandroom.core.state import TRACK_GROUPS, TUNING_SETTINGS, merged_settings, track_names_by_id
from bandroom.core.tool_input import refuse_unknown
from bandroom.dsl.automation import MAX_BEND_RANGE
from bandroom.dsl.parse import parse_pitch
from bandroom.errors import BandroomError, require, require_whole
from bandroom.export.effect_types import TYPES
from bandroom.export.effects import EFFECTS, FIELDS, SETTINGS, block_fields
from bandroom.export.exclusive_entries import (
    DRUM_KEY,
    DRUM_KIT_NUMBERS,
    KEY_TUNING_TOP,
    MASTER,
    OCTAVE_TUNING,
    OCTAVE_TUNING_CENTS,
    SONG_ENTRIES,
    TRACK_ENTRIES,
    USER_DRUM_KEY,
    USER_DRUM_SETS,
)
from bandroom.export.synthesizer import PART_SYNTHESIZER, SONG_SYNTHESIZER, Setting
from bandroom.export.system_exclusive import DRUM_PART_SETTINGS, GS, NORMAL_PART, PART_SETTINGS, RESET_MESSAGES, TRACK_SETTING_OF, XG, XG_PART_SETTINGS, XG_TRACK_SETTING_OF
from bandroom.jsonutil import is_number, is_whole, whole_range
from bandroom.midi.numbers import CENTS_PER_SEMITONE, DATA_BYTE_MAX, DATA_BYTE_MIN, whole_cents

EXCLUSIVE = "BAD_SYSTEM_EXCLUSIVE"
_ENTRIES = tuple(dict.fromkeys((*SONG_ENTRIES, *TRACK_ENTRIES)))


class _Takes(Protocol):
    def accepts(self, value: Any) -> bool: ...
    def takes(self) -> str: ...


_DEFAULTS = "null returns it to the default."


def _value(parameter: _Takes, value: Any, where: str, code: str, hint: str | None = _DEFAULTS) -> None:
    require(parameter.accepts(value), code, f"{where} must be {parameter.takes()}, got {value!r}", where=where, hint=hint)


def _settings(table: Mapping[str, _Takes], given: Any, where: str, code: str, *, what: str, nulls: bool) -> dict[str, Any]:
    """Settings of one table, each checked. ``nulls``: whether null takes one back to its default; an entry placed
    in a section says a value."""
    require(isinstance(given, dict) and bool(given or nulls), code, f"'{where}' must be an object of {what}", where=where, hint=f"Give any of: {', '.join(table)}.")
    refuse_unknown(given, table, code, what, where=where, hint=f"Give any of: {', '.join(table)}.")
    for name, value in given.items():
        if value is not None or not nulls:
            _value(table[name], value, f"{where}.{name}", code, _DEFAULTS if nulls else None)
    return dict(given)


def changed_settings(given: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """The settings given (a mix, a group of settings, an effect's) that differ from ``current``: a new value, or None
    to take one set back to its default. A new track or effect has no current settings, so a None given changes
    nothing there."""
    return {k: v for k, v in given.items() if current.get(k) != v}


# --- the groups of settings of a track (``state.TRACK_GROUPS``) and of the song ---------------------------------------

class _PartSettings(NamedTuple):
    """A system's part settings, the ones a track keeps as its own setting instead (by that one's name), the code a
    wrong one is refused with, and what one is called."""

    table: Mapping[str, _Takes]
    tracks_own: Mapping[str, str]
    code: str
    what: str


_PARTS = {
    GS: _PartSettings(PART_SETTINGS, TRACK_SETTING_OF, code="BAD_GS", what="GS part setting"),
    XG: _PartSettings(XG_PART_SETTINGS, XG_TRACK_SETTING_OF, code="BAD_XG", what="XG part setting"),
}


def _part(system: str, given: Any, *, drums: bool, entry: str | None = None) -> dict[str, Any]:
    """A track's part settings of one system (``gs``, ``xg``): settings its part of the synthesizer keeps. None for a
    setting means: back to the synthesizer's own. ``entry``: the path of the entry placed in a section that gives them,
    which says a value for each."""
    table, tracks_own, own_code, what = _PARTS[system]
    code, at = (own_code, system) if entry is None else (EXCLUSIVE, f"{entry}.{system}")
    drum_settings = DRUM_PART_SETTINGS[system]
    require(isinstance(given, dict), code, f"'{at}' must be an object", where=at, hint=f"Give the {what}s to change by name (see get_guide('channel')).")
    for name, value in given.items():
        where = f"{at}.{name}"
        own = tracks_own.get(name)
        require(own is None, code, f"'{name}' is the track's own {own}", where=where, hint=f"set_track(track, {own}=...) sets it for every synthesizer.")
        require(
            name in table or name in drum_settings,
            code,
            f"Unknown {what} {name!r}",
            where=at,
            hint=f"{what}s: {', '.join(n for n in table if '_to_' not in n)}, <source>_to_<destination>, and {', '.join(drum_settings)} (see get_guide('channel')).",
        )
        if value is None and entry is None:
            continue
        _value(table.get(name) or drum_settings[name], value, where, code, _DEFAULTS if entry is None else None)
        if name in drum_settings and not drums:
            normal = NORMAL_PART[name]
            require(value == normal, code, f"'{name}' {value!r} makes a drum part, and this track is pitched", where=where,
                    hint=f"A pitched track takes {normal!r}, which asks for an instrument's part. A drum track is one whose instrument is a drum kit.")
    return dict(given)


# What each tuning a track sets is worth trying, for a value it does not take.
_TUNING_HINTS = {
    "fine_tuning": "For example 7 for a little sharp, -12.5 for a little flat.",
    "coarse_tuning": "For example -12 to play an octave lower.",
    "modulation_depth_range": "The vibrato depth asked for at full modulation, for example 0.5 (a quarter tone) or 1; the synthesizer decides how far the pitch moves.",
}


def tuning(setting: str, value: Any, *, entry: str | None = None) -> int | float:
    """A track's fine tuning (cents), coarse tuning (semitones) or modulation depth range (semitones). ``entry``: as in
    ``_part``."""
    low, high, whole = TUNING_SETTINGS[setting]
    require(
        is_number(value, low, high, integral=whole),
        "BAD_TUNING" if entry is None else EXCLUSIVE,
        f"{setting} must be {'a whole number' if whole else 'a number'} of {'cents' if setting == 'fine_tuning' else 'semitones'} from {low} to {high}, got {value!r}",
        where=setting if entry is None else f"{entry}.{setting}",
        hint=_TUNING_HINTS[setting] + (f" unset: ['{setting}'] takes it away." if entry is None else ""),
    )
    return int(value) if whole else value


def bend_range(value: Any, *, entry: str | None = None) -> int | float:
    """How far a full bend reaches, in semitones and whole cents, as registered parameter 0 sends it. ``entry``: as in
    ``_part``."""
    require(
        is_number(value, 0, MAX_BEND_RANGE) and value == whole_cents(value) / CENTS_PER_SEMITONE,
        "BAD_BEND_RANGE" if entry is None else EXCLUSIVE,
        f"bend_range must be semitones from 0 to {MAX_BEND_RANGE}, with at most two decimals (cents), got {value!r}",
        where="bend_range" if entry is None else f"{entry}.bend_range",
        hint="2 is the usual range; 12 allows an octave. A fraction is sent as cents: 2.5 is 2 semitones 50 cents.",
    )
    return value


# What an entry of a track's list may give of its settings, each checked as set_track takes it: the whole of a track's
# sound that can change inside the song, and ``octave_tuning``, the octave's twelve keys by cents, which only an entry
# gives.
_ENTRY_SETTINGS = ("bend_range", *TUNING_SETTINGS, OCTAVE_TUNING, *_PARTS, "synthesizer")


def _track_settings(given: Any, where: str, drums: bool) -> dict[str, Any]:
    """The settings of a track an entry gives from its place on, the track's others left as they are there, as set_track
    takes them; none given: the track's own again (``export.automation``)."""
    require(isinstance(given, dict), EXCLUSIVE, f"'{where}' must be an object", where=where, hint=f"Give any of {', '.join(_ENTRY_SETTINGS)}, or {{}} for the track's own settings again.")
    refuse_unknown(given, _ENTRY_SETTINGS, EXCLUSIVE, "settings", where=where, hint=f"It takes: {', '.join(_ENTRY_SETTINGS)}.")
    out = {}
    for name, value in given.items():
        if name in _PARTS:
            out[name] = _part(name, value, drums=drums, entry=where)
        elif name == "bend_range":
            out[name] = bend_range(value, entry=where)
        elif name == OCTAVE_TUNING:
            low, high = OCTAVE_TUNING_CENTS
            require(isinstance(value, list) and len(value) == 12 and all(is_whole(cents, low, high) for cents in value), EXCLUSIVE,
                    f"{where}.{name} must be twelve values in cents, C to B, each {whole_range(low, high)}, got {value!r}", where=f"{where}.{name}",
                    hint="Twelve zeros take the tuning away.")
            out[name] = list(value)
        elif name == "synthesizer":
            out[name] = _placed_synthesizer(PART_SYNTHESIZER, value, f"{where}.{name}")
        else:
            out[name] = tuning(name, value, entry=where)
    return out


def _placed_synthesizer(table: Mapping[str, Setting], given: Any, where: str) -> dict[str, Any]:
    """The synthesizer's own settings an entry gives from its place on, a value for each. Null is one only of a track's
    setting that follows the song's when nothing sets it: from there it follows the song's again."""
    followed = {name for name, value in given.items() if value is None and name in table and table[name].default is None} if isinstance(given, dict) else set()
    if followed and followed == set(given):
        return dict(given)
    _settings(table, {name: value for name, value in given.items() if name not in followed} if followed else given, where, EXCLUSIVE, what="synthesizer settings", nulls=False)
    return dict(given)


def group_changes(track: dict[str, Any], given: Mapping[str, Any], *, drums: bool) -> dict[str, dict[str, Any]]:
    """What a track's creation or change gives of its groups of settings, checked, as they differ from its own."""
    out = {}
    for group in TRACK_GROUPS:
        if given.get(group) is None:
            continue
        checked = _part(group, given[group], drums=drums) if group in _PARTS else synthesizer(PART_SYNTHESIZER, given[group])
        if changed := changed_settings(checked, track.get(group, {})):
            out[group] = changed
    return out


def synthesizer(table: Mapping[str, _Takes], given: Any) -> dict[str, Any]:
    """The synthesizer's own settings, of the song (``SONG_SYNTHESIZER``) or of a track (``PART_SYNTHESIZER``)."""
    return _settings(table, given, "synthesizer", code="BAD_SYNTHESIZER", what="synthesizer settings", nulls=True)


def song_synthesizer(song: dict[str, Any], given: Any) -> dict[str, Any]:
    """The song's ``synthesizer`` settings given, checked, as they differ from the ones it has."""
    return changed_settings(synthesizer(SONG_SYNTHESIZER, given), song.get("synthesizer", {}))


# --- effects ----------------------------------------------------------------------------------------------------------------


def _target(state: dict[str, Any], value: Any, where: str, code: str) -> int:
    """The track an effect plays on, by its id. The id of a track that is gone is taken as it is read, so what named it
    can be written back; no track that exists is named by its id, and none that is still to be made: ids are allocated monotonically
    in track creation order, including when an import creates several tracks at once."""
    if isinstance(value, dict):
        gone = value.get("gone_track")
        require(set(value) == {"gone_track"} and is_whole(gone) and 0 < gone <= state.get("last_track_id", 0) and gone not in track_names_by_id(state), code,
                f"{where} must be a track's name", where=where, hint="An effect whose track is gone reads as {\"gone_track\": id}; name the track it is to play on.")
        return gone
    name, track = track_of(state, value, where=where)
    require_kind(name, track, vocal=False, doing="has an effect inserted", where=where)
    return track["id"]


def _type_parameters(effect: str, kind: str, given: Any, where: str, code: str, *, nulls: bool) -> dict[str, Any]:
    """Parameters of one type of an effect, each checked."""
    table = TYPES[effect][kind].parameters
    require(bool(table), code, f"The {effect} type {kind} has no parameters", where=where)
    return _settings(table, given, where, code, what=f"{kind} parameters", nulls=nulls)


def _type_named(effect: str, value: Any, where: str, code: str) -> str:
    require(isinstance(value, str) and value in TYPES[effect], code, f"Unknown {effect} type {value!r}", where=where, hint=f"Types: {', '.join(TYPES[effect])}.")
    return value


def changed_effect(state: dict[str, Any], effect: str, given: Any, current: dict[str, Any]) -> dict[str, Any]:
    """What a change of an effect gives, checked, as it differs from the settings it has (``current``).

    An effect whose settings depend on its type holds that type's parameters together (``parameters``), and a change
    records them whole: another type starts from its own, so the ones of the type before it go."""
    code = "BAD_EFFECT"
    allowed = block_fields(effect)
    require(isinstance(given, dict), code, f"'{effect}' must be an object", where=effect, hint=f"Give any of: {', '.join(allowed)}. unset: ['{effect}'] takes it back to its default.")
    refuse_unknown(given, allowed, code, f"{effect} settings", where=effect, hint=f"{effect} takes: {', '.join(allowed)}.")
    table = SETTINGS.get(effect) or FIELDS[effect]
    for name, value in given.items():
        if name in table and value is not None:
            _value(table[name], value, f"{effect}.{name}", code)
    if effect in SETTINGS:
        return changed_settings(given, current)
    wanted = {name: value for name, value in given.items() if name in table}
    kind = current.get("type")
    if "type" in given:
        wanted["type"] = kind = None if given["type"] is None else _type_named(effect, given["type"], f"{effect}.type", code)
    held = current.get("parameters", {}) if kind == current.get("type") else {}
    if given.get("parameters") is not None:
        where = f"{effect}.parameters"
        if kind is None:
            raise BandroomError(code, "An effect's parameters are its type's, and this one has no type", where=where, hint=f"Give the type with them: {', '.join(TYPES[effect])}.")
        held = merged_settings(held, _type_parameters(effect, kind, given["parameters"], where, code, nulls=True))
    elif "parameters" in given:
        held = {}
    wanted["parameters"] = held or None
    if "track" in given:
        wanted["track"] = None if given["track"] is None else _target(state, given["track"], f"{effect}.track", code)
    return changed_settings(wanted, current)


def shown_effects(effects: Mapping[str, Any], names: Mapping[int, str]) -> dict[str, Any]:
    """Effects as they are read, in the order they are sent: the track one plays on by its name now, or its id when it
    is gone (``names``: each track's name, by its id); None is an entry's that has it play on no track."""
    return {
        effect: {**settings, "track": names.get(on, {"gone_track": on})} if (on := settings.get("track")) is not None else dict(settings)
        for effect in EFFECTS if (settings := effects.get(effect))
    }


# --- system exclusive entries ---------------------------------------------------------------------------------------------


def _placed_effects(state: dict[str, Any], given: Any, where: str) -> dict[str, Any]:
    """The effects an entry sets where it sits, by name: the settings given and no others. ``type`` chooses a type,
    which sets the effect's parameters to that type's; ``of_type`` says whose the parameters are without choosing it."""
    require(isinstance(given, dict) and bool(given), EXCLUSIVE, f"'{where}' must be an object of effects", where=where, hint=f"Give any of: {', '.join(EFFECTS)}.")
    refuse_unknown(given, EFFECTS, EXCLUSIVE, "effects", where=where, hint=f"The song has: {', '.join(EFFECTS)}.")
    out: dict[str, Any] = {}
    for effect, settings in given.items():
        at = f"{where}.{effect}"
        if effect in SETTINGS:
            out[effect] = _settings(SETTINGS[effect], settings, at, EXCLUSIVE, what=f"{effect} settings", nulls=False)
            continue
        allowed = (*block_fields(effect), "of_type")
        require(isinstance(settings, dict) and bool(settings), EXCLUSIVE, f"'{at}' must be an object of settings", where=at, hint=f"Give any of: {', '.join(allowed)}.")
        refuse_unknown(settings, allowed, EXCLUSIVE, f"{effect} settings", where=at, hint=f"{effect} takes: {', '.join(allowed)}.")
        types = [name for name in ("type", "of_type") if name in settings]
        require(
            len(types) < 2 and ("of_type" not in settings or "parameters" in settings) and ("parameters" not in settings or bool(types)),
            EXCLUSIVE,
            f"{at} takes its parameters with either 'type', which chooses the type there, or 'of_type', which names the type that plays there already",
            where=at,
        )
        kind = _type_named(effect, settings[types[0]], f"{at}.{types[0]}", EXCLUSIVE) if types else None
        out[effect] = dict(settings)
        for name, value in settings.items():
            if name in FIELDS[effect]:
                _value(FIELDS[effect][name], value, f"{at}.{name}", EXCLUSIVE, None)
        if "parameters" in settings and kind is not None:
            _type_parameters(effect, kind, settings["parameters"], f"{at}.parameters", EXCLUSIVE, nulls=False)
        if settings.get("track") is not None:  # null: from there it plays on no track
            out[effect]["track"] = _target(state, settings["track"], f"{at}.track", EXCLUSIVE)
    return out


def _keys(table: Mapping[str, _Takes], given: Any, where: str) -> list[dict[str, Any]]:
    """What an entry sets on single keys: ``[{key, ...}]``, each key as a pitch name or its number, kept as its number."""
    example = f"For example [{{\"key\": 38, \"{next(iter(table))}\": ...}}]; a key takes any of: {', '.join(table)}."
    require(isinstance(given, list) and bool(given), EXCLUSIVE, f"'{where}' must be a list of keys", where=where, hint=example)
    out = []
    for i, row in enumerate(given):
        at = f"{where}[{i}]"
        require(isinstance(row, dict) and "key" in row, EXCLUSIVE, f"'{at}' must be an object with its key", where=at, hint=example)
        out.append({"key": parse_pitch(row["key"], where=f"{at}.key"),
                    **_settings(table, {k: v for k, v in row.items() if k != "key"}, at, EXCLUSIVE, what="settings of a key", nulls=False)})
    return out


def _shape(given: Any, fields: tuple[str, ...], where: str, example: str) -> dict[str, Any]:
    require(isinstance(given, dict) and set(given) == set(fields), EXCLUSIVE, f"'{where}' takes {' and '.join(fields)}", where=where, hint=f"For example {example}.")
    return given


def _key_tuning(given: Any, where: str) -> dict[str, Any]:
    """Single keys' pitches, by cents from each key's own: what the synthesizer plays instead on every instrument with
    this program number."""
    given = _shape(given, ("program", "keys"), where, '{"program": 0, "keys": [{"key": "E4", "cents": -14}]}')
    require_whole(given["program"], DATA_BYTE_MIN, DATA_BYTE_MAX, EXCLUSIVE, f"{where}.program", where=f"{where}.program")
    require(isinstance(given["keys"], list) and bool(given["keys"]), EXCLUSIVE, f"'{where}.keys' must be a list of keys", where=f"{where}.keys")
    keys = []
    for i, row in enumerate(given["keys"]):
        at = f"{where}.keys[{i}]"
        _shape(row, ("key", "cents"), at, '{"key": "E4", "cents": -14}')
        key = parse_pitch(row["key"], where=f"{at}.key")
        require(is_number(row["cents"]) and 0 <= key + row["cents"] / CENTS_PER_SEMITONE <= KEY_TUNING_TOP, EXCLUSIVE,
                f"{at}.cents must be a number that keeps the key's pitch from C-1 to just under a semitone above G9, got {row['cents']!r}", where=f"{at}.cents")
        keys.append({"key": key, "cents": row["cents"]})
    return {"program": given["program"], "keys": keys}


def _user_drum_set(given: Any, where: str) -> dict[str, Any]:
    given = _shape(given, ("set", "keys"), where, '{"set": 1, "keys": [{"key": 38, "source_program": 25, "source_key": 40}]}')
    require(is_whole(given["set"]) and given["set"] in USER_DRUM_SETS, EXCLUSIVE, f"{where}.set must be one of {', '.join(map(str, USER_DRUM_SETS))}, got {given['set']!r}", where=f"{where}.set")
    return {"set": given["set"], "keys": _keys(USER_DRUM_KEY, given["keys"], f"{where}.keys")}


def _drum_keys(given: Any, where: str) -> dict[str, Any]:
    kits = [kit for kit in DRUM_KEY if isinstance(given, dict) and kit in given]
    example = '{"gs_map": 1, "keys": [{"key": 46, "assign_group": 1}]}, or "xg_setup" in place of gs_map'
    require(len(kits) == 1, EXCLUSIVE, f"'{where}' takes keys and either {' or '.join(DRUM_KEY)}", where=where, hint=f"For example {example}.")
    given = _shape(given, (kits[0], "keys"), where, example)
    require_whole(given[kits[0]], 1, DRUM_KIT_NUMBERS[kits[0]], EXCLUSIVE, f"{where}.{kits[0]}", where=f"{where}.{kits[0]}",
                  hint="It is the drum map or setup the track's part plays from: its gs drum_map or xg part_mode.")
    return {kits[0]: given[kits[0]], "keys": _keys(DRUM_KEY[kits[0]], given["keys"], f"{where}.keys")}


def exclusive_entry(state: dict[str, Any], item: dict[str, Any], where: str, *, takes: tuple[str, ...], drums: bool, sent: Any) -> dict[str, Any]:
    """What a ``system_exclusive`` entry sends, checked and as it is kept: one thing of ``takes`` (``SONG_ENTRIES`` or
    ``TRACK_ENTRIES``). ``drums``: whether it is a drum track's. ``sent`` checks bytes given as ``data``; bytes that are
    a named reset message are kept by its name, so each has one form."""
    kinds = [kind for kind in _ENTRIES if kind in item]
    require(len(kinds) == 1, EXCLUSIVE, f"Each system exclusive entry takes one of: {', '.join(takes)}", where=where,
            hint=f"message is a reset by name ({', '.join(RESET_MESSAGES)}). Bytes go in data without F0 and F7, for example [65, 16, 66, 18, ...].")
    kind = kinds[0]
    at = f"{where}.{kind}"
    given = item[kind]
    require(kind in takes, EXCLUSIVE, f"{kind} is not a track's: it is the whole song's" if kind in SONG_ENTRIES else f"{kind} is a track's, not the song's", where=at,
            hint="A track's own go in its settings: {\"settings\": {\"synthesizer\": {...}}}." if kind == "synthesizer"
            else "set_song_info(system_exclusive=...) sets it." if kind in SONG_ENTRIES else "set_track(track, system_exclusive=...) sets it.")
    if kind == "message":
        require(isinstance(given, str) and given in RESET_MESSAGES, EXCLUSIVE, f"Unknown reset message {given!r}", where=at, hint=f"Use one of: {', '.join(RESET_MESSAGES)}; send other messages as 'data'.")
        return {kind: given}
    if kind == "effects":
        return {kind: _placed_effects(state, given, at)}
    if kind == "master":
        return {kind: _settings(MASTER, given, at, EXCLUSIVE, what="master settings", nulls=False)}
    if kind == "key_tuning":
        return {kind: _key_tuning(given, at)}
    if kind == "user_drum_set":
        return {kind: _user_drum_set(given, at)}
    if kind == "synthesizer":
        return {kind: _placed_synthesizer(SONG_SYNTHESIZER, given, at)}
    if kind == "settings":
        return {kind: _track_settings(given, at, drums)}
    if kind == "drum_keys":
        require(drums, EXCLUSIVE, "drum_keys sets keys of a drum kit, and this track is pitched", where=at, hint="A drum track is one whose instrument is a drum kit.")
        return {kind: _drum_keys(given, at)}
    data = sent(given, at)
    named = next((name for name, message in RESET_MESSAGES.items() if message == data), None)
    return {"message": named} if named else {"data": data}


def _null_says(path: tuple[str, ...]) -> bool:
    """Whether null is a value of its own for a field of an entry, by the names that lead to it: an effect's track (it plays
    on none), and a synthesizer setting that follows another's when nothing sets it (``_placed_synthesizer``)."""
    if path[0] == "effects":
        return len(path) == 3 and path[2] == "track"
    table = SONG_SYNTHESIZER if path[:-1] == ("synthesizer",) else PART_SYNTHESIZER if path[:-1] == ("settings", "synthesizer") else {}
    return path[-1] in table and table[path[-1]].default is None


def laid_over(held: dict[str, Any], given: dict[str, Any], path: tuple[str, ...] = ()) -> dict[str, Any]:
    """An entry's fields with those given laid over them, an object's field by field: what is not given stays, and null
    takes one away, but where it is a value (``_null_says``). An object left with nothing in it goes with its last field;
    one given empty is that. A null inside an object for what it does not hold is left for the entry's own check to refuse."""
    out = dict(held)
    for name, value in given.items():
        at = (*path, name)
        if value is None and not _null_says(at) and (name in held or not path):
            out.pop(name, None)
        elif isinstance(value, dict) and value and isinstance(held.get(name), dict):
            if inside := laid_over(held[name], value, at):
                out[name] = inside
            else:
                out.pop(name)
        else:
            out[name] = value
    return out


def shown_entry(entry: dict[str, Any], names: Mapping[int, str], sections: Mapping[str, str]) -> dict[str, Any]:
    """An entry of a positioned list as it is read: its section by name (``named_entry``) and the tracks its effects play
    on (``shown_effects``)."""
    shown = named_entry(entry, sections)
    return {**shown, "effects": shown_effects(entry["effects"], names)} if "effects" in entry else shown
