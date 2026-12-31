"""The messages the export makes from what a song says: names and texts, instrument selections, registered and
non-registered parameters, a track's settings, mode messages and the single channel messages a track places.

What the synthesizer takes that no MIDI message carries stands among them as an object of its own (``KeyBendCall``,
``OwnChoice``, ``SettingsCall``): it keeps its place in the order and stays out of the file (``in_file``).
"""

from __future__ import annotations

from typing import Any, NamedTuple
from dataclasses import dataclass, replace
from mido.midifiles.meta import encode_variable_int

import mido

from bandroom.core.gm import instrument_name
from bandroom.core.sounds import is_soundfont_name
from bandroom.dsl.automation import bend_range_of
from bandroom.export.effects import OWN_REVERB_DATA
from bandroom.export.exclusive_entries import octave_tuning_message
from bandroom.export.system_exclusive import part_messages
from bandroom.midi.numbers import (
    BANK_SELECT, BANK_SELECT_LSB, CENTER_7_BIT, CENTER_14_BIT, CENTS_PER_SEMITONE, DATA_ENTRY, DATA_ENTRY_LSB, MODE_CONTROLLERS, NRPN, NULL_PARAMETER,
    RPN, RPN_BEND_RANGE, RPN_COARSE_TUNING, RPN_FINE_TUNING, RPN_MODULATION_DEPTH_RANGE, SF2_DIRECT_GENERATORS, SF2_GENERATOR_MSB, TEXT_META, data_entry,
    data_entry_in_128ths, split_14_bit, whole_cents,
)

Patch = tuple[int, int, int]  # program, bank MSB, bank LSB


class KeyBendCall(NamedTuple):
    """The bend of one key, among a track's messages: the channel, the key and the bend (-8192 to 8191 over the bend
    range). The engine takes it by a call of its own (``smf.KeyBend``)."""

    channel: int
    key: int
    bend: int


class OwnChoice(NamedTuple):
    """A message that makes a choice only Bandroom's synthesizer has (``smf.OwnMessage``)."""

    message: mido.Message


class SettingsCall(NamedTuple):
    """The synthesizer's own settings an entry changes (``smf.SynthesizerChange``): of a channel, or of the song (None)."""

    channel: int | None
    settings: dict[str, Any]


_NOT_MESSAGES = (KeyBendCall, OwnChoice, SettingsCall)


def in_file(message: Any) -> bool:
    """Whether something a track or the song sends is a message of the file."""
    return not isinstance(message, _NOT_MESSAGES)


@dataclass(frozen=True)
class Packet:
    """An SMF packet. Mido frames complete sysex only, so provide the exact length and status here."""
    packet: str
    data: bytes
    time: int = 0
    type = "packet"
    is_meta = is_realtime = False

    def copy(self, **fields):
        return replace(self, **fields)

    def bin(self):
        return bytes([0xF0 if self.packet == "start" else 0xF7]) + self.data

    def bytes(self):
        return [self.bin()[0], *encode_variable_int(len(self.data)), *self.data]


CHANNEL_DATA = {"aftertouch": ("value",), "polytouch": ("note", "value"), "pitchwheel": ("pitch",), "program_change": ("program",)}


def file_message(entry: dict[str, Any], channel: int):
    if entry.get("meta") == 0x21 and len(entry["data"]) == 1:
        return mido.MetaMessage("midi_port", port=entry["data"][0])
    if "meta" in entry:
        return mido.UnknownMetaMessage(entry["meta"], data=entry["data"])
    if "packet" in entry:
        return Packet(entry["packet"], bytes(entry["data"]))
    if "channel_message" in entry:
        kind = entry["channel_message"]
        return mido.Message(kind, channel=channel, **dict(zip(CHANNEL_DATA[kind], entry["data"], strict=True)))
    if "controller" in entry:
        return controller_message(channel, entry["controller"], entry["value"])
    kind = "note_on" if "note_on" in entry else "note_off"
    return mido.Message(kind, channel=channel, note=entry[kind], velocity=entry["velocity"])


def text_meta(kind: str, text: str) -> mido.UnknownMetaMessage:
    """A meta event that carries text (``TEXT_META``: a name, a text, a marker, a lyric), with its text as UTF-8 bytes.
    The bytes are decided here, once, where the event is made: the file and the schedule carry them as they are,
    whatever text encoding the MIDI library is set to while it writes or reads (mido keeps one for the whole process)."""
    return mido.UnknownMetaMessage(type_byte=TEXT_META[kind], data=text.encode("utf-8"))


def midi_instrument_name(body: dict[str, Any]) -> str:
    """The instrument name the MIDI file gives a selection where nothing else is written: the sound's name, and its
    soundfont when that is not the default one."""
    name = instrument_name(body)
    return f"{name} ({body['soundfont']})" if body.get("soundfont") else name


def selection_soundfont(text: str) -> str | None:
    """Read the trailing path written by midi_instrument_name. A path itself can contain parentheses."""
    if text.endswith(")"):
        depth = 1
        for i in range(len(text) - 2, 1, -1):
            depth += (text[i] == ")") - (text[i] == "(")
            if not depth:
                path = text[i + 1:-1]
                return path if text[i - 1] == " " and is_soundfont_name(path) else None
    return None


def controller_message(channel: int, number: int, value: int) -> mido.Message:
    return mido.Message("control_change", channel=channel, control=number, value=value)


def program_messages(channel: int, patch: Patch) -> list[mido.Message]:
    """Choose an instrument on a channel with its two bank selects and program change."""
    program, bank, bank_lsb = patch
    return [
        controller_message(channel, BANK_SELECT, bank),
        controller_message(channel, BANK_SELECT_LSB, bank_lsb),
        mido.Message("program_change", channel=channel, program=program),
    ]


def rpn_values(track: dict[str, Any], *, ranged: bool = False) -> list[tuple[int, int, int]]:
    """The registered parameters a track sets, as (parameter, data entry MSB, LSB): bend range (semitones and cents),
    fine tuning (cents as 14 bits, 8192 in tune), coarse tuning (semitones, 64 in tune) and modulation depth range
    (semitones and 128ths of one). ``ranged``: the bend range also where the track sets none, the default every channel
    starts with, for a place where the channel may hold another."""
    out: list[tuple[int, int, int]] = []
    if ranged or "bend_range" in track:
        out.append((RPN_BEND_RANGE, *divmod(whole_cents(bend_range_of(track)), CENTS_PER_SEMITONE)))
    if "fine_tuning" in track:
        out.append((RPN_FINE_TUNING, *data_entry(CENTER_14_BIT + track["fine_tuning"] * CENTER_14_BIT / CENTS_PER_SEMITONE)))
    if "coarse_tuning" in track:
        out.append((RPN_COARSE_TUNING, CENTER_7_BIT + track["coarse_tuning"], 0))
    if "modulation_depth_range" in track:
        out.append((RPN_MODULATION_DEPTH_RANGE, *data_entry_in_128ths(track["modulation_depth_range"])))
    return out


def _parameter_messages(channel: int, select: tuple[int, int], number: int, entry: list[tuple[int, int]]) -> list[mido.Message]:
    """Set a parameter: select it by the pair of controllers ``select`` (MSB first), then its data ``entry``, as
    (controller, value) in the order they are sent."""
    return [controller_message(channel, control, value) for control, value in (*zip(select, split_14_bit(number)), *entry)]


def rpn_messages(channel: int, values: list[tuple[int, int, int]]) -> list[mido.Message]:
    """Set registered parameters: select each (CC101, CC100), its data entry (CC6, CC38), then select none."""
    out: list[mido.Message] = []
    for number, msb, lsb in values:
        out += _parameter_messages(channel, RPN, number, [(DATA_ENTRY, msb), (DATA_ENTRY_LSB, lsb)])
    if out:
        out += [controller_message(channel, control, value) for control, value in zip(RPN, NULL_PARAMETER)]
    return out


def nrpn_messages(channel: int, number: int, msb: int, lsb: int | None) -> list[mido.Message]:
    """Set a non-registered parameter: select it (CC99, CC98), then its data entry MSB (CC6) and, when given, LSB (CC38).
    An NRPN selecting a SoundFont generator directly (``SF2_GENERATOR_MSB``, ``SF2_DIRECT_GENERATORS``) takes its LSB
    first, 0 for a whole value, then the MSB that applies it."""
    selector, generator = split_14_bit(number)
    if selector == SF2_GENERATOR_MSB and generator in SF2_DIRECT_GENERATORS:
        entry = [(DATA_ENTRY_LSB, lsb or 0), (DATA_ENTRY, msb)]
    else:
        entry = [(DATA_ENTRY, msb)] + ([(DATA_ENTRY_LSB, lsb)] if lsb is not None else [])
    return _parameter_messages(channel, NRPN, number, entry)


def mode_message(channel: int, entry: dict[str, Any]) -> mido.Message:
    """A channel mode message; mono_on carries how many channels, local_control whether it is on (127) or off (0)."""
    value = 127 if entry.get("on") else entry.get("channels", 0)
    return controller_message(channel, MODE_CONTROLLERS[entry["message"]], value)


def channel_message(channel: int, entry: dict[str, Any]) -> mido.Message:
    """The one message an entry of a track's ``channel_messages`` sends."""
    if "program" in entry:
        return mido.Message("program_change", channel=channel, program=entry["program"])
    if "pitch_bend" in entry:
        return mido.Message("pitchwheel", channel=channel, pitch=entry["pitch_bend"])
    return controller_message(channel, entry["controller"], entry["value"])


def settings_messages(channel: int, settings: dict[str, Any], *, ranged: bool = False, in_tune: bool = False) -> list[mido.Message]:
    """What sets ``settings`` (a track's, or an entry's of it) on its channel: the bend range and tuning among them,
    then the GS and XG part settings. ``ranged``: the bend range also where they give none (``rpn_values``);
    ``in_tune``: the octave's keys back in tune, before the part settings, whose scale tuning is to stand."""
    out = rpn_messages(channel, rpn_values(settings, ranged=ranged))
    if in_tune:
        out.append(mido.Message("sysex", data=octave_tuning_message(channel, [0] * 12)))
    return [*out, *(mido.Message("sysex", data=data) for data in part_messages(channel, settings))]


def effect_message(data: list[int]) -> mido.Message | OwnChoice:
    """An effect setting's message, kept out of the file when it chooses what only the synthesizer has."""
    message = mido.Message("sysex", data=data)
    return OwnChoice(message) if data == OWN_REVERB_DATA else message
