"""What the entries of a ``system_exclusive`` list send: bytes as given, or something named, whose bytes are made here.

A named entry says what it sets, at its place in a section, and its messages are made when the song is exported: they sit in
the MIDI file and in what the studio plays as any other message does. One entry may send several.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import replace
from math import floor
from typing import Any

from bandroom.export.effects import effect_messages
from bandroom.export.synthesizer import Setting
from bandroom.export.system_exclusive import DRUM_PART_SETTINGS, GS, RESET_MESSAGES, XG, XG_DRUM_SETUPS, XG_PART_MODES, Parameter, drum_map_number
from bandroom.midi.numbers import CENTER_7_BIT, CENTER_14_BIT, CENTS_PER_SEMITONE, DATA_BYTE_MAX, DRUM_CHANNEL, SIGNED_7_BIT, data_entry, split_14_bit

# What an entry of the song's list may be, and of a track's, by its one field that says so. The synthesizer has one of
# each thing the song's alone name, whichever track plays, so a track does not set them by name. The song's
# ``synthesizer`` settings are what no message carries, so that entry sends none (``smf.SynthesizerChange``); a track's
# are among its ``settings``.
SONG_ENTRIES = ("message", "effects", "master", "key_tuning", "user_drum_set", "synthesizer", "data")
TRACK_ENTRIES = ("message", "settings", "drum_keys", "data")

# --- the whole synthesizer's level, balance and tuning: Universal Real Time Device Control -----------------------------

MASTER: dict[str, Setting] = {
    "volume": Setting("whole", 16383, "the level of everything", low=0, high=16383),
    "balance": Setting("whole", 0, "moves everything left (below 0) or right", low=-CENTER_14_BIT, high=CENTER_14_BIT - 1),
    "fine_tuning": Setting("number", 0, "tunes everything but drums, in cents", low=-CENTS_PER_SEMITONE, high=CENTS_PER_SEMITONE),
    "coarse_tuning": Setting("whole", 0, "moves the keys of everything but drums, in semitones", low=SIGNED_7_BIT[0], high=SIGNED_7_BIT[1]),
}


def _master_messages(chosen: dict[str, Any]) -> list[list[int]]:
    carried = {
        "volume": lambda value: split_14_bit(int(value)),
        "balance": lambda value: split_14_bit(CENTER_14_BIT + int(value)),
        "fine_tuning": lambda value: data_entry(CENTER_14_BIT + value * CENTER_14_BIT / CENTS_PER_SEMITONE),
        "coarse_tuning": lambda value: (CENTER_7_BIT + int(value), 0),
    }
    out = []
    for number, name in enumerate(MASTER, 1):  # the order of the messages' own numbers, 1 to 4
        if name in chosen:
            msb, lsb = carried[name](chosen[name])
            out.append([0x7F, 0x7F, 0x04, number, lsb, msb])
    return out


# --- the pitch of single keys: MIDI Tuning Standard, Single Note Tuning Change (real time) ------------------------------

_FRACTIONS = 16384  # a semitone in the steps its two bytes count
KEY_TUNING_TOP = DATA_BYTE_MAX + 1 - 2 / _FRACTIONS  # the highest pitch a change can give: the next is "no change"


def _key_tuning_messages(tuning: dict[str, Any]) -> list[list[int]]:
    changes = []
    for row in tuning["keys"]:
        steps = floor((row["key"] + row["cents"] / CENTS_PER_SEMITONE) * _FRACTIONS + 0.5)
        semitone, fraction = divmod(min(steps, int(KEY_TUNING_TOP * _FRACTIONS)), _FRACTIONS)
        changes.append([row["key"], semitone, *split_14_bit(fraction)])
    return [[0x7F, 0x7F, 0x08, 0x02, tuning["program"], len(some), *(byte for change in some for byte in change)]
            for some in (changes[at:at + DATA_BYTE_MAX] for at in range(0, len(changes), DATA_BYTE_MAX))]


# --- the pitch of the octave's twelve keys on one channel: MIDI Tuning Standard, Scale/Octave Tuning, 2-byte form (real
# time, so it moves the notes that sound) ---------------------------------------------------------------------------------

# A track's setting an entry gives: C to B in cents. GS's ``scale_tuning`` sets the same table of the synthesizer, by
# fewer cents and not in General MIDI 1; the later one holds.
OCTAVE_TUNING = "octave_tuning"
OCTAVE_TUNING_CENTS = (-CENTS_PER_SEMITONE, CENTS_PER_SEMITONE - 1)
_CHANNEL_BYTES = ((14, 2), (7, 7), (0, 7))  # the message's three channel bytes: the first channel of each and how many


def octave_tuning_message(channel: int, cents: list[int]) -> list[int]:
    """The message that tunes the octave's keys on one channel. A value is 14 bits over 100 cents either way, sent as the
    first step that reaches its cents: the synthesizer keeps the whole cents a step has reached."""
    channels = [1 << channel - first if first <= channel < first + count else 0 for first, count in _CHANNEL_BYTES]
    steps = (CENTER_14_BIT - -value * CENTER_14_BIT // CENTS_PER_SEMITONE for value in cents)
    return [0x7F, 0x7F, 0x08, 0x09, *channels, *(byte for step in steps for byte in split_14_bit(step))]


# --- single keys of drum kits: GS user drum sets, GS and XG drum setups ------------------------------------------------

# A key of a user drum set: which sound it plays, by the kit's own numbers and the key there, and how. GS: 21
# <set><parameter> <key>. Each set with the program, counted from 0, that selects it as a drum kit.
USER_DRUM_SETS = {1: 64, 2: 65}
USER_DRUM_KEY: dict[str, Parameter] = {
    "source_map": Parameter((0x21, 0x0A, 0x00)),
    "source_program": Parameter((0x21, 0x0B, 0x00)),
    "source_key": Parameter((0x21, 0x0C, 0x00)),
    "pitch": Parameter((0x21, 0x01, 0x00), low=-60, high=67, offset=60),
    "level": Parameter((0x21, 0x02, 0x00)),
    "pan": Parameter((0x21, 0x04, 0x00)),
    "to_reverb": Parameter((0x21, 0x05, 0x00)),
    "to_chorus": Parameter((0x21, 0x06, 0x00)),
    "to_delay": Parameter((0x21, 0x09, 0x00)),
    "assign_group": Parameter((0x21, 0x03, 0x00)),
    "note_off": Parameter((0x21, 0x07, 0x00), "switch"),
    "note_on": Parameter((0x21, 0x08, 0x00), "switch"),
}

# A key of the kit a drum track plays, by the drum map (GS: 41 <map><parameter> <key>, the parameters a user drum set's
# key has beside its sound) or the drum setup (XG: 3<setup> <key> <parameter>) its part plays from. The key's pitch,
# level, pan and sends are non-registered parameters too, which a clip's ``parameters`` write for one part over time; a
# map or a setup writes them for every part that plays from it, in every system but General MIDI 1.
DRUM_KEY: dict[str, dict[str, Parameter]] = {
    "gs_map": {name: replace(parameter, address=(0x41, *parameter.address[1:])) for name, parameter in USER_DRUM_KEY.items() if not name.startswith("source_")},
    "xg_setup": {
        "pitch_coarse": Parameter((0x30, 0x00, 0x00), low=SIGNED_7_BIT[0], high=SIGNED_7_BIT[1], offset=CENTER_7_BIT, system=XG),
        "pitch_fine": Parameter((0x30, 0x00, 0x01), low=SIGNED_7_BIT[0], high=SIGNED_7_BIT[1], offset=CENTER_7_BIT, system=XG),
        "level": Parameter((0x30, 0x00, 0x02), system=XG),
        "pan": Parameter((0x30, 0x00, 0x04), system=XG),
        "to_reverb": Parameter((0x30, 0x00, 0x05), system=XG),
        "to_chorus": Parameter((0x30, 0x00, 0x06), system=XG),
        "to_variation": Parameter((0x30, 0x00, 0x07), system=XG),
        "assign_group": Parameter((0x30, 0x00, 0x03), system=XG),
        "note_off": Parameter((0x30, 0x00, 0x09), "switch", system=XG),
        "note_on": Parameter((0x30, 0x00, 0x0A), "switch", system=XG),
    },
}
DRUM_KIT_NUMBERS = {"gs_map": 2, "xg_setup": XG_DRUM_SETUPS}  # how many of each there are, counted from 1


def _on_key(parameter: Parameter, value: Any, number: int, key: int) -> list[int]:
    """The message that sets one parameter of one key, in the ``number``-th (from 1) set, map or setup."""
    first, second, third = parameter.address
    address = (first, second | (number - 1) << 4, key) if parameter.system == GS else (first | number - 1, key, third)
    return replace(parameter, address=address).message(value)


def _key_messages(table: dict[str, Parameter], number: int, keys: list[dict[str, Any]]) -> list[list[int]]:
    """Each key's settings, key by key as given, each key's in the table's order."""
    return [_on_key(parameter, row[name], number, row["key"]) for row in keys for name, parameter in table.items() if name in row]


# --- entries ------------------------------------------------------------------------------------------------------------


def shared_address(entry: dict[str, Any]) -> tuple[str, int] | None:
    """What an entry writes that any number of tracks can play from, as its kind and number: a drum map ("gs_map") or
    drum setup ("xg_setup"), a user drum set, or the key tuning of a program; None for an entry that writes none."""
    if "drum_keys" in entry:
        return next((kit, entry["drum_keys"][kit]) for kit in DRUM_KEY if kit in entry["drum_keys"])
    if "user_drum_set" in entry:
        return "user_drum_set", entry["user_drum_set"]["set"]
    return ("key_tuning", entry["key_tuning"]["program"]) if "key_tuning" in entry else None


def written_drum_map(kind: str, number: int) -> int:
    """The drum map a ``drum_keys`` entry writes for its kind and number (``shared_address``), by the one number the
    synthesizer keeps for both kinds (``drum_map_number``)."""
    return drum_map_number(GS, number) if kind == "gs_map" else drum_map_number(XG, XG_PART_MODES[number])


def drum_maps(channels: Collection[int], track: dict[str, Any], *, xg_on: bool) -> set[int]:
    """The drum maps a drum track that sends to ``channels`` can play from as it is written, by the same numbers: the ones
    its settings choose, its entries' too, and where its own settings choose none, the one its part starts on: map 1,
    which channel 10 has and another channel is given (``system_exclusive.drum_part_messages``), and on channel 10 also
    drum setup 1, which an XG System On puts it on (``xg_on``: the song sends one by name). What a reset later in the song
    puts a part with a choice of its own back on, and what another track sends to the same channel, is not among them: the
    performed read has that."""
    own, *entries = [[drum_map_number(system, settings[system][name]) for system, table in DRUM_PART_SETTINGS.items() for name in table if name in settings.get(system, {})]
                     for settings in (track, *(entry["settings"] for entry in track.get("system_exclusive", []) if "settings" in entry))]
    starts = own or [drum_map_number(GS, 1), *([drum_map_number(XG, XG_PART_MODES[1])] if xg_on and DRUM_CHANNEL in channels else [])]
    return {*starts, *(number for chosen in entries for number in chosen)} - {0}  # 0: an instrument's part, which plays from none


def entry_messages(entry: dict[str, Any], parts: Mapping[int, int]) -> list[list[int]]:
    """The bytes between F0 and F7 of each message an entry sends, in order. ``parts``: the part each track's own channel
    is, by the track's id, for the effects that play on one track. A track's ``settings`` are more than system exclusive,
    so ``messages.settings_messages`` makes them."""
    if "synthesizer" in entry:
        return []
    if "message" in entry:
        return [list(RESET_MESSAGES[entry["message"]])]
    if "effects" in entry:
        return effect_messages(entry["effects"], parts)
    if "master" in entry:
        return _master_messages(entry["master"])
    if "key_tuning" in entry:
        return _key_tuning_messages(entry["key_tuning"])
    if "user_drum_set" in entry:
        return _key_messages(USER_DRUM_KEY, entry["user_drum_set"]["set"], entry["user_drum_set"]["keys"])
    if "drum_keys" in entry:
        kit = next(name for name in DRUM_KEY if name in entry["drum_keys"])
        return _key_messages(DRUM_KEY[kit], entry["drum_keys"][kit], entry["drum_keys"]["keys"])
    return [list(entry["data"])]
