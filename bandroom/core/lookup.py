"""What ``get_guide`` answers for one block of the synthesizer's settings: each setting with the values it takes, read
from the tables that check and send them, so no guide page lists them by hand.

It says what may be asked for and in which system the synthesizer runs it. What a song asked for is ``get_state``'s to
say, and what the synthesizer holds is the performed read's.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from bandroom.errors import BandroomError
from bandroom.export.effect_types import GS_INSERTION, TYPES, EffectParameter
from bandroom.export.effects import EFFECTS, FIELDS, SETTINGS, TARGETS
from bandroom.export.engine_effects import GENERATORS
from bandroom.export.exclusive_entries import DRUM_KEY, DRUM_KIT_NUMBERS, MASTER, USER_DRUM_KEY, USER_DRUM_SETS
from bandroom.export.synthesizer import PART_SYNTHESIZER, SONG_SYNTHESIZER, Setting
from bandroom.export.system_exclusive import DRUM_PART_SETTINGS, GS, PART_SETTINGS, XG, XG_PART_SETTINGS
from bandroom.midi.numbers import CENTER_7_BIT, DATA_BYTE_VALUES, SF2_GENERATOR_MSB

_IN_XG = "xg only"
_NOT_XG = "every system but xg"
_NOT_GM = "every system but gm"

_TIME = "timecents (1200 doubles the time)"
_PER_KEY = "timecents a key below key 60"
_SAMPLE = "sample points, as a note starts"
_SAMPLE_FAR = "32768 sample points, as a note starts"
_SEND = "a tenth of a percent"

# What each generator is counted in, by its number. A generator an NRPN moves but no note takes from there (its fixed key
# and velocity) is not here.
_GENERATOR_UNITS: dict[int, str] = {
    0: _SAMPLE, 1: _SAMPLE, 2: _SAMPLE, 3: _SAMPLE, 4: _SAMPLE_FAR, 12: _SAMPLE_FAR, 45: _SAMPLE_FAR, 50: _SAMPLE_FAR,
    5: "cents", 6: "cents", 7: "cents", 8: "cents", 9: "tenths of a dB", 10: "cents", 11: "cents", 13: "tenths of a dB",
    15: _SEND, 16: _SEND, 17: "a tenth of a percent, left below and right above", 89: _SEND,
    21: _TIME, 22: "cents of its rate", 23: _TIME, 24: "cents of its rate",
    25: _TIME, 26: _TIME, 27: _TIME, 28: _TIME, 29: "a tenth of a percent of decrease", 30: _TIME, 31: _PER_KEY, 32: _PER_KEY,
    33: _TIME, 34: _TIME, 35: _TIME, 36: _TIME, 37: "tenths of a dB of decrease", 38: _TIME, 39: _PER_KEY, 40: _PER_KEY,
    48: "tenths of a dB softer", 51: "semitones", 52: "cents", 56: "cents from one key to the next, 100 in a plain sound",
    62: "cents", 63: "tenths of a dB", 64: "cents", 65: "tenths of a dB", 66: _SEND, 67: _SEND, 68: _TIME, 69: _TIME, 72: "degrees", 73: "degrees",
    74: "cents", 75: "cents", 76: _TIME, 77: _TIME, 78: _TIME, 79: _TIME, 80: "a tenth of a percent of decrease", 81: _TIME, 82: _PER_KEY, 83: _PER_KEY,
    84: _TIME, 85: "tenths of a dB of decrease", 86: "tenths of a dB louder", 87: _TIME,
}  # fmt: skip
_SF2_GENERATORS = 60  # the numbers the SoundFont specification names; the ones above are this synthesizer's own

# The Sound Blaster AWE32's NRPNs, [127, n], which set a generator to a value of its own in place of the sound's: each
# generator in the order of n, and the value to write in a clip's parameters (the engine's channel/awe32_nrpn.ts). Those
# counted from 64 take the whole data entry, the others its low part alone, a fraction here.
AWE32_MSB = 127
_WAIT = "64 + ms / 512, to 23600 ms"
_LFO_RATE = "Hz / 10.75, to 10.6 Hz"
_FALL = "64 + ms / 512, to 23760 ms"
_RISE = "64 + ms / 128, to 5940 ms"
_HOLD = "64 + ms / 128, to 8191 ms"
_TO_PITCH = "64 + cents / 1200, to 1190 cents up or down"
_TO_FILTER = "64 + cents / 7200, -3600 to 3543 cents"
_SENT = "64 + percent / 50.2"
_AWE32: tuple[tuple[int, str], ...] = (
    (21, _WAIT), (22, _LFO_RATE), (23, _WAIT), (24, _LFO_RATE),
    (25, _WAIT), (26, _RISE), (27, _HOLD), (28, _FALL), (29, "percent of decrease / 96, to 95"), (30, _FALL),
    (33, _WAIT), (34, _RISE), (35, _HOLD), (36, _FALL), (37, "dB of decrease / 96, to 95"), (38, _FALL),
    (52, "64 + cents / 128"), (5, _TO_PITCH), (6, _TO_PITCH), (7, _TO_PITCH), (13, "dB / 24, to 23.8 dB"),
    (8, "octaves above 100 Hz / 6.29, to 0.992 for 7.6 kHz"), (9, "dB / 21.7, to 21.5 dB"), (10, _TO_FILTER), (11, _TO_FILTER),
    (15, _SENT), (16, _SENT),
)  # fmt: skip


def _row(setting: Any) -> dict[str, Any]:
    """A setting: the values it takes and, where its table says so, its default, what it does and what its numbers stand for."""
    if isinstance(setting, EffectParameter):
        return setting.describe()
    if isinstance(setting, Setting):  # a track's with no default of its own follows the song's
        return {"takes": setting.takes(), "default": "the song's" if setting.default is None else setting.default, "meaning": setting.meaning}
    return {"takes": setting.takes()}


def _rows(table: Mapping[str, Any]) -> dict[str, Any]:
    return {name: _row(setting) for name, setting in table.items()}


def _effect(effect: str) -> dict[str, Any]:
    out: dict[str, Any] = {"set_by": f"set_effects({effect}={{...}})", "runs_in": _IN_XG if effect.startswith(XG) else _NOT_XG}
    if effect in SETTINGS:
        return {**out, "settings": _rows(SETTINGS[effect])}
    return {
        **out,
        "settings": {**_rows(FIELDS[effect]), **({"track": {"takes": "a track's name; in a system_exclusive entry also null, for no track from there"}} if effect in TARGETS else {})},
        "types": list(TYPES[effect]),
        "read_more": f"get_guide(block='{effect}', type=...) gives a type's parameters.",
    }


def _generators() -> dict[str, Any]:
    """The generators a clip's ``parameters`` move or set, by the engine's names, which the performed read gives them by."""
    sets = {number: {"nrpn": [AWE32_MSB, n], "value": value} for n, (number, value) in enumerate(_AWE32)}
    return {
        name: {"nrpn": [SF2_GENERATOR_MSB, number], "per_1": step * DATA_BYTE_VALUES, "unit": _GENERATOR_UNITS[number],
               **({"set": sets[number]} if number in sets else {}), **({"only_here": True} if number >= _SF2_GENERATORS else {})}
        for number, (name, step) in GENERATORS.items() if number in _GENERATOR_UNITS
    }


# Each block: how it is set, the systems the synthesizer takes or runs it in, and its settings.
BLOCKS: dict[str, dict[str, Any]] = {
    **{effect: _effect(effect) for effect in EFFECTS},
    GS: {"set_by": "set_track(track, gs={...})", "runs_in": _NOT_GM, "settings": _rows({**PART_SETTINGS, **DRUM_PART_SETTINGS[GS]})},
    XG: {"set_by": "set_track(track, xg={...})", "runs_in": _NOT_GM, "settings": _rows({**XG_PART_SETTINGS, **DRUM_PART_SETTINGS[XG]})},
    "synthesizer": {
        "set_by": "set_song_info(synthesizer={...}) for the song, set_track(track, synthesizer={...}) for a track; from a place in a section on, "
                  "a system_exclusive entry of the song ({'section': 'B', 'bar': 1, 'synthesizer': {...}}) or of a track ({'section': 'B', 'bar': 1, 'settings': {'synthesizer': {...}}})",
        "runs_in": "every system of Bandroom's synthesizer; no MIDI or RMIDI file carries it",
        "song": _rows(SONG_SYNTHESIZER),
        "track": _rows(PART_SYNTHESIZER),
    },
    "generators": {
        "set_by": f"write_clips: a clip's parameters, [{{'nrpn': [{SF2_GENERATOR_MSB}, number], 'points': [...]}}]",
        "runs_in": "gs and xg",
        "values": f"{CENTER_7_BIT} leaves the sound as its soundfont has it; each 1 above or below moves it by per_1 of its unit, and a fraction by that part of it. "
                  "set: another NRPN (the Sound Blaster AWE32's), which puts a value of its own in place of the sound's; value is what to write for it, "
                  "worked out to 128ths. only_here: this synthesizer's own, which others pass over. "
                  "Not listed: 46 and 47 (a fixed key and velocity), which the synthesizer takes and no note follows.",
        "settings": _generators(),
    },
    "master": {"set_by": "set_song_info(system_exclusive=[{'section': 'A', 'bar': 1, 'master': {...}}])", "runs_in": "every system", "settings": _rows(MASTER)},
    "key_tuning": {
        "set_by": "set_song_info(system_exclusive=[{'section': 'A', 'bar': 1, 'key_tuning': {'program': 0, 'keys': [{'key': 'E4', 'cents': -14}]}}])",
        "runs_in": "every system",
        "settings": {"program": {"takes": "0-127, as get_state gives a sound's program: every track that plays it, drum kits too"},
                     "cents": {"takes": "a number, from the key's own pitch; it keeps the key's pitch from C-1 to just under a semitone above G9",
                               "meaning": "the pitch the key starts from, in place of the one key_shift and coarse_tuning move it to. Two cases still move it by coarse_tuning: "
                                          "melodic tracks with the synthesizer's pitch_based_key_shift on, and a drum track's own in XG. "
                                          "0 is the key's own pitch, not the key untuned: only a reset takes the tuning away"}},
    },
    "user_drum_set": {
        "set_by": "set_song_info(system_exclusive=[{'section': 'A', 'bar': 1, 'user_drum_set': {'set': 1, 'keys': [{'key': 38, ...}]}}])",
        "runs_in": "gs; gm2 and xg take the settings, but no drum track there plays a user set",
        "sets": {str(number): f"the drum kit at program {program}, unless a soundfont the song plays has a kit there or the track's bank_lsb is 1 (the SC-55's map)"
                 for number, program in USER_DRUM_SETS.items()},
        "settings": {**_rows(USER_DRUM_KEY),
                     "source_map": {**_row(USER_DRUM_KEY["source_map"]),
                                    "meaning": "the bank_lsb its kit is looked for with; 1 to 4 are the maps GS has, the others this synthesizer's own reach"}},
    },
    "drum_keys": {
        "set_by": "set_track(track, system_exclusive=[{'section': 'A', 'bar': 1, 'drum_keys': {'gs_map': 1, 'keys': [{'key': 46, ...}]}}]) on a drum track",
        "runs_in": _NOT_GM,
        **{kit: {"numbers": f"1-{DRUM_KIT_NUMBERS[kit]}", "settings": _rows(table)} for kit, table in DRUM_KEY.items()},
    },
}


def block_guide(block: str, kind: str | None = None) -> dict[str, Any]:
    """A block of settings, or with ``kind`` one type of an effect whose parameters are its type's."""
    if block not in BLOCKS:
        raise BandroomError("UNKNOWN_TOPIC", f"There is no block of settings {block!r}", where="block", hint=f"Blocks: {', '.join(BLOCKS)}.")
    if kind is None:
        return {"block": block, **BLOCKS[block]}
    types = TYPES.get(block)
    if types is None:
        raise BandroomError("UNKNOWN_TOPIC", f"{block} has no types with parameters of their own", where="type",
                            hint=f"get_guide(block='{block}') gives all its settings. Blocks with types: {', '.join(TYPES)}.")
    if kind not in types:
        raise BandroomError("UNKNOWN_TOPIC", f"There is no {block} type {kind!r}", where="type", hint=f"Types: {', '.join(types)}.")
    found = types[kind]
    out: dict[str, Any] = {"block": block, "type": kind, "set_by": f"set_effects({block}={{'type': '{kind}', 'parameters': {{...}}}})",
                           "runs_in": BLOCKS[block]["runs_in"], "parameters": _rows(found.parameters)}
    if block == GS_INSERTION and found.controls is not None:
        out["controls"] = {f"control{n}_source": moved or "nothing" for n, moved in enumerate(found.controls, 1)}
    return out
