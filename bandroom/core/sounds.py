"""The sounds a soundfont offers: presets by program and bank, and drum kits.

A soundfont (SF2, or SF3 with compressed samples) lists its presets in its
``phdr`` chunk: a name, a program number, a bank, then an end marker. Bank 128
holds drum kits; any other bank is a variation of the General MIDI program at
the same number (bank 0 is the General MIDI sound itself). The bytes come from
whoever read the file.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any

from bandroom.core.gm import PROGRAMS
from bandroom.errors import BandroomError

DRUM_BANK = 128  # where a soundfont keeps its drum kits
PRESET_RECORD = struct.Struct("<20sHHHIII")  # a phdr record: name, program, bank, first zone, library, genre, morphology
PRESET_BANK_AT = struct.calcsize("<20sH")  # where the bank (two bytes, little-endian) starts in a record


@dataclass(frozen=True)
class Sound:
    name: str
    program: int
    bank: int  # 0 for the General MIDI sound, another number for a variation; DRUM_BANK for a drum kit

    @property
    def drums(self) -> bool:
        return self.bank == DRUM_BANK


def parse_presets(phdr: bytes) -> list[Sound]:
    """The presets in a ``phdr`` chunk's data, without its end marker, in program and bank order."""
    if len(phdr) % PRESET_RECORD.size:
        raise BandroomError("BAD_SOUNDFONT", "The soundfont's preset list is cut short")
    out = []
    for i in range(0, len(phdr) - PRESET_RECORD.size, PRESET_RECORD.size):  # the last record only marks the end
        raw, program, bank, *_ = PRESET_RECORD.unpack_from(phdr, i)
        name = raw.split(b"\0", 1)[0].decode("latin-1").strip()
        if program < 128 and (bank < 128 or bank == DRUM_BANK):
            out.append(Sound(name, program, bank))
    return sorted(set(out), key=lambda s: (s.drums, s.program, s.bank, s.name))


def sound_list(sounds: list[Sound], *, program: int | None = None, search: str | None = None) -> dict[str, Any]:
    """What the tools report. Without a filter: how many sounds there are, which programs have variations, and the
    drum kits (the 128 General MIDI sounds are in the guide). With ``program`` or ``search``: every matching sound."""
    def row(s: Sound) -> dict[str, Any]:
        if s.drums:
            return {"name": s.name, "program": s.program, "drum_kit": True}
        return {"name": s.name, "program": s.program, "bank": s.bank, "general_midi": PROGRAMS[s.program]}

    if program is not None or search:
        found = [s for s in sounds if (program is None or s.program == program) and (not search or search.lower() in s.name.lower())]
        return {"sounds": [row(s) for s in found]}
    variations = [s for s in sounds if 0 < s.bank < DRUM_BANK]
    return {
        "general_midi_sounds": sum(1 for s in sounds if s.bank == 0),
        "variations": len(variations),
        "programs_with_variations": sorted({s.program for s in variations}),
        "drum_kits": [{"name": s.name, "program": s.program} for s in sounds if s.drums],
    }


def find_sound(sounds: list[Sound], name: str, *, drums: bool) -> Sound | None:
    """A sound by its name in the soundfont, ignoring case; drum kits only for a drum track."""
    wanted = name.strip().lower()
    return next((s for s in sounds if s.drums == drums and s.name.lower() == wanted), None)
