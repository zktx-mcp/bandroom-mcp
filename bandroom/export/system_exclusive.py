"""System exclusive messages: the reset messages a song may send by name, the Roland GS and Yamaha XG message frames,
and a track's GS and XG part settings.

A GS or XG message addresses a part of the synthesizer by a channel of the port it goes to. A track's part settings are
kept by name and addressed to each channel they are sent to when the song is exported (see ``automation.song_events``).
What the entries of a ``system_exclusive`` list send is decided in ``exclusive_entries.py``; system exclusive given as
bytes is sent exactly as given.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from bandroom.jsonutil import is_whole, whole_range
from bandroom.midi.numbers import CENTER_7_BIT, DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_BYTE_VALUES, DRUM_CHANNEL, SIGNED_7_BIT


def gs_data(address: tuple[int, int, int], values: int | list[int]) -> list[int]:
    """The bytes of a Roland GS "data set" message (device 10, model 42) for a three-byte address and its data, without
    the F0/F7 frame. The checksum makes the address and data add up to a multiple of 128."""
    body = [*address, *([values] if isinstance(values, int) else values)]
    return [0x41, 0x10, 0x42, 0x12, *body, gs_checksum(body)]


def gs_checksum(body: Sequence[int]) -> int:
    """The data byte that makes a GS message's address and data (or size) add up to a multiple of 128 with it."""
    return -sum(body) % DATA_BYTE_VALUES


# The two GS messages with a checksum, by their command byte, and the fewest bytes one has between F0 and F7: the frame and
# the address, then a data byte or a request's three-byte size, then the checksum (SC-8850 manual, DT1 and RQ1).
GS_DATA_SET, GS_REQUEST = 0x12, 0x11
_GS_SHORTEST = {GS_DATA_SET: 9, GS_REQUEST: 11}


def gs_frame(data: Sequence[int]) -> tuple[int, list[int], int] | None:
    """A whole GS message with a checksum (its bytes between F0 and F7), for any device: its command, its address with what
    follows, and the checksum it carries, right or not; None for any other bytes."""
    if len(data) < 4 or data[0] != 0x41 or data[2] != 0x42 or len(data) < _GS_SHORTEST.get(data[3], len(data) + 1):
        return None
    return data[3], list(data[4:-1]), data[-1]


# Where the parameters of a GS part start, by the high nibble of the address's second byte (the low one is the part): its
# own settings, its controllers' reach, and its tone map and effect switches (SC-8850 manual, patch part parameters). The
# bytes between are the rest of a longer parameter, where none starts. Block B has the same at 50.
GS_PART_STARTS: dict[int, frozenset[int]] = {
    0x1: frozenset({0x00, *range(0x02, 0x18), *range(0x19, 0x25), 0x2A, 0x2C, *range(0x30, 0x38), 0x40}),
    0x2: frozenset(source << 4 | destination for source in range(6) for destination in range(0x0B)),
    0x4: frozenset({0x00, 0x01, 0x20, 0x21, 0x22}),
}


def gs_part_unknown(body: Sequence[int]) -> bool:
    """Whether the address a GS data set or data request starts at (the first three bytes of ``body``) is a part's, and
    no parameter of one starts there in this map. An address of any other block is not judged."""
    starts = GS_PART_STARTS.get(body[1] >> 4) if body[0] in (0x40, 0x50) else None
    return starts is not None and body[2] not in starts


def gs_data_set(data: Sequence[int]) -> tuple[tuple[int, int, int], list[int]] | None:
    """The address and data of system exclusive bytes (between F0 and F7) that are a data set exactly as ``gs_data``
    frames one (device 10, model 42, at least one data byte and its checksum); None for any other bytes."""
    if len(data) < 9:  # the frame, the address, a data byte and the checksum
        return None
    address, values = (data[4], data[5], data[6]), list(data[7:-1])
    return (address, values) if gs_data(address, values) == list(data) else None


def xg_data(address: tuple[int, int, int], values: int | list[int]) -> list[int]:
    """The bytes of a Yamaha XG parameter change (device 10, model 4C) for a three-byte address and its data, without
    the F0/F7 frame. It has no checksum."""
    return [0x43, 0x10, 0x4C, *address, *([values] if isinstance(values, int) else values)]


GS, XG = "gs", "xg"
_FRAMES = {GS: gs_data, XG: xg_data}


def data_set(system: str, address: tuple[int, int, int], values: int | list[int]) -> list[int]:
    """The message of a system (``GS``, ``XG``) that sets ``values`` at an address, without the F0/F7 frame."""
    return _FRAMES[system](address, values)


# Reset messages, which set the whole synthesizer to a format's basic settings, that a song sends by name: their bytes
# between F0 and F7.
RESET_MESSAGES: dict[str, list[int]] = {
    "gm_on": [0x7E, 0x7F, 0x09, 0x01],  # Universal Non-Real Time: General MIDI 1 System On
    "gm2_on": [0x7E, 0x7F, 0x09, 0x03],  # the same: General MIDI 2 System On
    "gs_reset": gs_data((0x40, 0x00, 0x7F), 0x00),  # Roland GS Reset: mode set to 0
    "xg_on": xg_data((0x00, 0x00, 0x7E), 0x00),  # Yamaha XG System On
}

# The messages Bandroom's synthesizer takes as a reset in every system, and the system each leaves it in: the ones above,
# and those a song can only give as bytes, General MIDI System Off and the other mode messages of GS and XG. By a universal
# message's last byte (non-real time, General MIDI), a GS data set's address and value, and an XG parameter change's address.
GM, GM2 = "gm", "gm2"
_UNIVERSAL_RESETS = {0x01: GM, 0x02: GS, 0x03: GM2}
_GS_RESETS = {(0x40, 0x00, 0x7F, 0x00): GS, (0x40, 0x00, 0x7F, 0x7F): GM, (0x00, 0x00, 0x7F, 0x00): GS, (0x00, 0x00, 0x7F, 0x01): GS}
_XG_RESETS = ((0x00, 0x00, 0x7E), (0x00, 0x00, 0x7F))


def reset_system(data: Sequence[int]) -> str | None:
    """The system a message (its bytes between F0 and F7) puts the whole synthesizer in when it is a reset, as
    Bandroom's synthesizer reads it, for any device; None for every other message."""
    if len(data) == 4 and data[0] == 0x7E and data[2] == 0x09:
        return _UNIVERSAL_RESETS.get(data[3])
    if len(data) == 9 and data[0] == 0x41 and tuple(data[2:4]) == (0x42, 0x12):
        return _GS_RESETS.get(tuple(data[4:8]))
    if len(data) == 7 and data[0] == 0x43 and data[1] >> 4 not in (2, 3) and data[2] == 0x4C and tuple(data[3:6]) in _XG_RESETS:
        return XG
    return None


def gs_part(channel: int) -> int:
    """The GS part number of a MIDI channel (0-15): parts 1-9 are channels 1-9, part 0 is channel 10, A-F are 11-16."""
    return 0 if channel == DRUM_CHANNEL else channel + 1 if channel < DRUM_CHANNEL else channel


def gs_channel(part: int) -> int:
    """The MIDI channel (0-15) of a GS part number (0-15): the inverse of ``gs_part``."""
    return DRUM_CHANNEL if part == 0 else part - 1 if part <= DRUM_CHANNEL else part


# A part's pan that places each note at random: the value 0, which no channel pan (CC10) carries.
RANDOM_PAN = "random"


@dataclass(frozen=True)
class Parameter:
    """A parameter of Roland GS, or of Yamaha XG (``system``): its address and the values it takes.

    Kinds: "number" a whole number from ``low`` to ``high``, sent plus ``offset``; "choice" one of ``choices``, sent
    as its index plus ``offset``; "switch" true or false, sent as 1 or 0; "scale" twelve whole numbers from ``low`` to
    ``high`` (C to B), sent plus ``offset`` in one message; "pan" ``RANDOM_PAN``, sent as 0, or a whole number from
    ``low`` to ``high``. A part's parameter has 0 in the low nibble of its second address byte, where the part goes (a
    GS part's number, ``gs_part``; an XG part is its channel)."""

    address: tuple[int, int, int]
    kind: str = "number"
    low: int = DATA_BYTE_MIN
    high: int = DATA_BYTE_MAX
    offset: int = 0
    choices: tuple[str | int, ...] = ()
    system: str = GS

    def accepts(self, value: Any) -> bool:
        if self.kind == "pan" and value == RANDOM_PAN:
            return True
        if self.kind == "choice":
            return any(type(value) is type(choice) and value == choice for choice in self.choices)
        if self.kind == "switch":
            return isinstance(value, bool)
        if self.kind == "scale":
            return isinstance(value, list) and len(value) == 12 and all(is_whole(v, self.low, self.high) for v in value)
        return is_whole(value, self.low, self.high)

    def takes(self) -> str:
        """What it takes, for messages."""
        if self.kind == "pan":
            return f"{RANDOM_PAN} or {whole_range(self.low, self.high)}"
        if self.kind == "choice":
            return "one of " + ", ".join(map(str, self.choices))
        if self.kind == "switch":
            return "true or false"
        if self.kind == "scale":
            return f"twelve values, C to B, each {whole_range(self.low, self.high)}"
        return whole_range(self.low, self.high)

    def data(self, value: Any) -> list[int]:
        """The data bytes that carry ``value``."""
        if self.kind == "pan":
            return [0 if value == RANDOM_PAN else value]
        if self.kind == "choice":
            return [self.choices.index(value) + self.offset]
        if self.kind == "switch":
            return [1 if value else 0]
        if self.kind == "scale":
            return [v + self.offset for v in value]
        return [value + self.offset]

    def message(self, value: Any, part: int = 0) -> list[int]:
        """The data set message that sets it to ``value`` (on ``part``, for a part's parameter)."""
        first, second, third = self.address
        return data_set(self.system, (first, second | part, third), self.data(value))

    def value_of(self, data: list[int]) -> Any:
        """The value a data set of this parameter carries in ``data`` (its bytes after the address, as ``message``
        writes them), or None when they are not a value it takes."""
        if self.kind == "pan" and data == [0]:
            return RANDOM_PAN
        if self.kind == "choice":
            return self.choices[data[0] - self.offset] if len(data) == 1 and 0 <= data[0] - self.offset < len(self.choices) else None
        if self.kind == "switch":
            return bool(data[0]) if len(data) == 1 and data[0] in (0, 1) else None
        values = [v - self.offset for v in data]
        if self.kind == "scale":
            return values if self.accepts(values) else None
        return values[0] if len(values) == 1 and self.accepts(values[0]) else None


def _part(block: int, address: int, kind: str = "number", **takes: Any) -> Parameter:
    """A GS parameter of a part: 40 <block><part> <address>."""
    return Parameter((0x40, block << 4, address), kind, **takes)


def _xg_part(address: int, kind: str = "number", **takes: Any) -> Parameter:
    """An XG parameter of a part: 08 <channel> <address>."""
    return Parameter((0x08, 0x00, address), kind, system=XG, **takes)


# The controller settings: how far a source moves a destination of the sound (GS: 40 2x, source * 16 + destination).
CONTROL_SOURCES = ("modulation", "bend", "channel_pressure", "key_pressure", "cc1", "cc2")
CONTROL_DESTINATIONS = (
    "pitch", "filter_cutoff", "amplitude", "lfo1_rate", "lfo1_pitch", "lfo1_filter", "lfo1_amplitude",
    "lfo2_rate", "lfo2_pitch", "lfo2_filter", "lfo2_amplitude",
)  # fmt: skip
# Bend to pitch is the track's bend range, sent as registered parameter 0: the same parameter, over the same 0-24
# semitones (SC-8850 manual, RPN and the 40 2x 10 row). XG names one more so: how far the modulation wheel moves the
# pitch by its LFO is the modulation depth range (registered parameter 5).
TRACK_SETTING_OF = {"bend_to_pitch": "bend_range"}
XG_TRACK_SETTING_OF = {**TRACK_SETTING_OF, "modulation_to_lfo1_pitch": "modulation_depth_range"}


def _control(destination: str) -> dict[str, Any]:
    """What a controller setting takes: pitch in semitones (-24 to 24); filter cutoff, amplitude and the LFO rates up or
    down (-64 to 63, 0 no change); the LFO depths from 0 (none) to 127."""
    if destination == "pitch":
        return {"low": -24, "high": 24, "offset": CENTER_7_BIT}
    if destination in ("filter_cutoff", "amplitude", "lfo1_rate", "lfo2_rate"):
        return {"low": SIGNED_7_BIT[0], "high": SIGNED_7_BIT[1], "offset": CENTER_7_BIT}
    return {}


# A track's GS part settings, in the order they are sent: what no channel message does the same. ``pan`` is the pan CC10
# sets too, with the random placement CC10 has no value for; where a track gives it, it goes out after the pan of the
# track's mix (``automation.MIX``). ``poly`` is the mode the mono and poly mode messages set, without their All Notes
# Off. ``drum_map`` is one more, sent before the instrument (``drum_part_messages``).
PART_SETTINGS: dict[str, Parameter] = {
    "poly": _part(1, 0x13, "switch"),
    "assign_mode": _part(1, 0x14, "choice", choices=("single", "limited_multi", "full_multi")),
    "pan": _part(1, 0x1C, "pan", low=1),
    "velocity_sense_depth": _part(1, 0x1A),
    "velocity_sense_offset": _part(1, 0x1B),
    "cc1_controller": _part(1, 0x1F, high=95),
    "cc2_controller": _part(1, 0x20, high=95),
    "scale_tuning": _part(1, 0x40, "scale", low=SIGNED_7_BIT[0], high=SIGNED_7_BIT[1], offset=CENTER_7_BIT),
    **{
        name: _part(2, s * 16 + d, **_control(destination))
        for s, source in enumerate(CONTROL_SOURCES)
        for d, destination in enumerate(CONTROL_DESTINATIONS)
        if (name := f"{source}_to_{destination}") not in TRACK_SETTING_OF
    },
    "eq": _part(4, 0x20, "switch"),
    "efx": _part(4, 0x22, "switch"),
}

# XG's controller settings: the address of each source's first, and the destinations each source has, in address order.
_XG_CONTROLS = {"modulation": 0x1D, "bend": 0x23, "channel_pressure": 0x4D, "key_pressure": 0x53, "cc1": 0x5A, "cc2": 0x61}
_XG_DESTINATIONS = ("pitch", "filter_cutoff", "amplitude", "lfo1_pitch", "lfo1_filter", "lfo1_amplitude")

# A track's XG part settings, in the order they are sent; named as the GS ones where they set the same thing.
# ``part_mode`` is one more, sent before the instrument (``drum_part_messages``).
XG_PART_SETTINGS: dict[str, Parameter] = {
    "poly": _xg_part(0x05, "switch"),
    "assign_mode": _xg_part(0x06, "choice", choices=("single", "multi")),
    "velocity_sense_depth": _xg_part(0x0C),
    "velocity_sense_offset": _xg_part(0x0D),
    "pan": _xg_part(0x0E, "pan", low=1),
    "dry_level": _xg_part(0x11),
    "cc1_controller": _xg_part(0x59, high=95),
    "cc2_controller": _xg_part(0x60, high=95),
    **{
        name: _xg_part(first + d, **_control(destination))
        for source, first in _XG_CONTROLS.items()
        for d, destination in enumerate(_XG_DESTINATIONS)
        if (name := f"{source}_to_{destination}") not in XG_TRACK_SETTING_OF
    },
}


def table_messages(table: dict[str, Parameter], chosen: dict[str, Any] | None, part: int = 0) -> list[list[int]]:
    """The messages for the settings ``chosen`` of a table of parameters, in the table's order (on ``part``, for a
    part's parameters)."""
    return [parameter.message(chosen[name], part) for name, parameter in table.items() if name in (chosen or {})]


def part_messages(channel: int, track: dict[str, Any]) -> list[list[int]]:
    """The messages for a track's part settings on its channel: the GS ones (``gs``), then the XG ones (``xg``)."""
    return [*table_messages(PART_SETTINGS, track.get(GS), gs_part(channel)), *table_messages(XG_PART_SETTINGS, track.get(XG), channel)]


# Use for Rhythm Part: 0 plays the part as an instrument (off), 1 and 2 as drums of drum map 1 or 2; the parts of one
# drum map share its drum set (SC-8850 manual, Part Mode).
RHYTHM_PART = _part(1, 0x15, high=2)
# XG's Part Mode as a drum track uses it: 1 is drums that no drum setup message reaches, 2 and up drum setup 1 and up.
# A setup is addressed by a nibble (30-3F), so there are 16.
XG_DRUM_SETUPS = 16
XG_PART_MODES = ("drum", *(f"drum_setup{n}" for n in range(1, XG_DRUM_SETUPS + 1)))

# The settings that make a part a drum part, or an instrument's again, by the setting they are in (``gs``, ``xg``), and
# the value of each that makes it an instrument's: the one a pitched track may give.
DRUM_PART_SETTINGS: dict[str, dict[str, Parameter]] = {
    GS: {"drum_map": RHYTHM_PART},
    XG: {"part_mode": _xg_part(0x07, "choice", choices=("normal", *XG_PART_MODES))},
}
NORMAL_PART: dict[str, int | str] = {"drum_map": 0, "part_mode": "normal"}


def drum_part_data(channel: int, drum_map: int = 1) -> list[int]:
    """Roland GS: play this channel as a drum part, by drum map 1, or as an instrument's (0)."""
    return RHYTHM_PART.message(drum_map, gs_part(channel))


def chosen_drum_part(channel: int, settings: dict[str, Any]) -> list[list[int]]:
    """The messages of the GS drum map and the XG part mode that settings choose for a channel; none when they choose
    neither. The receiver may select a kit or an instrument of the part anew for one, by its numbers alone."""
    return [message for system, part in ((GS, gs_part(channel)), (XG, channel))
            for message in table_messages(DRUM_PART_SETTINGS[system], settings.get(system), part)]


def drum_part_messages(channel: int, track: dict[str, Any], *, drums: bool) -> list[list[int]]:
    """What makes a channel the kind of part a track's instrument needs, a drum kit's (``drums``) or not, before it is
    selected there: what the track chooses itself; else, where the channel starts as the other kind, which only channel 10
    does for a pitched instrument and every other for a drum kit, the GS message that turns it (``drum_part_data``)."""
    return chosen_drum_part(channel, track) or ([] if drums == (channel == DRUM_CHANNEL) else [drum_part_data(channel, int(drums))])


def drum_map_number(system: str, value: int | str) -> int:
    """The number of the drum map a part plays from once its drum part setting of ``system`` is ``value``: the one its
    message carries. The synthesizer keeps one such number for a part, whichever system's message set it, so GS's map 2
    and XG's setup 1 are one map to it, and so are GS's map 1 and XG's ``drum``."""
    parameter, = DRUM_PART_SETTINGS[system].values()
    return parameter.data(value)[0]
