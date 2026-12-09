"""Track changes shared by the studio and the MCP tools, so both make the same events."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.sounds import Sound, find_sound
from bandroom.core.gm import PROGRAMS, close_programs, find_program, gm_item_id, instrument_name
from bandroom.core.rules import prepare
from bandroom.core.state import apply_event, clone, latest_version, library_body, ordered_tracks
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


DRUM_KIT_ID = "gm.drum_kit"
_DRUM_WORDS = {"drums", "drum", "drumkit", "drum kit", "drum_kit", "percussion"}


def _instrument_item(state: dict[str, Any], instrument: int | str, sounds: Callable[[], list[Sound]] | None = None) -> tuple[str, dict[str, Any] | None]:
    """The library id for an instrument, and the library entry to add if the song lacks it.

    An instrument is a General MIDI program (number or name), the standard drum kit ("drums"), or a sound the
    project's soundfont names: a variation of a program (kept with its bank) or another drum kit.
    """
    if isinstance(instrument, str):
        # An instrument the song already has may be named as get_state shows it (gm.cello or gm.cello@1).
        known = instrument.strip().split("@")[0]
        if state["library"].get(known, {}).get("kind") == "instrument":
            return known, None
    found = _soundfont_sound(instrument, sounds)
    if isinstance(instrument, str) and instrument.strip().lower() in _DRUM_WORDS:
        item_id, body = DRUM_KIT_ID, {"program": 0, "drums": True}
    elif found is not None and (found.drums and found.program != 0 or not found.drums and found.bank != 0):
        item_id = "sound." + "_".join(part for part in "".join(ch if ch.isalnum() else "_" for ch in found.name.lower()).split("_") if part)
        body = {"program": found.program, "drums": True, "name": found.name} if found.drums else {"program": found.program, "bank": found.bank, "name": found.name}
    elif found is not None and found.drums:
        item_id, body = DRUM_KIT_ID, {"program": 0, "drums": True}
    else:
        program = found.program if found is not None else resolve_program(instrument)
        item_id, body = gm_item_id(program), {"program": program}
    if latest_version(state, item_id) is not None and library_body(state, item_id) == body:
        return item_id, None
    return item_id, {"item_id": item_id, "kind": "instrument", "body": body}


def _soundfont_sound(instrument: int | str, sounds: Callable[[], list[Sound]] | None) -> Sound | None:
    """A sound the soundfont names exactly, when the name is not a General MIDI one (those come first).

    ``sounds`` reads the soundfont's list; it is only called for such a name.
    """
    if sounds is None or not isinstance(instrument, str) or find_program(instrument) is not None or instrument.strip().isdigit():
        return None
    if instrument.strip().lower() in _DRUM_WORDS:
        return None
    try:
        listed = sounds()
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
        "drums": bool(body.get("drums", False)),
        "owner": current["owner"],
        "style": current["style"],
        "mix": {"volume": mix.volume, "pan": mix.pan, "reverb": mix.reverb, "chorus": mix.chorus or 0},
        "own_mix": sorted(current.get("mix", {})),
        "bend_range": current.get("bend_range", DEFAULT_BEND_RANGE),
        **({"instrument_changes": current["instrument_changes"]} if current.get("instrument_changes") else {}),
    }


def create_track(
    store: EventStore,
    author: str,
    track: str,
    instrument: int | str,
    style: str = "",
    *,
    mix: dict[str, Any] | None = None,
    bend_range: int | None = None,
    sounds: Callable[[], list[Sound]] | None = None,
) -> dict[str, Any]:
    """Add a track playing a General MIDI instrument (number or name) or the drum kit ("drums")."""
    item_id, library = _instrument_item(store.state, instrument, sounds)
    payload: dict[str, Any] = {"track": track, "instrument": item_id, "style": style}
    if mix is not None:
        payload["mix"] = mix
    if bend_range is not None:
        payload["bend_range"] = bend_range
    revision = _record(store, author, library, "track_created", payload)
    return {"revision": revision, **describe_track(store.state, track)}


def set_track(
    store: EventStore,
    author: str,
    track: str,
    *,
    instrument: int | str | None = None,
    style: str | None = None,
    mix: dict[str, Any] | None = None,
    bend_range: int | None = None,
    new_name: str | None = None,
    owner: str | None = None,
    instrument_changes: list[dict[str, Any]] | None = None,
    sounds: Callable[[], list[Sound]] | None = None,
) -> dict[str, Any]:
    """Change a track's instrument (a General MIDI program or a soundfont sound), where it changes instrument during the
    song, its style, mix settings, bend range or name, or its owner (the person only).

    An instrument the song's library does not have yet is added first, as the studio
    does when the person picks an instrument.
    """
    payload: dict[str, Any] = {"track": track}
    library: list[dict[str, Any]] = []
    if instrument is not None:
        payload["instrument"], entry = _instrument_item(store.state, instrument, sounds)
        library += [entry] if entry else []
    if instrument_changes is not None:
        resolved = []
        for i, change in enumerate(instrument_changes):
            if isinstance(change, dict) and isinstance(change.get("instrument"), (str, int)):
                try:
                    item_id, entry = _instrument_item(store.state, change["instrument"], sounds)
                except BandroomError as exc:
                    raise BandroomError(exc.code, exc.message, where=f"instrument_changes[{i}].instrument", hint=exc.hint) from exc
                if entry and all(e["item_id"] != entry["item_id"] for e in library):
                    library.append(entry)
                change = {**change, "instrument": item_id}
            resolved.append(change)
        payload["instrument_changes"] = resolved
    if style is not None:
        payload["style"] = style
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
