"""System exclusive messages: the reset messages a song may send by name, the Roland GS message frame, and a
track's GS part settings.

A GS message addresses a part of the synthesizer by the channel it plays on. Tracks get their channels when the song is
exported (see ``smf.sending``), so a track's GS part settings are kept by name and addressed to its channel there.
System exclusive given as bytes is sent exactly as given.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from bandroom.jsonutil import is_whole, whole_range
from bandroom.midi.numbers import CENTER_7_BIT, DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_BYTE_VALUES, DRUM_CHANNEL, SIGNED_7_BIT

# Reset messages, which set the whole synthesizer to a format's basic settings, that a song sends by name: their bytes
# between F0 and F7.
def gs_data(address: tuple[int, int, int], values: int | list[int]) -> list[int]:
    """The bytes of a Roland GS "data set" message (device 10, model 42) for a three-byte address and its data, without
    the F0/F7 frame. The checksum makes the address and data add up to a multiple of 128."""
    body = [*address, *([values] if isinstance(values, int) else values)]
    return [0x41, 0x10, 0x42, 0x12, *body, -sum(body) % DATA_BYTE_VALUES]  # the checksum is a data byte


def gs_data_set(data: Sequence[int]) -> tuple[tuple[int, int, int], list[int]] | None:
    """The address and data of system exclusive bytes (between F0 and F7) that are a data set exactly as ``gs_data``
    frames one (device 10, model 42, at least one data byte and its checksum); None for any other bytes."""
    if len(data) < 9:  # the frame, the address, a data byte and the checksum
        return None
    address, values = (data[4], data[5], data[6]), list(data[7:-1])
    return (address, values) if gs_data(address, values) == list(data) else None


RESET_MESSAGES: dict[str, list[int]] = {
    "gm_on": [0x7E, 0x7F, 0x09, 0x01],  # Universal Non-Real Time: General MIDI 1 System On
    "gs_reset": gs_data((0x40, 0x00, 0x7F), 0x00),  # Roland GS Reset: mode set to 0
}


def gs_part(channel: int) -> int:
    """The GS part number of a MIDI channel (0-15): parts 1-9 are channels 1-9, part 0 is channel 10, A-F are 11-16."""
    return 0 if channel == DRUM_CHANNEL else channel + 1 if channel < DRUM_CHANNEL else channel


def gs_channel(part: int) -> int:
    """The MIDI channel (0-15) of a GS part number (0-15): the inverse of ``gs_part``."""
    return DRUM_CHANNEL if part == 0 else part - 1 if part <= DRUM_CHANNEL else part


@dataclass(frozen=True)
class Parameter:
    """A Roland GS parameter: its address and the values it takes.

    Kinds: "number" a whole number from ``low`` to ``high``, sent plus ``offset``; "choice" one of ``choices``, sent
    as its index; "switch" true or false, sent as 1 or 0; "scale" twelve whole numbers from ``low`` to ``high`` (C to
    B), sent plus ``offset`` in one message. A part's parameter has 0 in the low nibble of its second address byte,
    where the part goes."""

    address: tuple[int, int, int]
    kind: str = "number"
    low: int = DATA_BYTE_MIN
    high: int = DATA_BYTE_MAX
    offset: int = 0
    choices: tuple[str | int, ...] = ()

    def accepts(self, value: Any) -> bool:
        if self.kind == "choice":
            return any(type(value) is type(choice) and value == choice for choice in self.choices)
        if self.kind == "switch":
            return isinstance(value, bool)
        if self.kind == "scale":
            return isinstance(value, list) and len(value) == 12 and all(is_whole(v, self.low, self.high) for v in value)
        return is_whole(value, self.low, self.high)

    def takes(self) -> str:
        """What it takes, for messages."""
        if self.kind == "choice":
            return "one of " + ", ".join(map(str, self.choices))
        if self.kind == "switch":
            return "true or false"
        if self.kind == "scale":
            return f"twelve values, C to B, each {whole_range(self.low, self.high)}"
        return whole_range(self.low, self.high)

    def message(self, value: Any, part: int = 0) -> list[int]:
        """The data set message that sets it to ``value`` (on ``part``, for a part's parameter)."""
        if self.kind == "choice":
            data = [self.choices.index(value)]
        elif self.kind == "switch":
            data = [1 if value else 0]
        elif self.kind == "scale":
            data = [v + self.offset for v in value]
        else:
            data = [value + self.offset]
        first, second, third = self.address
        return gs_data((first, second | part, third), data)

    def value_of(self, data: list[int]) -> Any:
        """The value a data set of this parameter carries in ``data`` (its bytes after the address, as ``message``
        writes them), or None when they are not a value it takes."""
        if self.kind == "choice":
            return self.choices[data[0]] if len(data) == 1 and data[0] < len(self.choices) else None
        if self.kind == "switch":
            return bool(data[0]) if len(data) == 1 and data[0] in (0, 1) else None
        values = [v - self.offset for v in data]
        if self.kind == "scale":
            return values if self.accepts(values) else None
        return values[0] if len(values) == 1 and self.accepts(values[0]) else None


def _part(block: int, address: int, kind: str = "number", **takes: Any) -> Parameter:
    """A parameter of a part: 40 <block><part> <address>."""
    return Parameter((0x40, block << 4, address), kind, **takes)


# The controller settings: how far a source moves a destination of the sound (40 2x, source * 16 + destination).
CONTROL_SOURCES = ("modulation", "bend", "channel_pressure", "key_pressure", "cc1", "cc2")
CONTROL_DESTINATIONS = (
    "pitch", "filter_cutoff", "amplitude", "lfo1_rate", "lfo1_pitch", "lfo1_filter", "lfo1_amplitude",
    "lfo2_rate", "lfo2_pitch", "lfo2_filter", "lfo2_amplitude",
)  # fmt: skip
# Bend to pitch is the track's bend range, sent as registered parameter 0: the same parameter, over the same 0-24
# semitones (SC-8850 manual, RPN and the 40 2x 10 row).
TRACK_SETTING_OF = {"bend_to_pitch": "bend_range"}


def _control(source: int, destination: int) -> Parameter:
    """Pitch in semitones (-24 to 24); filter cutoff, amplitude and the LFO rates up or down (-64 to 63, 0 no change);
    the LFO depths from 0 (none) to 127."""
    address = source * 16 + destination
    if destination == 0:
        return _part(2, address, low=-24, high=24, offset=CENTER_7_BIT)
    if CONTROL_DESTINATIONS[destination] in ("filter_cutoff", "amplitude", "lfo1_rate", "lfo2_rate"):
        return _part(2, address, low=SIGNED_7_BIT[0], high=SIGNED_7_BIT[1], offset=CENTER_7_BIT)
    return _part(2, address)


# A track's GS part settings: the settings of a part that no channel message carries, in the order they are sent.
# Random pan (part pan 0) is not one: it is a value of the pan, which the track's mix sends as CC10 after these.
PART_SETTINGS: dict[str, Parameter] = {
    "assign_mode": _part(1, 0x14, "choice", choices=("single", "limited_multi", "full_multi")),
    "velocity_sense_depth": _part(1, 0x1A),
    "velocity_sense_offset": _part(1, 0x1B),
    "cc1_controller": _part(1, 0x1F, high=95),
    "cc2_controller": _part(1, 0x20, high=95),
    "scale_tuning": _part(1, 0x40, "scale", low=SIGNED_7_BIT[0], high=SIGNED_7_BIT[1], offset=CENTER_7_BIT),
    **{
        name: _control(s, d)
        for s, source in enumerate(CONTROL_SOURCES)
        for d, destination in enumerate(CONTROL_DESTINATIONS)
        if (name := f"{source}_to_{destination}") not in TRACK_SETTING_OF
    },
    "eq": _part(4, 0x20, "switch"),
    "efx": _part(4, 0x22, "switch"),
}


def table_messages(table: dict[str, Parameter], chosen: dict[str, Any] | None, part: int = 0) -> list[list[int]]:
    """GS data set messages for the settings ``chosen`` of a table of parameters, in the table's order (on ``part``,
    for a part's parameters)."""
    return [parameter.message(chosen[name], part) for name, parameter in table.items() if name in (chosen or {})]


def part_messages(channel: int, settings: dict[str, Any] | None) -> list[list[int]]:
    """GS data set messages for a track's part settings on its channel, in the order of ``PART_SETTINGS``."""
    return table_messages(PART_SETTINGS, settings, gs_part(channel))


# Use for Rhythm Part: 0 plays the part as an instrument (off), 1 and 2 as drums of drum map 1 or 2; the parts of one
# drum map share its drum set (SC-8850 manual, Part Mode). Bandroom sends 1 (``drum_part_data``).
RHYTHM_PART = _part(1, 0x15, high=2)


def drum_part_data(channel: int) -> list[int]:
    """Roland GS: play this channel as a drum part (drum map 1), for a drum track off channel 10."""
    return RHYTHM_PART.message(1, gs_part(channel))


def entry_data(entry: dict[str, Any]) -> list[int]:
    """The bytes between F0 and F7 of a system exclusive entry: a reset message by name, or the bytes given."""
    return list(RESET_MESSAGES[entry["message"]]) if "message" in entry else list(entry["data"])
