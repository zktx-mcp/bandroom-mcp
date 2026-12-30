"""Track changes shared by the studio and the MCP tools, so both make the same events."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.sounds import Sound, find_sound
from bandroom.core.gm import close_programs, find_program, gm_item_id, slug
from bandroom.core.inputs import track_named, track_of
from bandroom.core.rules import check_patch
from bandroom.core.state import (
    MIX_SET, PATCH_FIELDS, TRACK_CREATED, TRACK_DELETED, TRACK_UPDATED, VOCAL, body_drums, is_vocal, patch_numbers, split_ref, written_patch,
)
from bandroom.core.answers import write_answer
from bandroom.core.tool_input import refuse_unknown, supplied
from bandroom.errors import BandroomError
from bandroom.jsonutil import decimal_whole, is_whole
from bandroom.midi.numbers import DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_BYTES


@dataclass(frozen=True)
class InstrumentText:
    """An instrument a call gives by name or number, read once; every lookup takes its forms from here.

    ``text`` is what was given, without white space at either end; ``number`` the whole number it is (given as a
    number, or as decimal digits: ``decimal_whole``); ``drum_word`` whether it is a word for the drum kit; ``program`` the General MIDI program it
    names, by its number 0-127 or by its exact name (case and punctuation aside)."""

    given: int | str
    text: str
    number: int | None
    drum_word: bool
    program: int | None


def instrument_text(instrument: int | str) -> InstrumentText:
    """The one reading of an instrument given by name or number."""
    text = str(instrument).strip()
    number = instrument if isinstance(instrument, int) else decimal_whole(text)
    program = (number if number in DATA_BYTES else None) if number is not None else find_program(text)
    return InstrumentText(instrument, text, number, text.lower() in _DRUM_WORDS, program)


def _program(given: InstrumentText) -> int:
    """The General MIDI program an instrument names, or BAD_INSTRUMENT with the names near it."""
    if given.program is None:
        near = close_programs(given.text)
        hint = f"Give a General MIDI program number {DATA_BYTE_MIN}-{DATA_BYTE_MAX} or its exact name, such as 'Clarinet' or 'Electric Piano 1' (get_guide('instruments') lists them), or a sound's name from get_sounds."
        if near:
            hint = f"Did you mean: {', '.join(near)}? " + hint
        raise BandroomError("BAD_INSTRUMENT", f"Unknown General MIDI instrument {given.given!r}", where="instrument", hint=hint)
    return given.program


# What a soundfont offers: given None, the default soundfont's path, sounds and content (SHA-256); given a path inside
# Resources/, that soundfont's. It raises NO_SOUNDFONT when there is no default, SOUNDFONT_MISSING for a path that is
# not one (also one gone since the folder was seen), SOUNDFONT_CHANGED for a file that changed while it was read, and
# BAD_SOUNDFONT for a file that is not a soundfont or cannot be read on this computer.
Soundfonts = Callable[[str | None], tuple[str, list[Sound], str]]

DRUM_KIT_ID = "gm.drum_kit"
_DRUM_WORDS = {"drums", "drum", "drumkit", "drum kit", "drum_kit", "percussion"}
_NUMBERS_HINT = 'For example {"program": 0, "bank": 121, "bank_lsb": 1}, or {"program": 25, "drums": true} for a drum kit.'


Instrument = int | str | dict[str, Any]


def _instrument_item(
    state: dict[str, Any], instrument: Instrument, sounds: Soundfonts | None = None, soundfont: str | None = None,
    offered: str | None = None,
) -> str | dict[str, Any]:
    """An instrument as the write rules take it: a reference to one the song's library has, as given, or the library
    id and body of the sound, which the rules pin to the version of that id with that body, adding one when there is
    none (``rules._with_library``).

    An instrument is a General MIDI program (number or name), the standard drum kit ("drums"), or a sound the
    default soundfont names: a variation of a program (kept with its bank) or another drum kit. With ``soundfont``
    (a path inside Resources/ other than the default one) it is that soundfont's sound of that name, or its sound
    at that General MIDI program, and the instrument keeps the soundfont's path. It may also be given by its numbers:
    ``{"program", "bank", "bank_lsb", "drums"}``; numbers at which the soundfont has a sound, with bank LSB 0, are
    that sound, and any other numbers are kept as they are, for a synthesizer that has a sound there.

    A new choice keeps the soundfont it is played from (``resource``: its path and SHA-256), the default one too, so
    the song plays that one whatever the folder holds later (``engine.performance``). A choice made while no soundfont
    could be read keeps none: it is written and exported, and plays nothing until it is chosen again. With
    ``offered`` (the content the person's list of sounds was read from), a choice whose soundfont is another content now
    is refused (SOUNDFONT_CHANGED), never taken from the file there now.
    """
    if not (is_whole(instrument) or isinstance(instrument, (str, dict))):
        raise BandroomError(
            "BAD_INSTRUMENT",
            f"An instrument is a name, a program number or an object of numbers, got {instrument!r}",
            where="instrument",
            hint="For example 'Flute', 73, or " + _NUMBERS_HINT.removeprefix("For example "),
        )
    if soundfont is not None and not isinstance(soundfont, str):  # compared and looked up as a path below
        raise BandroomError("BAD_ARGUMENT", f"A soundfont is a path inside Resources/, got {soundfont!r}", where="soundfont",
                            hint="get_sounds() lists the project's soundfonts by path, such as 'piano/Grand.sf2'.")
    default, listed, lost, played = _default_sounds(sounds)
    other = soundfont if soundfont is not None and soundfont != default else None
    if other is not None:
        # the soundfont named is read first: one that is not there is what the call is told, whatever the instrument
        listed, played = _other_sounds(sounds, other)
        lost = None
    if offered is not None and played != offered:
        raise BandroomError(
            "SOUNDFONT_CHANGED", f"Resources/{other or default or ''} is not the file the sound was offered from: it changed since the list was read",
            where="soundfont", hint="Nothing was changed. Open the list of sounds again: it shows the sounds of the file there now.",
        )
    given = None if isinstance(instrument, dict) else instrument_text(instrument)
    if isinstance(instrument, str) and other is None:
        # An instrument the song already has may be named as get_state shows it (gm.cello or gm.cello@1); the write
        # rules pin the reference or refuse a version the library does not have.
        assert given is not None
        if state["library"].get(split_ref(given.text)[0], {}).get("kind") == "instrument":
            return given.text
    if isinstance(instrument, dict):
        numbers = _numbers(instrument)
        # numbers stand as given when the soundfont has no sound there, also when its list could not be read; so do a
        # drum kit's with a bank, which a soundfont's own numbers for its kits do not have
        found = None if numbers["bank_lsb"] or numbers["drums"] and numbers["bank"] else next((s for s in listed if all(numbers[k] == v for k, v in s.numbers.items())), None)
    elif other is None:
        assert given is not None
        numbers, found = _by_name(given, listed, lost)
    else:
        assert given is not None
        numbers, found = None, _by_name_in(given, other, listed)
    if found is not None:
        item_id, body = _library_item(found.program, bank=0 if found.drums else found.bank, drums=found.drums, name=found.name, soundfont=other)
    else:
        assert numbers is not None
        item_id, body = _library_item(numbers["program"], bank=numbers["bank"], bank_lsb=numbers["bank_lsb"], drums=numbers["drums"], soundfont=other)
    if played is not None:  # the soundfont it is played from, as it was read for this choice
        body["resource"] = {"soundfont": other or default, "sha256": played}
    return {"item_id": item_id, "body": body}


def _library_item(
    program: int, *, bank: int = 0, bank_lsb: int = 0, drums: bool = False, name: str | None = None, soundfont: str | None = None
) -> tuple[str, dict[str, Any]]:
    """The library id and body of a sound: the General MIDI program or drum kit when the numbers are those, from the
    default soundfont; otherwise a sound named by its soundfont, or by its numbers. ``bank`` is the bank select sent
    (CC0): where a soundfont keeps its kits (``DRUM_BANK``) is no such number, so a listed kit has none."""
    if soundfont is None and not bank_lsb and not bank and (program == 0 or not drums):
        return (DRUM_KIT_ID, {"program": 0, "drums": True}) if drums else (gm_item_id(program), {"program": program})
    body: dict[str, Any] = {"program": program}
    if name is not None:
        body["name"] = name
    if drums:
        body["drums"] = True
    if bank:
        body["bank"] = bank
    if bank_lsb:
        body["bank_lsb"] = bank_lsb
    if soundfont is not None:
        body["soundfont"] = soundfont
    numbers = ["drums" if drums else "", f"program_{program}", f"bank_{bank}" if bank else "", f"bank_lsb_{bank_lsb}" if bank_lsb else ""]
    # each part of the id spelled as every id the song makes is (``slug``); a name with nothing left is the numbers
    own = (slug(name) if name is not None else "") or "_".join(part for part in numbers if part)
    path = slug(soundfont.rsplit(".", 1)[0]) if soundfont is not None else ""
    return "sound." + (path + "." if path else "") + own, body


def _numbers(patch: dict[str, Any]) -> dict[str, Any]:
    """An instrument given by its numbers: program, bank (bank select MSB, CC0), bank LSB (CC32) and whether it is a drum kit."""
    refuse_unknown(patch, PATCH_FIELDS, "BAD_INSTRUMENT", "instrument fields", where="instrument", hint=_NUMBERS_HINT,
                   takes=f"; an instrument by numbers takes {', '.join(PATCH_FIELDS)}")
    check_patch(patch, code="BAD_INSTRUMENT", where="instrument", hint=_NUMBERS_HINT)
    return {**patch_numbers(written_patch(patch)), "drums": body_drums(patch)}


def _named_sound(listed: list[Sound], given: InstrumentText) -> Sound | None:
    """The sound a soundfont lists under the given name (``find_sound``); none for a number."""
    return None if given.number is not None else find_sound(listed, given.text)


def _by_name(given: InstrumentText, listed: list[Sound], lost: BandroomError | None) -> tuple[dict[str, Any] | None, Sound | None]:
    """An instrument by its name or number in the default soundfont: a General MIDI program (names first), the
    standard drum kit, or a sound the soundfont names. Only a name that is neither needs the soundfont's sounds: when
    they were ``lost`` (``_default_sounds``), it is refused with why."""
    if given.drum_word:
        return {"program": 0, "bank": 0, "bank_lsb": 0, "drums": True}, None
    found = None
    if given.program is None and given.number is None:
        if lost is not None:
            raise lost
        found = _named_sound(listed, given)
    if found is not None:
        return None, found
    return {"program": _program(given), "bank": 0, "bank_lsb": 0, "drums": False}, None


def _by_name_in(given: InstrumentText, soundfont: str, listed: list[Sound]) -> Sound:
    """A sound of a soundfont other than the default one: by its exact name, or at a General MIDI program (bank 0
    first), or its standard drum kit for "drums"."""
    found = None if given.drum_word else _named_sound(listed, given)
    if found is None and given.drum_word:
        found = next((s for s in listed if s.drums and s.program == 0), None) or next((s for s in listed if s.drums), None)
    elif found is None:
        if given.program is None:
            raise BandroomError(
                "BAD_INSTRUMENT", f"{soundfont} has no sound named {given.text!r}", where="instrument",
                hint=f"get_sounds(soundfont={soundfont!r}, search=...) lists its sounds; a General MIDI name or number picks its sound at that program.",
            )
        found = next((s for s in listed if not s.drums and s.program == given.program), None)  # listed in bank order: bank 0 first
    if found is None:
        raise BandroomError(
            "BAD_INSTRUMENT", f"{soundfont} has no sound for {given.text!r}", where="instrument",
            hint=f"get_sounds(soundfont={soundfont!r}) lists what it has.",
        )
    return found


def _other_sounds(sounds: Soundfonts | None, other: str) -> tuple[list[Sound], str]:
    """The sounds of a soundfont other than the default one, and its content."""
    if sounds is None:
        raise BandroomError("NO_SOUNDFONT", "This project has no soundfonts to choose from", where="soundfont")
    _, listed, played = sounds(other)
    return listed, played


# Why the default soundfont offers nothing beyond General MIDI: there is none.
_NO_DEFAULT_SOUNDS = frozenset({"NO_SOUNDFONT"})


def _default_sounds(sounds: Soundfonts | None) -> tuple[str | None, list[Sound], BandroomError | None, str | None]:
    """The default soundfont's path, its sounds and its content, from one read, and why they could not be read. With
    no default, the path is none and it offers nothing beyond General MIDI. A default there whose sounds could not be
    read (not a soundfont, not readable on this computer, moved, deleted or changed after the folder was seen) is handed
    back with why, not taken for an empty list: a name only the default could give is refused with it (``_by_name``);
    what needs nothing of the default (a General MIDI program or the standard drum kit, an instrument by its numbers,
    one the song has, another soundfont's sound) is decided without it, and keeps no soundfont."""
    if sounds is None:
        return None, [], None, None
    try:
        name, listed, played = sounds(None)
    except BandroomError as exc:
        return None, [], None if exc.code in _NO_DEFAULT_SOUNDS else exc, None
    return name, listed, None, played


def _require_instrument_of(soundfont: str | None, instrument: Instrument | None) -> None:
    """A track's ``soundfont`` says where its instrument comes from: given without the instrument, a creation or a change
    would drop it, so it is refused."""
    if soundfont is not None and instrument is None:
        raise BandroomError("BAD_ARGUMENT", "'soundfont' says where the instrument comes from; give the instrument too", where="soundfont")


def create_track(
    store: EventStore,
    author: str,
    track: str,
    instrument: Instrument | None = None,
    style: str = "",
    *,
    kind: str | None = None,
    port: int | None = None,
    channel: int | None = None,
    setup_channels: list[dict[str, Any]] | None = None,
    instrument_at_start: bool | None = None,
    mix: dict[str, Any] | None = None,
    bend_range: int | float | None = None,
    fine_tuning: int | float | None = None,
    coarse_tuning: int | float | None = None,
    modulation_depth_range: int | float | None = None,
    gs: dict[str, Any] | None = None,
    xg: dict[str, Any] | None = None,
    synthesizer: dict[str, Any] | None = None,
    program_name: str | None = None,
    device_name: str | None = None,
    midi_instrument_name: str | None = None,
    file_author: str | None = None,
    track_end: dict[str, Any] | None = None,
    soundfont: str | None = None,
    voice: str | None = None,
    voice_color: str | None = None,
    vocoder: str | None = None,
    pronunciation: dict[str, dict[str, str]] | None = None,
    lexicons: dict[str, str] | None = None,
    sounds: Soundfonts | None = None,
) -> dict[str, Any]:
    """Add a track: an instrument track playing a General MIDI instrument (number or name), the drum kit ("drums"), a
    soundfont's sound, or an instrument given by its numbers, on the port and channel given or the first free one
    (``core.destinations``); or (``kind`` VOCAL) a vocal track, empty or with what sings it and its mix. What only the
    other kind has is the rules' to refuse, as given, as on a change (``set_track``)."""
    _require_instrument_of(soundfont, instrument)
    given = supplied({
        "kind": kind, "port": port, "channel": channel, "setup_channels": setup_channels, "instrument_at_start": instrument_at_start, "style": style or None, "mix": mix, "bend_range": bend_range, "fine_tuning": fine_tuning, "coarse_tuning": coarse_tuning,
        "modulation_depth_range": modulation_depth_range, "gs": gs, "xg": xg, "synthesizer": synthesizer,
        "program_name": program_name, "device_name": device_name, "midi_instrument_name": midi_instrument_name, "file_author": file_author, "track_end": track_end,
        "voice": voice, "voice_color": voice_color, "vocoder": vocoder, "pronunciation": pronunciation, "lexicons": lexicons,
    })
    if kind == VOCAL:
        return write_answer(store.append(author, TRACK_CREATED, {"track": track, **supplied({"instrument": instrument}), **given}))
    if instrument is None:
        raise BandroomError("BAD_ARGUMENT", "An instrument track needs its instrument", where="instrument",
                            hint="Give the instrument it plays, or kind='vocal' for a vocal track.")

    def decide(state: dict[str, Any]) -> dict[str, Any]:
        # the instrument is read against the library as the write finds it; the rules pin its version
        return {"track": track, "instrument": _instrument_item(state, instrument, sounds, soundfont), "style": style, **given}

    return write_answer(store.append(author, TRACK_CREATED, decide))


def set_track(
    store: EventStore,
    author: str,
    track: str | None = None,
    *,
    track_id: int | None = None,
    instrument: Instrument | None = None,
    port: int | None = None,
    channel: int | None = None,
    setup_channels: list[dict[str, Any]] | None = None,
    instrument_at_start: bool | None = None,
    style: str | None = None,
    mix: dict[str, Any] | None = None,
    bend_range: int | float | None = None,
    fine_tuning: int | float | None = None,
    coarse_tuning: int | float | None = None,
    modulation_depth_range: int | float | None = None,
    gs: dict[str, Any] | None = None,
    xg: dict[str, Any] | None = None,
    synthesizer: dict[str, Any] | None = None,
    new_name: str | None = None,
    owner: str | None = None,
    instrument_changes: list[dict[str, Any]] | None = None,
    mode_messages: list[dict[str, Any]] | None = None,
    channel_messages: list[dict[str, Any]] | None = None,
    program_name: str | None = None,
    device_name: str | None = None,
    midi_instrument_name: str | None = None,
    file_author: str | None = None,
    track_end: dict[str, Any] | None = None,
    texts: list[dict[str, Any]] | None = None,
    system_exclusive: list[dict[str, Any]] | None = None,
    sequencer_specific: list[dict[str, Any]] | None = None,
    channel_prefixes: list[dict[str, Any]] | None = None,
    unset: list[str] | None = None,
    soundfont: str | None = None,
    voice: str | None = None,
    voice_color: str | None = None,
    vocoder: str | None = None,
    pronunciation: dict[str, dict[str, str]] | None = None,
    lexicons: dict[str, str] | None = None,
    sounds: Soundfonts | None = None,
    offered: str | None = None,
) -> dict[str, Any]:
    """Change an instrument track's instrument (a General MIDI program, a soundfont sound or numbers), where it changes
    instrument during the song, the port and channel it goes to, the further channels it sets up, whether it sends its
    instrument at its start, its style, mix settings, bend range, tuning, GS and XG part settings, settings of the
    synthesizer itself, mode messages, single channel messages, system exclusive and meta events, and where its MIDI
    track ends; what sings a vocal track (``VOCAL_SETTINGS``); either one's name, or its owner
    (the person only). ``offered``: the content (SHA-256) of the soundfont the instrument was offered from, when the
    person picked it from a list (``set_track_in_studio``).

    An instrument the song's library does not have yet is added to it with the change, in the same event, as when
    the person picks an instrument in the studio.

    The track is named by ``track`` (its name, as a tool gives it) or by ``track_id`` (its id, as the studio holds it
    from the row the person saw): an id is found inside the write, so a rename or a new track of that name meanwhile
    does not move the change to another track.
    """
    _require_instrument_of(soundfont, instrument)

    def decide(state: dict[str, Any]) -> dict[str, Any]:
        # instruments are read against the library as the write finds it; the rules pin each use's version
        payload: dict[str, Any] = {"track": track if track_id is None else track_named(state, track_id)}
        if is_vocal(track_of(state, payload["track"])[1]):  # what only an instrument track has is the rules' to refuse, as given
            payload.update(supplied({"instrument": instrument, "instrument_changes": instrument_changes}))
        elif instrument is not None:
            payload["instrument"] = _instrument_item(state, instrument, sounds, soundfont, offered)
        if instrument_changes is not None and "instrument_changes" not in payload:
            resolved = []
            for i, change in enumerate(instrument_changes):
                if isinstance(change, dict) and "instrument" in change:
                    change = dict(change)
                    font = change.pop("soundfont", None)
                    try:
                        change["instrument"] = _instrument_item(state, change["instrument"], sounds, font)
                    except BandroomError as exc:
                        raise BandroomError(exc.code, exc.message, where=f"instrument_changes[{i}].{exc.where or 'instrument'}", hint=exc.hint) from exc
                resolved.append(change)
            payload["instrument_changes"] = resolved
        payload.update(supplied({
            "style": style, "program_name": program_name, "device_name": device_name, "midi_instrument_name": midi_instrument_name,
            "file_author": file_author, "track_end": track_end, "texts": texts, "unset": unset,
            "mode_messages": mode_messages, "channel_messages": channel_messages, "fine_tuning": fine_tuning, "coarse_tuning": coarse_tuning,
            "modulation_depth_range": modulation_depth_range, "gs": gs, "xg": xg, "synthesizer": synthesizer, "system_exclusive": system_exclusive,
            "sequencer_specific": sequencer_specific, "channel_prefixes": channel_prefixes,
            "port": port, "channel": channel, "setup_channels": setup_channels, "instrument_at_start": instrument_at_start, "mix": mix, "bend_range": bend_range, "new_name": new_name, "owner": owner,
            "voice": voice, "voice_color": voice_color, "vocoder": vocoder, "pronunciation": pronunciation, "lexicons": lexicons,
        }))
        return payload

    return write_answer(store.append(author, TRACK_UPDATED, decide))


def set_track_in_studio(
    store: EventStore, author: str, track: int, *, instrument: Instrument | None = None, soundfont: str | None = None,
    sha256: str | None = None, owner: str | None = None, sounds: Soundfonts | None = None,
) -> dict[str, Any]:
    """The person's track edit in the studio: the track by the id of the row they saw (``set_track``). ``sha256``: the
    content of the soundfont the sound picker offered the sound from, so the sound is taken from that very file or not
    at all (``_instrument_item``)."""
    return set_track(store, author, track_id=track, instrument=instrument, soundfont=soundfont, owner=owner, sounds=sounds, offered=sha256)


def set_mix_in_studio(store: EventStore, author: str, tracks: dict[str, Any] | None = None) -> dict[str, Any]:
    """The person's mix in the studio, of any tracks at once, instrument and vocal, as one change (``rules._mix_set``):
    each track by the id of the row they saw (the key, as text, of ``tracks``), found inside the write, so a rename or a
    new track of that name meanwhile does not move the change to another track."""

    def decide(state: dict[str, Any]) -> dict[str, Any]:
        named: dict[str, Any] = {}
        for key, levels in (tracks or {}).items():
            track_id = decimal_whole(key)
            if track_id is None:
                raise BandroomError("BAD_ARGUMENT", f"{key!r} is not a track's id", where="tracks", hint="Each track is named by the id of its row.")
            named[track_named(state, track_id, where="tracks")] = levels
        return {"tracks": named}

    return write_answer(store.append(author, MIX_SET, decide))


def delete_track(store: EventStore, author: str, track: str) -> dict[str, Any]:
    """Remove a track of either kind: an instrument track with its clips, a vocal track with its words and its audio."""
    return write_answer(store.append(author, TRACK_DELETED, {"track": track}))

