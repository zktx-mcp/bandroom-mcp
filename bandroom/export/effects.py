"""Song-wide effects: which reverb, chorus and delay the whole song uses, how they are set, its equalizer, and the
insertion and XG effects, whose settings depend on their type.

Tracks send into the reverb, chorus and delay with their ``reverb``, ``chorus`` and ``delay`` levels (see
``mix.py``); a track's GS part settings choose whether it goes through the equalizer and the GS insertion effect. An XG
insertion effect, and the XG variation effect connected as one, plays on one track, which the effect names. The settings
are written into the MIDI as Roland GS and Yamaha XG system exclusive messages at the start of the song; a synthesizer
that does not know them plays its own default effects instead.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from bandroom.export.effect_types import GS_INSERTION, TYPED_BLOCKS, TYPES, XG_CHORUS, XG_INSERTIONS, XG_REVERB, XG_VARIATION, EffectParameter
from bandroom.export.engine_effects import MESSAGES
from bandroom.export.system_exclusive import GS, XG, Parameter, data_set, table_messages
from bandroom.jsonutil import is_whole
from bandroom.midi.numbers import CENTER_7_BIT, DATA_BYTE_MAX, SIGNED_7_BIT, split_14_bit


# The synthesizer's own ninth reverb: the settings of hall2 with another algorithm. GS has no such type, so the message
# that chooses it (``OWN_REVERB_DATA``) goes to the synthesizer alone, beside the file (``smf.OwnMessage``).
OWN_REVERB = "spessa1"
REVERB_TYPES = ("room1", "room2", "room3", "hall1", "hall2", "plate", "delay", "panning_delay", OWN_REVERB)
CHORUS_TYPES = ("chorus1", "chorus2", "chorus3", "chorus4", "feedback_chorus", "flanger", "short_delay", "short_delay_feedback")
DELAY_TYPES = ("delay1", "delay2", "delay3", "delay4", "pan_delay1", "pan_delay2", "pan_delay3", "pan_delay4", "delay_to_reverb", "pan_repeat")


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
        "level": _patch(0x58), "feedback": _patch(0x59, low=SIGNED_7_BIT[0], high=SIGNED_7_BIT[1], offset=CENTER_7_BIT), "to_reverb": _patch(0x5A),
    },
    "eq": {
        "low_frequency": _eq(0x00, "choice", choices=(200, 400)), "low_gain": _eq(0x01, low=-12, high=12, offset=CENTER_7_BIT),
        "high_frequency": _eq(0x02, "choice", choices=(3000, 6000)), "high_gain": _eq(0x03, low=-12, high=12, offset=CENTER_7_BIT),
    },
}  # fmt: skip
OWN_REVERB_DATA = SETTINGS["reverb"]["type"].message(OWN_REVERB)


@dataclass(frozen=True)
class ControlSource(Parameter):
    """What moves an insertion effect's parameter as the song plays: a controller by its number (1-95), or one of the
    names, each with the number it is sent as."""

    names: tuple[tuple[str, int], ...] = (("off", 0), ("channel_pressure", 0x70), ("bend", 0x71))

    def accepts(self, value: Any) -> bool:
        return is_whole(value, 1, 95) or (isinstance(value, str) and value in dict(self.names))

    def takes(self) -> str:
        return "a controller number from 1 to 95, or one of " + ", ".join(name for name, _ in self.names)

    def message(self, value: Any, part: int = 0) -> list[int]:
        return super().message(dict(self.names).get(value, value), part)

    def value_of(self, data: list[int]) -> Any:
        return next((name for name, number in self.names if [number] == data), super().value_of(data))


# What each typed block has beside its type's own parameters, in the order they are sent after those (a new type sets
# the GS insertion effect's sends again), each with the engine's name for it.
ENGINE_FIELDS: dict[str, dict[str, str]] = {
    GS_INSERTION: {
        "to_reverb": "sendLevelToReverb", "to_chorus": "sendLevelToChorus", "to_delay": "sendLevelToDelay", "eq": "sendEQSwitch",
        "control1_source": "controlSource1", "control1_depth": "controlDepth1", "control2_source": "controlSource2", "control2_depth": "controlDepth2",
    },
    XG_REVERB: {"return": "return", "pan": "pan"},
    XG_CHORUS: {"return": "return", "pan": "pan", "to_reverb": "sendToReverb"},
    XG_VARIATION: {"connection": "connection", "return": "return", "pan": "pan", "to_reverb": "sendToReverb", "to_chorus": "sendToChorus"},
    **{block: {} for block in XG_INSERTIONS},
}  # fmt: skip
PART_NUMBER = "partNumber"  # the engine's name for the part a block plays on


def _field(block: str, name: str) -> Parameter:
    """A setting a block has whatever its type, at the address the engine has for it."""
    first, second, third = MESSAGES[block]["fields"][ENGINE_FIELDS[block].get(name, name)]
    address, system = (first, second, third), GS if block == GS_INSERTION else XG
    if name.endswith("_source"):
        return ControlSource(address, system=system)
    if name.endswith("_depth"):
        return Parameter(address, low=SIGNED_7_BIT[0], high=SIGNED_7_BIT[1], offset=CENTER_7_BIT, system=system)
    if name == "connection":
        return Parameter(address, "choice", choices=("insertion", "system"), system=system)
    return Parameter(address, "switch" if name == "eq" else "number", system=system)


FIELDS: dict[str, dict[str, Parameter]] = {block: {name: _field(block, name) for name in names} for block, names in ENGINE_FIELDS.items()}

# The blocks that play on one track, which they name (``track``, kept by its id), and where its part number goes.
TARGETS: dict[str, Parameter] = {block: _field(block, PART_NUMBER) for block in (XG_VARIATION, *XG_INSERTIONS)}
NO_PART = DATA_BYTE_MAX  # the part number of an effect that plays on no track

EFFECTS = (*SETTINGS, *TYPED_BLOCKS)  # in the order their messages go out


def block_fields(effect: str) -> tuple[str, ...]:
    """The names of an effect's settings; ``parameters`` holds the ones that are its type's."""
    if effect in SETTINGS:
        return tuple(SETTINGS[effect])
    return ("type", "parameters", *FIELDS[effect], *(("track",) if effect in TARGETS else ()))


def _type_data(block: str, name: str) -> list[int]:
    number = TYPES[block][name].number
    return _data(block, MESSAGES[block]["type"], [number >> 8, number & 0xFF])


def _data(block: str, address: list[int], values: list[int]) -> list[int]:
    first, second, third = address
    return data_set(GS if block == GS_INSERTION else XG, (first, second, third), values)


def _parameter_data(block: str, parameter: EffectParameter, value: Any) -> list[int]:
    """The message that sets a type's parameter, in the form the engine has for the number: some parameters have
    another address for one past 127."""
    number = parameter.number(value)
    small, large = MESSAGES[block]["slots"][parameter.slot]
    address, size = large if number > DATA_BYTE_MAX and large else small
    return _data(block, address, [number] if size == 1 else list(split_14_bit(number)))


def _typed_messages(block: str, settings: dict[str, Any], parts: Mapping[int, int]) -> list[list[int]]:
    """A typed block's messages: its type, when it chooses one (it sets the block's parameters to that type's), then the
    parameters of that type or of the one it names without choosing it (``of_type``), then what the block has whatever
    its type, then the track it plays on."""
    out: list[list[int]] = []
    if "type" in settings:
        out.append(_type_data(block, settings["type"]))
    if chosen := settings.get("parameters"):
        kind = TYPES[block][settings.get("type") or settings["of_type"]]
        out += [_parameter_data(block, parameter, chosen[name]) for name, parameter in kind.parameters.items() if name in chosen]
    out += table_messages(FIELDS[block], settings)
    if "track" in settings:
        # a track that is gone leaves the effect on none, as an entry's None does; the song still names it
        out.append(TARGETS[block].message(parts.get(settings["track"], NO_PART)))
    return out


def effect_messages(effects: dict[str, Any] | None, parts: Mapping[int, int]) -> list[list[int]]:
    """System exclusive data for effect settings, in the order they must be sent. ``parts``: the part of the synthesizer
    each track's own channel is, over all its ports and counted from 0, by the track's id, for the effects that play on
    one track. Their message has one number for it, below ``NO_PART`` (``rules._check_targets``)."""
    return [message for effect in EFFECTS if (settings := (effects or {}).get(effect))
            for message in (table_messages(SETTINGS[effect], settings) if effect in SETTINGS else _typed_messages(effect, settings, parts))]


def targeted(effects: dict[str, Any] | None) -> dict[int, str]:
    """The tracks that effects name to play on, by their ids, each with the first effect that names it."""
    out: dict[int, str] = {}
    for effect, settings in (effects or {}).items():
        if effect in TARGETS and settings.get("track") is not None:
            out.setdefault(settings["track"], effect)
    return out
