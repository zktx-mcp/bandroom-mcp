"""What a track sends besides its notes: controller values, pitch bend, channel and key pressure, and NRPN values over the song.

One place works this out, so the MIDI file and the studio always agree.

Values are laid down in order, a later one replacing an earlier one at the same
tick: the track's mix at the start, each section's reset to the defaults, the
automatic pedal, then the automation written in the clips.

The reset comes at the start of every section, whether the track has a clip
there or not, so a section sounds the same wherever it plays and whatever came
before it. NRPN values are the exception: a parameter's resting value depends
on the synthesizer, so a parameter keeps its last value until a clip sets it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bandroom.core.layout import Layout
from bandroom.dsl.compile import Compiled
from bandroom.dsl.automation import BEND_STEP, CONTROLLER_STEP, DEFAULT_BEND_RANGE, controller_rest, sample
from bandroom.export.mix import CHORUS, DELAY, PAN, REVERB, SUSTAIN, VOLUME, chord_starts, pedal_changes, track_mix


@dataclass
class Automation:
    controllers: dict[tuple[int, int], int] = field(default_factory=dict)  # (tick, controller) -> value
    bends: dict[int, int] = field(default_factory=dict)  # tick -> -8192..8191
    pressures: dict[int, int] = field(default_factory=dict)  # tick -> 0..127
    key_pressures: dict[tuple[int, int], int] = field(default_factory=dict)  # (tick, pitch) -> 0..127
    parameters: dict[tuple[int, int], tuple[int, int | None]] = field(default_factory=dict)  # (tick, NRPN) -> data entry MSB, LSB or None
    bend_range: int | float = DEFAULT_BEND_RANGE
    written: set[int] = field(default_factory=set)  # the controllers the clips write
    pedalled: bool = False  # the sustain pedal was added automatically somewhere


def track_automation(state: dict[str, Any], track: dict[str, Any], instrument: dict[str, Any], layout: Layout, compiled: dict[str, Compiled]) -> Automation:
    """``compiled`` holds the track's clips, compiled, by section (``Layout.compile_track``)."""
    mix = track_mix(instrument, track.get("mix"))
    defaults = {VOLUME: mix.volume, PAN: mix.pan, REVERB: mix.reverb}
    if mix.chorus is not None:
        defaults[CHORUS] = mix.chorus
    if mix.delay is not None:
        defaults[DELAY] = mix.delay
    out = Automation(bend_range=track.get("bend_range", DEFAULT_BEND_RANGE))
    out.controllers = {(0, number): value for number, value in defaults.items()}

    automation = {section: clip.curves for section, clip in compiled.items()}
    out.written = {c.number for found in automation.values() for c in found if c.kind == "controller" and c.number is not None}
    uses_bend = any(c.kind == "bend" for found in automation.values() for c in found)
    uses_pressure = any(c.kind == "pressure" for found in automation.values() for c in found)
    pressed = sorted({c.number for found in automation.values() for c in found if c.kind == "key_pressure" and c.number is not None})
    chords = (state.get("structure") or {}).get("chords") or {}

    def reset(at: int) -> None:
        """Every controller the track uses anywhere back to its default, and bend and pressure to rest."""
        for number in sorted(out.written):
            out.controllers[(at, number)] = defaults.get(number, controller_rest(number))
        if uses_bend:
            out.bends[at] = 0
        if uses_pressure:
            out.pressures[at] = 0
        for pitch in pressed:
            out.key_pressures[(at, pitch)] = 0

    for occurrence in layout.occurrences:
        at = occurrence.start_tick
        reset(at)  # every section starts clean, whether or not the track has a clip there
        if occurrence.name not in automation:
            continue
        here = automation[occurrence.name]
        # The pedal holds notes: a section where the track plays none gets no pedal.
        if mix.pedal and compiled[occurrence.name].notes and not any(c.kind == "controller" and c.number == SUSTAIN for c in here):
            changes = [at + t for t in chord_starts(chords.get(occurrence.name), occurrence.bars, layout.grids[occurrence.name])]
            for tick, value in pedal_changes(changes, at + occurrence.ticks):
                out.controllers[(tick, SUSTAIN)] = value
                out.pedalled = True
        for curve in here:
            last: int | None = None
            for tick, value in sample(curve, BEND_STEP if curve.kind == "bend" else CONTROLLER_STEP):
                if curve.kind == "bend":
                    # no bend is the rest whatever the range, a range of 0 included
                    whole = max(-8192, min(8191, round(value / out.bend_range * 8192))) if value else 0
                elif curve.fine:  # the data entry MSB and LSB together, in 128ths of a step
                    whole = min(16383, round(value * 128))
                else:
                    whole = round(value)
                if whole == last:
                    continue
                last = whole
                if curve.kind == "controller" and curve.number is not None:
                    out.controllers[(at + tick, curve.number)] = whole
                elif curve.kind == "bend":
                    out.bends[at + tick] = whole
                elif curve.kind == "key_pressure" and curve.number is not None:
                    out.key_pressures[(at + tick, curve.number)] = whole
                elif curve.kind == "parameter" and curve.number is not None:
                    out.parameters[(at + tick, curve.number)] = (whole >> 7, whole & 127) if curve.fine else (whole, None)
                else:
                    out.pressures[at + tick] = whole
    return out
