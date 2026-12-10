"""Track changes shared by the studio and the MCP tools, so both make the same events."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.sounds import Sound, find_sound
from bandroom.core.gm import close_programs, find_program, gm_item_id
from bandroom.core.rules import check_patch
from bandroom.core.state import latest_version, library_body, ordered_tracks, split_ref
from bandroom.core.views import describe_track, not_played_answer
from bandroom.errors import BandroomError
from bandroom.jsonutil import is_whole


def resolve_program(value: int | str) -> int:
    """A General MIDI program from its number (0-127) or its name."""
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
Soundfonts = Callable[[str | None], tuple[str, list[Sound]]]

DRUM_KIT_ID = "gm.drum_kit"
_DRUM_WORDS = {"drums", "drum", "drumkit", "drum kit", "drum_kit", "percussion"}
_NUMBERS_HINT = 'For example {"program": 0, "bank": 121, "bank_lsb": 1}, or {"program": 25, "drums": true} for a drum kit.'


Instrument = int | str | dict[str, Any]


def _instrument_item(
    state: dict[str, Any], instrument: Instrument, sounds: Soundfonts | None = None, soundfont: str | None = None
) -> tuple[str, dict[str, Any] | None]:
    """The library id for an instrument, and the library entry to add if the song lacks it.

    An instrument is a General MIDI program (number or name), the standard drum kit ("drums"), or a sound the
    default soundfont names: a variation of a program (kept with its bank) or another drum kit. With ``soundfont``
    (a path inside soundfonts/ other than the default one) it is that soundfont's sound of that name, or its sound
    at that General MIDI program, and the instrument keeps the soundfont's path. It may also be given by its numbers:
    ``{"program", "bank", "bank_lsb", "drums"}``; numbers at which the soundfont has a sound, with bank LSB 0, are
    that sound, and any other numbers are kept as they are, for a synthesizer that has a sound there.
    """
    if not (is_whole(instrument) or isinstance(instrument, (str, dict))):
        raise BandroomError(
            "BAD_INSTRUMENT",
            f"An instrument is a name, a program number or an object of numbers, got {instrument!r}",
            where="instrument",
            hint="For example 'Flute', 73, or " + _NUMBERS_HINT.removeprefix("For example "),
        )
    other = soundfont if soundfont is not None and soundfont != _default_soundfont(sounds) else None
    if isinstance(instrument, str) and other is None:
        # An instrument the song already has may be named as get_state shows it (gm.cello or gm.cello@1); the write
        # rules pin the reference or refuse a version the library does not have.
        ref = instrument.strip()
        if state["library"].get(split_ref(ref)[0], {}).get("kind") == "instrument":
            return ref, None
    listed = _listed(sounds, other)
    if isinstance(instrument, dict):
        numbers = _numbers(instrument)
        found = None if numbers["bank_lsb"] else next(
            (s for s in listed if s.drums == numbers["drums"] and s.program == numbers["program"] and (s.drums or s.bank == numbers["bank"])), None
        )
    elif other is None:
        numbers, found = _by_name(instrument, listed)
    else:
        numbers, found = None, _by_name_in(instrument, other, listed)
    if found is not None:
        item_id, body = _library_item(found.program, bank=found.bank, drums=found.drums, name=found.name, soundfont=other)
    else:
        assert numbers is not None
        item_id, body = _library_item(numbers["program"], bank=numbers["bank"], bank_lsb=numbers["bank_lsb"], drums=numbers["drums"], soundfont=other)
    if latest_version(state, item_id) is not None and library_body(state, item_id) == body:
        return item_id, None
    return item_id, {"item_id": item_id, "kind": "instrument", "body": body}


def _library_item(
    program: int, *, bank: int = 0, bank_lsb: int = 0, drums: bool = False, name: str | None = None, soundfont: str | None = None
) -> tuple[str, dict[str, Any]]:
    """The library id and body of a sound: the General MIDI program or drum kit when the numbers are those, from the
    default soundfont; otherwise a sound named by its soundfont, or by its numbers."""
    if soundfont is None and not bank_lsb and (drums and program == 0 or not drums and bank == 0):
        return (DRUM_KIT_ID, {"program": 0, "drums": True}) if drums else (gm_item_id(program), {"program": program})
    body: dict[str, Any] = {"program": program}
    if name is not None:
        body["name"] = name
    if drums:
        body["drums"] = True
    elif bank:
        body["bank"] = bank
    if bank_lsb:
        body["bank_lsb"] = bank_lsb
    if soundfont is not None:
        body["soundfont"] = soundfont
    numbers = ["drums" if drums else "", f"program_{program}", f"bank_{bank}" if bank and not drums else "", f"bank_lsb_{bank_lsb}" if bank_lsb else ""]
    own = _slug(name) if name is not None else "_".join(part for part in numbers if part)
    return "sound." + (_slug(soundfont.rsplit(".", 1)[0]) + "." if soundfont is not None else "") + own, body


def _numbers(patch: dict[str, Any]) -> dict[str, Any]:
    """An instrument given by its numbers: program, bank (bank select MSB, CC0), bank LSB (CC32) and whether it is a drum kit."""
    unknown = set(patch) - set(PATCH_FIELDS)
    if unknown:
        raise BandroomError(
            "BAD_INSTRUMENT", f"Unknown instrument fields: {sorted(unknown)}; an instrument by numbers takes {', '.join(PATCH_FIELDS)}", where="instrument", hint=_NUMBERS_HINT
        )
    check_patch(patch, code="BAD_INSTRUMENT", where="instrument", hint=_NUMBERS_HINT)
    return {"program": patch["program"], "bank": patch.get("bank", 0), "bank_lsb": patch.get("bank_lsb", 0), "drums": patch.get("drums", False)}


def _by_name(instrument: int | str, listed: list[Sound]) -> tuple[dict[str, Any] | None, Sound | None]:
    """An instrument by its name or number in the default soundfont: a General MIDI program (names first), the
    standard drum kit, or a sound the soundfont names."""
    text = str(instrument).strip()
    if text.lower() in _DRUM_WORDS:
        return {"program": 0, "bank": 0, "bank_lsb": 0, "drums": True}, None
    found = None
    if isinstance(instrument, str) and find_program(text) is None and not text.isdigit():
        found = find_sound(listed, text, drums=False) or find_sound(listed, text, drums=True)
    if found is not None:
        return None, found
    return {"program": resolve_program(instrument), "bank": 0, "bank_lsb": 0, "drums": False}, None


def _by_name_in(instrument: int | str, soundfont: str, listed: list[Sound]) -> Sound:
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
    return found


PATCH_FIELDS = ("program", "bank", "bank_lsb", "drums")


def _listed(sounds: Soundfonts | None, other: str | None) -> list[Sound]:
    """The sounds of that soundfont, or of the default one when None (an unreadable default offers nothing beyond General MIDI)."""
    if other is not None:
        if sounds is None:
            raise BandroomError("NO_SOUNDFONT", "This project has no soundfonts to choose from", where="soundfont")
        return sounds(other)[1]
    if sounds is None:
        return []
    try:
        return sounds(None)[1]
    except BandroomError:
        return []


def _slug(text: str) -> str:
    return "_".join(part for part in "".join(ch if ch.isalnum() else "_" for ch in text.lower()).split("_") if part)


def _default_soundfont(sounds: Soundfonts | None) -> str | None:
    if sounds is None:
        return None
    try:
        return sounds(None)[0]
    except BandroomError:
        return None


def create_track(
    store: EventStore,
    author: str,
    track: str,
    instrument: Instrument,
    style: str = "",
    *,
    mix: dict[str, Any] | None = None,
    bend_range: int | float | None = None,
    fine_tuning: int | float | None = None,
    coarse_tuning: int | float | None = None,
    modulation_depth_range: int | float | None = None,
    gs: dict[str, Any] | None = None,
    soundfont: str | None = None,
    sounds: Soundfonts | None = None,
) -> dict[str, Any]:
    """Add a track playing a General MIDI instrument (number or name), the drum kit ("drums"), a soundfont's sound, or
    an instrument given by its numbers."""
    item_id, library = _instrument_item(store.state, instrument, sounds, soundfont)
    payload: dict[str, Any] = {"track": track, "instrument": item_id, "style": style}
    if mix is not None:
        payload["mix"] = mix
    for field, value in (
        ("bend_range", bend_range), ("fine_tuning", fine_tuning), ("coarse_tuning", coarse_tuning), ("modulation_depth_range", modulation_depth_range), ("gs", gs),
    ):  # fmt: skip
        if value is not None:
            payload[field] = value
    if library is not None:
        payload["library"] = [library]
    appended = store.append(author, "track_created", payload)
    return {"revision": appended.revision, **describe_track(appended.after, appended.payload["track"])}


def set_track(
    store: EventStore,
    author: str,
    track: str,
    *,
    instrument: Instrument | None = None,
    style: str | None = None,
    mix: dict[str, Any] | None = None,
    bend_range: int | float | None = None,
    fine_tuning: int | float | None = None,
    coarse_tuning: int | float | None = None,
    modulation_depth_range: int | float | None = None,
    gs: dict[str, Any] | None = None,
    new_name: str | None = None,
    owner: str | None = None,
    instrument_changes: list[dict[str, Any]] | None = None,
    mode_messages: list[dict[str, Any]] | None = None,
    program_name: str | None = None,
    device_name: str | None = None,
    texts: list[dict[str, Any]] | None = None,
    system_exclusive: list[dict[str, Any]] | None = None,
    sequencer_specific: list[dict[str, Any]] | None = None,
    unset: list[str] | None = None,
    soundfont: str | None = None,
    sounds: Soundfonts | None = None,
) -> dict[str, Any]:
    """Change a track's instrument (a General MIDI program, a soundfont sound or numbers), where it changes instrument
    during the song, its style, mix settings, bend range, tuning, GS part settings, mode messages, system exclusive and
    meta events or name, or its owner
    (the person only).

    An instrument the song's library does not have yet is added to it with the change, in the same event, as when
    the person picks an instrument in the studio.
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
            if isinstance(change, dict) and "instrument" in change:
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
        ("program_name", program_name), ("device_name", device_name), ("texts", texts), ("unset", unset), ("mode_messages", mode_messages),
        ("fine_tuning", fine_tuning), ("coarse_tuning", coarse_tuning), ("modulation_depth_range", modulation_depth_range), ("gs", gs),
        ("system_exclusive", system_exclusive), ("sequencer_specific", sequencer_specific),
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
    if library:
        payload["library"] = library
    appended = store.append(author, "track_updated", payload)
    # the track as the change left it, and what the song keeps on its bars without playing it
    return {"revision": appended.revision, **describe_track(appended.after, appended.payload.get("new_name", appended.payload["track"])), **not_played_answer(appended.after)}


def delete_track(store: EventStore, author: str, track: str) -> dict[str, Any]:
    """Remove a track and its clips. A revert brings them back."""
    appended = store.append(author, "track_deleted", {"track": track})
    return {"revision": appended.revision, "deleted": appended.payload["track"], "tracks": [name for name, _ in ordered_tracks(appended.after)]}

