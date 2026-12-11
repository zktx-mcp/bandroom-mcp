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

from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Any

from bandroom.core.layout import Layout, transposed_pitch
from bandroom.dsl.compile import Compiled
from bandroom.dsl.automation import BEND_STEP, CONTROLLER_STEP, DEFAULT_BEND_RANGE, Curve, controller_rest, sample
from bandroom.export.mix import CHORUS, DELAY, PAN, REVERB, SUSTAIN, VOLUME, pedal_changes, section_lifts, track_mix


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
    drums = bool(instrument.get("drums"))
    pressed = sorted({
        pitch for occurrence in layout.occurrences for curve in automation.get(occurrence.section, ())
        if curve.kind == "key_pressure" and (pitch := transposed_pitch(curve.number, occurrence, drums=drums)) is not None
    })
    sections = (state.get("structure") or {}).get("sections", {})
    parameters: dict[int, tuple[int, int | None]] = {}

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
        if occurrence.section not in automation:
            continue
        here = automation[occurrence.section]
        grid = layout.grids[occurrence.section]
        spans = layout.spans(occurrence)
        has_notes = any(transposed_pitch(note.pitch, occurrence, drums=drums) is not None for note in compiled[occurrence.section].notes)
        if mix.pedal and has_notes and not any(c.kind == "controller" and c.number == SUSTAIN for c in here):
            lifts = section_lifts(sections[occurrence.section], grid)
            changes = []
            for span in spans:
                if span.pass_ is None:
                    changes.extend(row.start for row in span.rows)
                else:
                    first, end = grid.bar_start(span.from_bar), grid.bar_start(span.to_bar + 1)
                    changes.extend(span.start_tick + tick - first for tick in lifts if first <= tick < end)
            for tick, value in pedal_changes(changes, at + occurrence.ticks):
                out.controllers[(tick, SUSTAIN)] = value
                out.pedalled = True
        for curve in here:
            number = curve.number
            if curve.kind == "key_pressure":
                number = transposed_pitch(number, occurrence, drums=drums)
                if number is None:
                    continue
            points = _sample_midi(curve, out.bend_range)
            ticks = list(points)
            start_value = (
                defaults.get(number, controller_rest(number)) if curve.kind == "controller"
                else parameters.get(number) if curve.kind == "parameter"
                else 0
            )
            for span in spans:
                if span.pass_ is None:
                    continue
                first, end = grid.bar_start(span.from_bar), grid.bar_start(span.to_bar + 1)
                at_first = bisect_right(ticks, first)
                local = [(tick, points[tick]) for tick in ticks if first <= tick < end]
                if span.pass_ > 1 and first not in points:
                    value = points[ticks[at_first - 1]] if at_first else start_value
                    if value is not None:
                        local.insert(0, (first, value))
                for tick, value in local:
                    at = span.start_tick + tick - first
                    if curve.kind == "controller":
                        out.controllers[at, number] = value
                    elif curve.kind == "bend":
                        out.bends[at] = value
                    elif curve.kind == "pressure":
                        out.pressures[at] = value
                    elif curve.kind == "key_pressure":
                        out.key_pressures[at, number] = value
                    else:
                        out.parameters[at, number] = parameters[number] = value
    return out


def _sample_midi(curve: Curve, bend_range: float) -> dict[int, Any]:
    """Quantize source samples, then keep the final value at each tick."""
    values = {}
    for tick, value in sample(curve, BEND_STEP if curve.kind == "bend" else CONTROLLER_STEP):
        if curve.kind == "bend":
            whole = max(-8192, min(8191, round(value / bend_range * 8192))) if value else 0
        elif curve.fine:
            fine = min(16383, round(value * 128))
            whole = (fine >> 7, fine & 127)
        elif curve.kind == "parameter":
            whole = (round(value), None)
        else:
            whole = round(value)
        values[tick] = whole
    out = {}
    last = None
    for tick, value in values.items():
        if value != last:
            out[tick] = value
            last = value
    return out
