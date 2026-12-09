"""Song-wide effects: which reverb and chorus the whole song uses, and how they are set.

Tracks send into these with their ``reverb`` and ``chorus`` levels (see
``mix.py``). The settings are written into the MIDI as Roland GS system
exclusive messages at the start of the song; a synthesizer that does not know
them plays its own default reverb and chorus instead.
"""

from __future__ import annotations

from typing import Any

REVERB_TYPES = ("room1", "room2", "room3", "hall1", "hall2", "plate", "delay", "panning_delay")
CHORUS_TYPES = ("chorus1", "chorus2", "chorus3", "chorus4", "feedback_chorus", "flanger", "short_delay", "short_delay_feedback")
DEFAULT_REVERB = "hall2"
DEFAULT_CHORUS = "chorus3"

# Setting name -> (GS address, highest value). The address is the last byte of 40 01 xx.
REVERB_SETTINGS = {"damping": (0x32, 7), "level": (0x33, 127), "time": (0x34, 127), "pre_delay": (0x37, 127)}
CHORUS_SETTINGS = {"level": (0x3A, 127), "feedback": (0x3B, 127), "delay": (0x3C, 127), "rate": (0x3D, 127), "depth": (0x3E, 127)}
EFFECTS = ("reverb", "chorus")  # in the order their messages go out
_TYPE_ADDRESS = {"reverb": 0x30, "chorus": 0x38}
_TYPES = {"reverb": REVERB_TYPES, "chorus": CHORUS_TYPES}
SETTINGS = {"reverb": REVERB_SETTINGS, "chorus": CHORUS_SETTINGS}
DEFAULT_TYPES = {"reverb": DEFAULT_REVERB, "chorus": DEFAULT_CHORUS}


def types_of(effect: str) -> tuple[str, ...]:
    return _TYPES[effect]


def gs_data(address: tuple[int, int, int], value: int) -> list[int]:
    """The bytes of a Roland GS "data set" message (device 10, model 42) for a three-byte address, without the F0/F7 frame."""
    body = [*address, value]
    checksum = -sum(body) % 128
    return [0x41, 0x10, 0x42, 0x12, *body, checksum]


def gs_patch_data(address: int, value: int) -> list[int]:
    """A GS "data set" message for patch parameter 40 01 <address>, such as the reverb and chorus settings."""
    return gs_data((0x40, 0x01, address), value)


def effect_messages(effects: dict[str, Any] | None) -> list[list[int]]:
    """System exclusive data for the song's effect settings, in the order they must be sent.

    Choosing a type resets that effect's other settings to the type's own, so
    the type goes first and the individual settings after it.
    """
    out: list[list[int]] = []
    for effect in EFFECTS:
        chosen = (effects or {}).get(effect) or {}
        if "type" in chosen:
            out.append(gs_patch_data(_TYPE_ADDRESS[effect], _TYPES[effect].index(chosen["type"])))
        for name, (address, _) in SETTINGS[effect].items():
            if name in chosen:
                out.append(gs_patch_data(address, chosen[name]))
    return out
