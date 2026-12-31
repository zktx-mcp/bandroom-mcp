"""The sounds a soundfont offers: presets by program and bank, and drum kits.

A soundfont (SF2, or SF3 with compressed samples) lists its presets in its
``phdr`` chunk: a name, a program number, a bank, then an end marker. Bank 128
holds drum kits; any other bank is a variation of the sound at the same number
(bank 0). Nothing in the file says whether those numbers mean the General MIDI
instruments: that is the person's to say (``soundfont.general_midi``). The bytes
come from whoever read the file.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from bandroom.core.gm import PROGRAMS
from bandroom.dsl.parse import pitch_name
from bandroom.errors import BandroomError
from bandroom.midi.numbers import DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_BYTES

SOUNDFONT_SUFFIXES = (".sf2", ".sf3", ".dls")
DRUM_BANK = 128  # where a soundfont keeps its drum kits
PRESET_RECORD = struct.Struct("<20sHHHIII")  # a phdr record: name, program, bank, first zone, library, genre, morphology


@dataclass(frozen=True)
class Sound:
    name: str
    program: int
    bank: int  # 0 for the program's own sound, another number for a variation; DRUM_BANK for a drum kit
    bank_lsb: int = 0

    @property
    def drums(self) -> bool:
        return self.bank == DRUM_BANK

    @property
    def numbers(self) -> dict[str, Any]:
        """The sound as an instrument given by its numbers (``core.tracks``): a drum kit by its program, any other
        sound by its program and bank. Numbers given for an instrument name this sound when they agree with each of
        these; a drum kit's is the drum flag, not bank 128."""
        return {"program": self.program, "drums": self.drums, **({} if self.drums else {"bank": self.bank}),
                **({"bank_lsb": self.bank_lsb} if self.bank_lsb else {})}


def has_soundfont_suffix(name: str) -> bool:
    """Whether a file name ends as a soundfont's does, in any case."""
    return name.lower().endswith(SOUNDFONT_SUFFIXES)


def is_visible_path(name: str) -> bool:
    """Whether ``name``, a path inside the project's ``resources/`` (a soundfont's, or a voicebank's) with
    '/' between folders and nothing else (a backslash is a character of a name, as macOS and Linux allow), has no part
    empty or hidden (a part that starts with '.', which also leaves out '.' and '..', so a path never leaves the
    folder). A folder that is not is not looked into. It judges the path as written only: whether anything is there,
    and whether it can be read, is for whoever reads the folder."""
    return all(part and not part.startswith(".") for part in name.split("/"))


def is_soundfont_name(name: str) -> bool:
    """Whether ``name`` is a soundfont's path inside ``resources/``: a visible path (``is_visible_path``) with a
    soundfont's suffix. The one rule: what is stored is judged by it, and so is what is listed
    (``soundfont.soundfont_folder``, which also looks into visible folders only), so a path the tools offer can be
    chosen and a path they take can be found. Whether the file is there and can be read is told apart."""
    return is_visible_path(name) and has_soundfont_suffix(name)


def soundfont_text(raw: bytes) -> str:
    """Text a soundfont stores (a preset's name, an INFO field): up to its first zero byte, as Latin-1, without white
    space at either end."""
    return raw.split(b"\0", 1)[0].decode("latin-1").strip()


def preset_records(phdr: bytes) -> Iterator[tuple[int, tuple[Any, ...]]]:
    """Each record of a ``phdr`` chunk's data but the last, which only marks the end: where it starts in the data,
    and its fields (``PRESET_RECORD``)."""
    for at in range(0, len(phdr) - PRESET_RECORD.size, PRESET_RECORD.size):
        yield at, PRESET_RECORD.unpack_from(phdr, at)


def parse_presets(phdr: bytes) -> list[Sound]:
    """The presets in a ``phdr`` chunk's data, without its end marker, in program and bank order."""
    # SF2 §7.2: whole records, at least one preset and the record that ends the list
    if len(phdr) % PRESET_RECORD.size or len(phdr) < 2 * PRESET_RECORD.size:
        raise BandroomError("BAD_SOUNDFONT", "The soundfont's preset list is cut short")
    # SF2 §7.2: the first PHDR at an address is active, regardless of
    # display order. Equal names at different addresses remain distinct.
    active: dict[tuple[int, int], Sound] = {}
    for _, (raw, program, bank, *_) in preset_records(phdr):
        name = soundfont_text(raw)
        if program in DATA_BYTES and (bank in DATA_BYTES or bank == DRUM_BANK):
            active.setdefault((program, bank), Sound(name, program, bank))
    return sorted(active.values(), key=lambda s: (s.drums, s.program, s.bank, s.name))


def matching(sounds: list[Sound], program: int | None, search: str | None) -> list[Sound]:
    """The sounds at ``program`` and with ``search`` in their names, each where it is given."""
    return [s for s in sounds if (program is None or s.program == program) and (not search or search.lower() in s.name.lower())]


Keys = list[list[Any]]  # the keys at which a sound has a zone, one that names a sample, as the engine finds them: rows [lowest, highest, [[velocity, velocity], ...]]


def sound_list(sounds: list[Sound], *, general_midi: bool, program: int | None = None, search: str | None = None,
               keys: list[Keys | None] | None = None) -> dict[str, Any]:
    """What the tools report, always by the soundfont's own names. Without a filter: the sound at each program number,
    which programs have variations, and the drum kits. With ``program`` or ``search``: every matching sound
    (``matching``), and, with ``keys`` (the engine's, one for each of them), the keys at which it has a zone, a kit's by
    number. The General MIDI name of a program stands beside its sound only for a General MIDI soundfont
    (``general_midi``): nothing in another one says what its programs are."""
    def row(s: Sound) -> dict[str, Any]:
        base = {"name": s.name, "program": s.program, **({"bank_lsb": s.bank_lsb} if s.bank_lsb else {})}
        if s.drums:
            return {**base, "drum_kit": True}
        return {**base, "bank": s.bank, **({"general_midi": PROGRAMS[s.program]} if general_midi else {})}

    def ranges(s: Sound, rows: Keys | None) -> list[dict[str, Any]] | None:
        key = (lambda number: number) if s.drums else pitch_name
        whole = [[DATA_BYTE_MIN + 1, DATA_BYTE_MAX]]  # every velocity a note has
        return None if rows is None else [{"from": key(low), "to": key(high), **({} if spans == whole else {"velocities": spans})} for low, high, spans in rows]

    if program is not None or search:
        found = matching(sounds, program, search)
        return {"sounds": [{**row(s), **({} if keys is None else {"keys": ranges(s, keys[i])})} for i, s in enumerate(found)]}
    variations = [s for s in sounds if not s.drums and (s.bank or s.bank_lsb)]
    at_number: dict[int, Sound] = {}  # the sound each program number picks (``core.tracks``): the first there, in bank order
    for s in sounds:
        if not s.drums:
            at_number.setdefault(s.program, s)
    return {
        "sounds": [row(s) for s in at_number.values()],
        "variations": len(variations),
        "programs_with_variations": sorted({s.program for s in variations}),
        "drum_kits": [{"name": s.name, "program": s.program, **({"bank_lsb": s.bank_lsb} if s.bank_lsb else {})} for s in sounds if s.drums],
    }


def find_sound(sounds: list[Sound], name: str) -> Sound | None:
    """A sound by its name in the soundfont. ``name`` is the instrument's text as `tracks.instrument_text` reads it.
    A sound spelled exactly so comes before any spelled so but for case (SF2 keeps presets apart by their numbers, not
    their names, so "Air" and "AIR" are two sounds); at each, a pitched sound before a drum kit, and the first listed."""
    wanted = name.lower()
    for spelled in (lambda s: s.name == name, lambda s: s.name.lower() == wanted):
        for drums in (False, True):
            found = next((s for s in sounds if s.drums == drums and spelled(s)), None)
            if found is not None:
                return found
    return None
