"""What an RMIDI file carries: the sounds the song uses, numbered so they fit in one soundfont.

An RMIDI file (``.rmi``) is a MIDI file with a soundfont inside, so it plays with
the song's own sounds wherever it is opened. The studio builds that soundfont
from the sounds listed here: each is copied from its soundfont to the program
and bank given here, and the MIDI inside selects them there. A sound keeps its
own numbers unless a sound from another soundfont already has them; then it
moves to a free bank at the same program (a drum kit to a free program, since
drum kits are chosen by program).
"""

from __future__ import annotations

from typing import Any

from bandroom.core.gm import instrument_name
from bandroom.core.layout import song_layout
from bandroom.core.state import ordered_tracks
from bandroom.errors import BandroomError
from bandroom.export.smf import PatchOf, instruments_played, track_channels

Key = tuple[str, int, int, bool]  # soundfont ("" for the default one), program, bank, drum kit


def _key(body: dict[str, Any]) -> Key:
    return body.get("soundfont") or "", body["program"], body.get("bank", 0), bool(body.get("drums", False))


def rmidi_sounds(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Each sound the file selects, once, in track order: where it comes from and where it goes."""
    layout, channels = song_layout(state), track_channels(state)
    bodies = [body for track_name, track in ordered_tracks(state) for _, body in instruments_played(state, layout, track, channels[track_name])]
    out: list[dict[str, Any]] = []
    seen: set[Key] = set()
    taken: set[tuple[int, int, bool]] = set()
    for body in bodies:
        key = _key(body)
        if key in seen:
            continue
        seen.add(key)
        soundfont, program, bank, drums = key
        to_program, to_bank = program, bank
        if drums:
            free = [p for p in range(128) if (p, 0, True) not in taken]
            to_program = program if (program, 0, True) not in taken else (free[0] if free else None)
            to_bank = 0
        else:
            free = [b for b in range(128) if (program, b, False) not in taken]
            to_bank = bank if (program, bank, False) not in taken else (free[0] if free else None)
        if to_program is None or to_bank is None:
            raise BandroomError("TOO_MANY_SOUNDS", f"No free program or bank number for {instrument_name(body)} in the RMIDI soundfont", hint="Use fewer sounds at that program.")
        taken.add((to_program, to_bank, drums))
        out.append({
            "soundfont": soundfont or None, "program": program, "bank": bank, "drums": drums, "name": instrument_name(body),
            "to_program": to_program, "to_bank": to_bank,
        })
    return out


def rmidi_patch(sounds: list[dict[str, Any]]) -> PatchOf:
    """Each instrument's patch in the MIDI inside an RMIDI file: the program and bank ``rmidi_sounds`` gave it."""
    placed = {(s["soundfont"] or "", s["program"], s["bank"], s["drums"]): (s["to_program"], s["to_bank"], 0) for s in sounds}
    return lambda body: placed[_key(body)]
