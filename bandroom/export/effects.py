"""Song-wide effects: which reverb, chorus and delay the whole song uses, how they are set, and its equalizer.

Tracks send into the reverb, chorus and delay with their ``reverb``, ``chorus`` and ``delay`` levels (see
``mix.py``); a track's GS part settings choose whether it goes through the equalizer. The settings are written into
the MIDI as Roland GS system exclusive messages at the start of the song; a synthesizer that does not know them plays
its own default effects instead.
"""

from __future__ import annotations

from typing import Any

from bandroom.export.system_exclusive import Parameter


REVERB_TYPES = ("room1", "room2", "room3", "hall1", "hall2", "plate", "delay", "panning_delay")
CHORUS_TYPES = ("chorus1", "chorus2", "chorus3", "chorus4", "feedback_chorus", "flanger", "short_delay", "short_delay_feedback")
DELAY_TYPES = ("delay1", "delay2", "delay3", "delay4", "pan_delay1", "pan_delay2", "pan_delay3", "pan_delay4", "delay_to_reverb", "pan_repeat")
DEFAULT_TYPES = {"reverb": "hall2", "chorus": "chorus3", "delay": "delay1"}


def _patch(address: int, kind: str = "number", **takes: Any) -> Parameter:
    """A reverb, chorus or delay parameter: 40 01 <address>."""
    return Parameter((0x40, 0x01, address), kind, **takes)


def _eq(address: int, kind: str = "number", **takes: Any) -> Parameter:
    """An equalizer parameter: 40 02 <address>."""
    return Parameter((0x40, 0x02, address), kind, **takes)


# Each effect's parameters, in the order they are sent: the type first, since choosing one resets the others to it.
SETTINGS: dict[str, dict[str, Parameter]] = {
    "reverb": {
        "type": _patch(0x30, "choice", choices=REVERB_TYPES),
        "character": _patch(0x31, high=7), "damping": _patch(0x32, high=7), "level": _patch(0x33), "time": _patch(0x34),
        "delay_feedback": _patch(0x35), "pre_delay": _patch(0x37),
    },
    "chorus": {
        "type": _patch(0x38, "choice", choices=CHORUS_TYPES),
        "damping": _patch(0x39, high=7), "level": _patch(0x3A), "feedback": _patch(0x3B), "delay": _patch(0x3C), "rate": _patch(0x3D),
        "depth": _patch(0x3E), "to_reverb": _patch(0x3F), "to_delay": _patch(0x40),
    },
    "delay": {
        "type": _patch(0x50, "choice", choices=DELAY_TYPES),
        "damping": _patch(0x51, high=7), "time": _patch(0x52, low=1, high=0x73), "left_ratio": _patch(0x53, low=1, high=0x78),
        "right_ratio": _patch(0x54, low=1, high=0x78), "center_level": _patch(0x55), "left_level": _patch(0x56), "right_level": _patch(0x57),
        "level": _patch(0x58), "feedback": _patch(0x59, low=-64, high=63, offset=64), "to_reverb": _patch(0x5A),
    },
    "eq": {
        "low_frequency": _eq(0x00, "choice", choices=(200, 400)), "low_gain": _eq(0x01, low=-12, high=12, offset=64),
        "high_frequency": _eq(0x02, "choice", choices=(3000, 6000)), "high_gain": _eq(0x03, low=-12, high=12, offset=64),
    },
}  # fmt: skip
EFFECTS = tuple(SETTINGS)  # in the order their messages go out


def effect_messages(effects: dict[str, Any] | None) -> list[list[int]]:
    """System exclusive data for the song's effect settings, in the order they must be sent."""
    return [
        parameter.message(chosen[name])
        for effect in EFFECTS
        for chosen in [(effects or {}).get(effect) or {}]
        for name, parameter in SETTINGS[effect].items()
        if name in chosen
    ]
