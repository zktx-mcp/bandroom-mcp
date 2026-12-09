"""Track changes shared by the studio and the MCP tools, so both make the same events."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.sounds import Sound, find_sound
from bandroom.core.gm import PROGRAMS, close_programs, find_program, gm_item_id, instrument_name
from bandroom.core.rules import prepare
from bandroom.core.state import TRACK_EXTRAS, apply_event, clone, latest_version, library_body, ordered_tracks
from bandroom.dsl.automation import DEFAULT_BEND_RANGE
from bandroom.export.mix import track_mix
from bandroom.errors import BandroomError


def resolve_program(value: int | str) -> int:
    """A General MIDI program from its number (0-127) or its name."""
    if isinstance(value, bool):
        value = str(value)
    if isinstance(value, int):
        number: int | None = value if 0 <= value <= 127 else None
    else:
        text = str(value).strip()
        number = int(text) if text.isdigit() and int(text) <= 127 else find_program(text)
    if number is None:
        near = close_programs(str(value))
        hint = "Give a General MIDI program number 0-127 or its exact name, such as 'Clarinet' or 'Electric Piano 1' (get_guide('instruments') lists them), or a sound's name from get_sounds."
        if near:
            hint = f"Did you mean: {', '.join(near)}? " + hint
        raise BandroomError("BAD_INSTRUMENT", f"Unknown General MIDI instrument {value!r}", where="instrument", hint=hint)
    return number


# What a soundfont offers: given None, the default soundfont's path and sounds; given a path inside soundfonts/,
# that soundfont's. It raises SOUNDFONT_MISSING for a path that is not one, BAD_SOUNDFONT for a file it cannot read.
Soundfonts = Callable[[str | None], tuple[str | None, list[Sound]]]

DRUM_KIT_ID = "gm.drum_kit"
_DRUM_WORDS = {"drums", "drum", "drumkit", "drum kit", "drum_kit", "percussion"}


Instrument = int | str | dict[str, Any]


def _instrument_item(
    state: dict[str, Any], instrument: Instrument, sounds: Soundfonts | None = None, soundfont: str | None = None
) -> tuple[str, dict[str, Any] | None]:
    """The library id for an instrument, and the library entry to add if the song lacks it.

    An instrument is a General MIDI program (number or name), the standard drum kit ("drums"), or a sound the
    default soundfont names: a variation of a program (kept with its bank) or another drum kit. With ``soundfont``
    (a path inside soundfonts/ other than the default one) it is that soundfont's sound of that name, or its sound
    at that General MIDI program, and the instrument keeps the soundfont's path. It may also be given by its numbers
    (``{"program", "bank", "bank_lsb", "drums"}``, see ``_numbered_item``).
    """
    if isinstance(instrument, dict):
        return _numbered_item(state, instrument, sounds, soundfont)
    if soundfont is not None and soundfont != _default_soundfont(sounds):
        if sounds is None:
            raise BandroomError("NO_SOUNDFONT", "This project has no soundfonts to choose from", where="soundfont")
        path, listed = sounds(soundfont)
        item_id, body = _soundfont_item(instrument, path or soundfont, listed)
        return _with_entry(state, item_id, body)
    if isinstance(instrument, str):
        # An instrument the song already has may be named as get_state shows it (gm.cello or gm.cello@1).
        known = instrument.strip().split("@")[0]
        if state["library"].get(known, {}).get("kind") == "instrument":
            return known, None
    found = _soundfont_sound(instrument, sounds)
    if isinstance(instrument, str) and instrument.strip().lower() in _DRUM_WORDS:
        item_id, body = DRUM_KIT_ID, {"program": 0, "drums": True}
    elif found is not None and (found.drums and found.program != 0 or not found.drums and found.bank != 0):
        item_id = "sound." + _slug(found.name)
        body = {"program": found.program, "drums": True, "name": found.name} if found.drums else {"program": found.program, "bank": found.bank, "name": found.name}
    elif found is not None and found.drums:
        item_id, body = DRUM_KIT_ID, {"program": 0, "drums": True}
    else:
        program = found.program if found is not None else resolve_program(instrument)
        item_id, body = gm_item_id(program), {"program": program}
    return _with_entry(state, item_id, body)


NUMBER_FIELDS = ("program", "bank", "bank_lsb", "drums")


def _numbered_item(
    state: dict[str, Any], numbers: dict[str, Any], sounds: Soundfonts | None, soundfont: str | None
) -> tuple[str, dict[str, Any] | None]:
    """An instrument given by its numbers: program, bank (bank select MSB, CC0), bank LSB (CC32) and whether it is a
    drum kit. Numbers at which the soundfont has a sound, with bank LSB 0, are that sound (or the General MIDI one);
    any other numbers are kept as they are, for a synthesizer that has a sound there."""
    def bad(message: str, where: str = "instrument") -> BandroomError:
        return BandroomError("BAD_INSTRUMENT", message, where=where, hint='For example {"program": 0, "bank": 121, "bank_lsb": 1}, or {"program": 25, "drums": true} for a drum kit.')

    unknown = set(numbers) - set(NUMBER_FIELDS)
    if unknown:
        raise bad(f"Unknown instrument fields: {sorted(unknown)}; an instrument by numbers takes {', '.join(NUMBER_FIELDS)}")
    whole = lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 127  # noqa: E731
    program, bank, lsb, drums = numbers.get("program"), numbers.get("bank", 0), numbers.get("bank_lsb", 0), numbers.get("drums", False)
    for field, value in (("program", program), ("bank", bank), ("bank_lsb", lsb)):
        if not whole(value):
            raise bad(f"'{field}' must be a whole number 0-127, got {value!r}", f"instrument.{field}")
    if not isinstance(drums, bool):
        raise bad("'drums' must be true or false", "instrument.drums")
    if drums and bank:
        raise bad("A drum kit is chosen by its program, not a bank", "instrument.bank")
    other = soundfont is not None and soundfont != _default_soundfont(sounds)
    path, listed = None, []
    if other:
        if sounds is None:
            raise BandroomError("NO_SOUNDFONT", "This project has no soundfonts to choose from", where="soundfont")
        path, listed = sounds(soundfont)
        path = path or soundfont
    elif sounds is not None:
        try:
            listed = sounds(None)[1]
        except BandroomError:
            listed = []
    found = None if lsb else next((s for s in listed if s.drums == drums and s.program == program and (drums or s.bank == bank)), None)
    if found is not None and other:  # that soundfont's sound
        body = {"program": program, "name": found.name, "soundfont": path, **({"drums": True} if drums else {"bank": bank} if bank else {})}
        return _with_entry(state, f"sound.{_slug((path or '').rsplit('.', 1)[0])}.{_slug(found.name)}", body)
    if not lsb and not other and (drums and program == 0 or not drums and bank == 0):  # the General MIDI sound or drum kit
        return _with_entry(state, DRUM_KIT_ID, {"program": 0, "drums": True}) if drums else _with_entry(state, gm_item_id(program), {"program": program})
    if found is not None:  # the default soundfont's variation or drum kit
        body = {"program": program, "drums": True, "name": found.name} if drums else {"program": program, "bank": bank, "name": found.name}
        return _with_entry(state, "sound." + _slug(found.name), body)
    body: dict[str, Any] = {"program": program}
    parts = ["drums" if drums else "", f"program_{program}", f"bank_{bank}" if bank else "", f"bank_lsb_{lsb}" if lsb else ""]
    if bank:
        body["bank"] = bank
    if lsb:
        body["bank_lsb"] = lsb
    if drums:
        body["drums"] = True
    prefix = "sound."
    if other:
        body["soundfont"] = path
        prefix += _slug((path or "").rsplit(".", 1)[0]) + "."
    return _with_entry(state, prefix + "_".join(part for part in parts if part), body)


def _with_entry(state: dict[str, Any], item_id: str, body: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    if latest_version(state, item_id) is not None and library_body(state, item_id) == body:
        return item_id, None
    return item_id, {"item_id": item_id, "kind": "instrument", "body": body}


def _slug(text: str) -> str:
    return "_".join(part for part in "".join(ch if ch.isalnum() else "_" for ch in text.lower()).split("_") if part)


def _default_soundfont(sounds: Soundfonts | None) -> str | None:
    if sounds is None:
        return None
    try:
        return sounds(None)[0]
    except BandroomError:
        return None


def _soundfont_item(instrument: int | str, soundfont: str, listed: list[Sound]) -> tuple[str, dict[str, Any]]:
    """A sound of a soundfont other than the default one: by its exact name, or at a General MIDI program (bank 0
    first), or its standard drum kit for "drums"."""
    text = str(instrument).strip()
    found = None
    if isinstance(instrument, str) and not text.isdigit() and text.lower() not in _DRUM_WORDS:
        found = find_sound(listed, text, drums=False) or find_sound(listed, text, drums=True)
    if found is None and text.lower() in _DRUM_WORDS:
        found = next((s for s in listed if s.drums and s.program == 0), None) or next((s for s in listed if s.drums), None)
    elif found is None:
        try:
            program = resolve_program(instrument)
        except BandroomError as exc:
            raise BandroomError(
                "BAD_INSTRUMENT", f"{soundfont} has no sound named {text!r}", where="instrument",
                hint=f"get_sounds(soundfont={soundfont!r}, search=...) lists its sounds; a General MIDI name or number picks its sound at that program.",
            ) from exc
        found = next((s for s in listed if not s.drums and s.program == program), None)  # listed in bank order: bank 0 first
    if found is None:
        raise BandroomError(
            "BAD_INSTRUMENT", f"{soundfont} has no sound for {text!r}", where="instrument",
            hint=f"get_sounds(soundfont={soundfont!r}) lists what it has.",
        )
    body: dict[str, Any] = {"program": found.program, "name": found.name, "soundfont": soundfont}
    if found.drums:
        body["drums"] = True
    elif found.bank:
        body["bank"] = found.bank
    return f"sound.{_slug(soundfont.rsplit('.', 1)[0])}.{_slug(found.name)}", body


def _soundfont_sound(instrument: int | str, sounds: Soundfonts | None) -> Sound | None:
    """A sound the default soundfont names exactly, when the name is not a General MIDI one (those come first).

    ``sounds`` reads the soundfont's list; it is only called for such a name.
    """
    if sounds is None or not isinstance(instrument, str) or find_program(instrument) is not None or instrument.strip().isdigit():
        return None
    if instrument.strip().lower() in _DRUM_WORDS:
        return None
    try:
        listed = sounds(None)[1]
    except BandroomError:  # an unreadable soundfont offers nothing beyond General MIDI
        return None
    return find_sound(listed, instrument, drums=False) or find_sound(listed, instrument, drums=True)


def _record(store: EventStore, author: str, library: dict[str, Any] | list[dict[str, Any]] | None, type_: str, payload: dict[str, Any]) -> int:
    """Check the library entries and the change together on a copy, then record them all. Nothing is left behind if any is refused."""
    entries = [] if library is None else [library] if isinstance(library, dict) else library
    trial = clone(store.state)
    for entry in entries:
        _, normalized = prepare(trial, author, "library_added", entry)
        apply_event(trial, trial["revision"] + 1, author, "library_added", normalized)
    prepare(trial, author, type_, payload)
    for entry in entries:
        store.append(author, "library_added", entry)
    return store.append(author, type_, payload).revision


def describe_track(state: dict[str, Any], track: str) -> dict[str, Any]:
    """A track as the tools report it: its instrument and the mix it actually plays with."""
    current = state["tracks"][track]
    body = library_body(state, current["instrument"])
    mix = track_mix(body, current.get("mix"))
    return {
        "track": track,
        "instrument": current["instrument"],
        "instrument_name": instrument_name(body),
        **({"soundfont": body["soundfont"]} if body.get("soundfont") else {}),
        "drums": bool(body.get("drums", False)),
        "owner": current["owner"],
        "style": current["style"],
        "mix": {"volume": mix.volume, "pan": mix.pan, "reverb": mix.reverb, "chorus": mix.chorus or 0},
        "own_mix": sorted(current.get("mix", {})),
        **{field: body[field] for field in ("bank", "bank_lsb") if body.get(field)},
        "bend_range": current.get("bend_range", DEFAULT_BEND_RANGE),
        **{field: current[field] for field in TRACK_EXTRAS if field in current},
    }


def create_track(
    store: EventStore,
    author: str,
    track: str,
    instrument: Instrument,
    style: str = "",
    *,
    mix: dict[str, Any] | None = None,
    bend_range: int | None = None,
    fine_tuning: float | None = None,
    coarse_tuning: float | None = None,
    modulation_depth_range: float | None = None,
    soundfont: str | None = None,
    sounds: Soundfonts | None = None,
) -> dict[str, Any]:
    """Add a track playing a General MIDI instrument (number or name), the drum kit ("drums"), a soundfont's sound, or
    an instrument given by its numbers."""
    item_id, library = _instrument_item(store.state, instrument, sounds, soundfont)
    payload: dict[str, Any] = {"track": track, "instrument": item_id, "style": style}
    if mix is not None:
        payload["mix"] = mix
    for field, value in (("bend_range", bend_range), ("fine_tuning", fine_tuning), ("coarse_tuning", coarse_tuning), ("modulation_depth_range", modulation_depth_range)):
        if value is not None:
            payload[field] = value
    revision = _record(store, author, library, "track_created", payload)
    return {"revision": revision, **describe_track(store.state, track)}


def set_track(
    store: EventStore,
    author: str,
    track: str,
    *,
    instrument: Instrument | None = None,
    style: str | None = None,
    mix: dict[str, Any] | None = None,
    bend_range: int | None = None,
    fine_tuning: float | None = None,
    coarse_tuning: float | None = None,
    modulation_depth_range: float | None = None,
    new_name: str | None = None,
    owner: str | None = None,
    instrument_changes: list[dict[str, Any]] | None = None,
    mode_messages: list[dict[str, Any]] | None = None,
    program_name: str | None = None,
    device_name: str | None = None,
    texts: list[dict[str, Any]] | None = None,
    reset: list[str] | None = None,
    soundfont: str | None = None,
    sounds: Soundfonts | None = None,
) -> dict[str, Any]:
    """Change a track's instrument (a General MIDI program, a soundfont sound or numbers), where it changes instrument
    during the song, its style, mix settings, bend range, tuning, mode messages, meta events or name, or its owner
    (the person only).

    An instrument the song's library does not have yet is added first, as the studio
    does when the person picks an instrument.
    """
    payload: dict[str, Any] = {"track": track}
    library: list[dict[str, Any]] = []
    if soundfont is not None and instrument is None:
        raise BandroomError("BAD_ARGUMENT", "'soundfont' says where the instrument comes from; give the instrument too", where="soundfont")
    if instrument is not None:
        payload["instrument"], entry = _instrument_item(store.state, instrument, sounds, soundfont)
        library += [entry] if entry else []
    if instrument_changes is not None:
        resolved = []
        for i, change in enumerate(instrument_changes):
            if isinstance(change, dict) and isinstance(change.get("instrument"), (str, int, dict)):
                change = dict(change)
                font = change.pop("soundfont", None)
                try:
                    item_id, entry = _instrument_item(store.state, change["instrument"], sounds, font)
                except BandroomError as exc:
                    raise BandroomError(exc.code, exc.message, where=f"instrument_changes[{i}].{exc.where or 'instrument'}", hint=exc.hint) from exc
                if entry and all(e["item_id"] != entry["item_id"] for e in library):
                    library.append(entry)
                change["instrument"] = item_id
            resolved.append(change)
        payload["instrument_changes"] = resolved
    if style is not None:
        payload["style"] = style
    for field, value in (
        ("program_name", program_name), ("device_name", device_name), ("texts", texts), ("reset", reset), ("mode_messages", mode_messages),
        ("fine_tuning", fine_tuning), ("coarse_tuning", coarse_tuning), ("modulation_depth_range", modulation_depth_range),
    ):  # fmt: skip
        if value is not None:
            payload[field] = value
    if mix is not None:
        payload["mix"] = mix
    if bend_range is not None:
        payload["bend_range"] = bend_range
    if new_name is not None:
        payload["new_name"] = new_name
    if owner is not None:
        payload["owner"] = owner
    revision = _record(store, author, library, "track_updated", payload)
    return {"revision": revision, **describe_track(store.state, payload.get("new_name", track))}


def delete_track(store: EventStore, author: str, track: str) -> dict[str, Any]:
    """Remove a track and its clips. A revert brings them back."""
    appended = store.append(author, "track_deleted", {"track": track})
    return {"revision": appended.revision, "deleted": track, "tracks": [name for name, _ in ordered_tracks(store.state)]}


__all__ = ["PROGRAMS", "create_track", "delete_track", "describe_track", "resolve_program", "set_track"]
