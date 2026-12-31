"""The mix each track starts with in the exported MIDI: channel volume, pan,
reverb send, chorus send and delay send (CC94, the GS delay).

For a sound of a General MIDI soundfont the starting values come from its
General MIDI family, so a song does not come out dry, centered and all at one
level; any other pitched sound starts at the synthesizer's own (``UNMARKED``).
A track's own mix settings replace them. They are ordinary controller events; a DAW can change
or delete them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bandroom.dsl.automation import MIX_CONTROLLERS
from bandroom.core.gm import family
from bandroom.core.state import INSTRUMENT_AT_START, body_drums
from bandroom.midi.numbers import CENTER_7_BIT

# A track's mix levels by name, in order, each with the controller that carries it: the controllers the one
# declaration marks as mix levels (``dsl.automation.CONTROLLERS``).
MIX_LEVELS = MIX_CONTROLLERS


@dataclass(frozen=True)
class Mix:
    volume: int
    pan: int
    reverb: int
    chorus: int | None = None  # no chorus message unless the track sets one
    delay: int | None = None  # no delay message unless the track sets one

    def settings(self) -> dict[str, int]:
        """The levels as a track reports them; a chorus or delay send never set is 0."""
        return {name: getattr(self, name) or 0 for name in MIX_LEVELS}

    def levels(self) -> dict[int, int]:
        """The levels the track starts with, by controller (``MIX_LEVELS``); a chorus or delay send never set sends none."""
        return {number: level for name, number in MIX_LEVELS.items() if (level := getattr(self, name)) is not None}


DRUMS = Mix(volume=96, pan=CENTER_7_BIT, reverb=25)

# One entry per General MIDI family (program // 8).
_FAMILIES = (
    Mix(100, CENTER_7_BIT, 45),  # piano
    Mix(84, 84, 65),  # chromatic percussion
    Mix(84, 54, 50),  # organ
    Mix(88, 40, 40),  # guitar
    Mix(100, CENTER_7_BIT, 10),  # bass
    Mix(92, 60, 60),  # solo strings
    Mix(86, CENTER_7_BIT, 70),  # ensemble
    Mix(88, 72, 60),  # brass
    Mix(90, 58, 55),  # reed
    Mix(96, CENTER_7_BIT, 55),  # pipe
    Mix(92, CENTER_7_BIT, 45),  # synth lead
    Mix(80, CENTER_7_BIT, 70),  # synth pad
    Mix(80, CENTER_7_BIT, 60),  # synth effects
    Mix(88, 50, 50),  # ethnic
    Mix(90, 76, 45),  # percussive
    Mix(80, CENTER_7_BIT, 40),  # sound effects
)

# Instruments that sit somewhere else than the rest of their family.
_PROGRAMS = {
    40: Mix(92, 50, 60),  # violin
    41: Mix(92, 58, 60),  # viola
    42: Mix(92, 76, 60),  # cello
    43: Mix(94, 84, 55),  # contrabass
    46: Mix(88, 38, 65),  # harp
    47: Mix(96, 72, 65),  # timpani
    52: Mix(84, CENTER_7_BIT, 75),  # choir
    60: Mix(88, 48, 65),  # french horn
}


# A sound not chosen from a General MIDI soundfont: its program number says nothing of what it is, so it starts at the
# values the synthesizer itself starts a channel with, sent so a channel used before does not keep other ones.
UNMARKED = Mix(100, CENTER_7_BIT, 40)


def mix_for(instrument: dict[str, Any]) -> Mix:
    if body_drums(instrument):
        return DRUMS
    if not instrument.get("general_midi"):
        return UNMARKED
    program = instrument["program"]
    return _PROGRAMS.get(program) or _FAMILIES[family(program)]


def sends_default_mix(track: dict[str, Any]) -> bool:
    """A file supplies its own controller events, even when it selects an opening patch."""
    return "file_track" not in track and track.get(INSTRUMENT_AT_START, True)


def start_levels(instrument: dict[str, Any], own: dict[str, int] | None, *, selected: bool) -> dict[int, int]:
    """The levels a track sends at its start, by controller: its own ones, and, where it sends its instrument there too
    (``selected``), the instrument's defaults for the others. The ones it leaves out stay whatever the channel has."""
    return track_mix(instrument, own).levels() if selected else {number: own[name] for name, number in MIX_LEVELS.items() if name in (own or {})}  # type: ignore[index]


def track_mix(instrument: dict[str, Any], own: dict[str, int] | None) -> Mix:
    """The instrument's default mix with the track's own levels on top."""
    base = mix_for(instrument)
    own = own or {}
    return Mix(**{name: own.get(name, getattr(base, name)) for name in MIX_LEVELS})
