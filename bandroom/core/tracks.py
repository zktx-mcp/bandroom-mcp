"""Track changes shared by the track screen and the MCP tools, so both make the same events."""

from __future__ import annotations

from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.gm import PROGRAMS, close_programs, find_program, gm_item_id, instrument_name
from bandroom.core.rules import prepare
from bandroom.core.state import apply_event, clone, latest_version, palette_body
from bandroom.dsl.curves import DEFAULT_BEND_RANGE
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
        hint = "Give a General MIDI program number 0-127 or its exact name, such as 'Clarinet' or 'Electric Piano 1' (get_guide('instruments') lists them)."
        if near:
            hint = f"Did you mean: {', '.join(near)}? " + hint
        raise BandroomError("BAD_INSTRUMENT", f"Unknown General MIDI instrument {value!r}", where="instrument", hint=hint)
    return number


DRUM_KIT_ID = "gm.drum_kit"
_DRUM_WORDS = {"drums", "drum", "drumkit", "drum kit", "drum_kit", "percussion"}


def _instrument_item(state: dict[str, Any], instrument: int | str) -> tuple[str, dict[str, Any] | None]:
    """The palette id for a General MIDI instrument or the drum kit, and the palette entry to add if the song lacks it."""
    if isinstance(instrument, str):
        # An instrument the song already has may be named as get_state shows it (gm.cello or gm.cello@1).
        known = instrument.strip().split("@")[0]
        if state["palette"].get(known, {}).get("kind") == "instrument":
            return known, None
    if isinstance(instrument, str) and instrument.strip().lower() in _DRUM_WORDS:
        item_id, body = DRUM_KIT_ID, {"program": 0, "drums": True}
    else:
        program = resolve_program(instrument)
        item_id, body = gm_item_id(program), {"program": program}
    if latest_version(state, item_id) is not None and palette_body(state, item_id) == body:
        return item_id, None
    return item_id, {"item_id": item_id, "kind": "instrument", "body": body}


def _record(store: EventStore, actor: str, palette: dict[str, Any] | None, type_: str, payload: dict[str, Any]) -> int:
    """Check the palette entry and the change together on a copy, then record both. Nothing is left behind if either is refused."""
    trial = clone(store.state)
    if palette is not None:
        _, normalized = prepare(trial, actor, "palette_added", palette)
        apply_event(trial, trial["seq"] + 1, actor, "palette_added", normalized)
    prepare(trial, actor, type_, payload)
    if palette is not None:
        store.append(actor, "palette_added", palette)
    return store.append(actor, type_, payload).seq


def describe_track(state: dict[str, Any], track: str) -> dict[str, Any]:
    """A track as the tools report it: its instrument and the mix it actually plays with."""
    current = state["tracks"][track]
    body = palette_body(state, current["instrument"])
    mix = track_mix(body, current.get("mix"))
    return {
        "track": track,
        "instrument": current["instrument"],
        "instrument_name": instrument_name(body),
        "drums": bool(body.get("drums", False)),
        "owner": current["owner"],
        "persona": current["persona"],
        "mix": {"volume": mix.volume, "pan": mix.pan, "reverb": mix.reverb, "chorus": mix.chorus or 0},
        "mix_set_here": sorted(current.get("mix", {})),
        "bend_range": current.get("bend_range", DEFAULT_BEND_RANGE),
    }


def create_track(
    store: EventStore,
    actor: str,
    track: str,
    instrument: int | str,
    persona: str = "",
    *,
    mix: dict[str, Any] | None = None,
    bend_range: int | None = None,
) -> dict[str, Any]:
    """Add a track playing a General MIDI instrument (number or name) or the drum kit ("drums")."""
    item_id, palette = _instrument_item(store.state, instrument)
    payload: dict[str, Any] = {"track_id": track, "instrument": item_id, "persona": persona}
    if mix is not None:
        payload["mix"] = mix
    if bend_range is not None:
        payload["bend_range"] = bend_range
    seq = _record(store, actor, palette, "track_created", payload)
    return {"seq": seq, **describe_track(store.state, track)}


def set_track(
    store: EventStore,
    actor: str,
    track: str,
    *,
    instrument: int | str | None = None,
    persona: str | None = None,
    mix: dict[str, Any] | None = None,
    bend_range: int | None = None,
) -> dict[str, Any]:
    """Change a track's instrument (a General MIDI program), persona, mix levels or bend range.

    A program the song's palette does not have yet is added first, as the track
    screen does when the person picks an instrument.
    """
    payload: dict[str, Any] = {"track_id": track}
    palette: dict[str, Any] | None = None
    if instrument is not None:
        payload["instrument"], palette = _instrument_item(store.state, instrument)
    if persona is not None:
        payload["persona"] = persona
    if mix is not None:
        payload["mix"] = mix
    if bend_range is not None:
        payload["bend_range"] = bend_range
    seq = _record(store, actor, palette, "track_updated", payload)
    return {"seq": seq, **describe_track(store.state, track)}


__all__ = ["PROGRAMS", "create_track", "describe_track", "resolve_program", "set_track"]
