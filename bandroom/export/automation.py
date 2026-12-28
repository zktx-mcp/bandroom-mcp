"""What a track sends besides its notes: controller values, pitch bend, channel and key pressure, and NRPN values over the song.

One place works this out, so the MIDI file and the studio always agree.

Values are laid down in order, a later one replacing an earlier one at the same
tick: the track's mix at the start, each section's reset to the defaults, the
automatic pedal, then the automation written in the clips.

The reset comes at the start of every section, whether the track has a clip
there or not, so a section sounds the same wherever it plays and whatever came
before it. NRPN values are an exception: a parameter's resting value depends
on the synthesizer, so a parameter keeps its last value until a clip sets it.
Portamento Control (CC84) is the other: one message affects only the next
note, so it holds no value to reset.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bandroom.core.layout import RETURN, Layout, curve_events
from bandroom.dsl.compile import Compiled
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, bend_range_of, controller_rest
from bandroom.dsl.clip_fields import BEND, CONTROLLER, KEY_BEND, KEY_PRESSURE, KEYED, PARAMETER, PRESSURE
from bandroom.export.mix import MIX_LEVELS, pedal_changes, section_lifts, track_mix

# The controllers that carry a track's mix levels (``MIX_LEVELS``).
MIX_LEVEL_CONTROLLERS = frozenset(MIX_LEVELS.values())
from bandroom.core.state import body_drums
from bandroom.midi.numbers import PORTAMENTO_CONTROL, SUSTAIN


@dataclass
class Automation:
    controllers: dict[tuple[int, int], int] = field(default_factory=dict)  # (tick, controller) -> value
    bends: dict[int, int] = field(default_factory=dict)  # tick -> -8192..8191
    # (tick, pitch) -> -8192..8191: the bend of one key, which no MIDI message carries. The engine takes it by a call of
    # its own (``smf.KeyBend``), after the channel's bend at the same tick, which ends every key's own.
    key_bends: dict[tuple[int, int], int] = field(default_factory=dict)
    pressures: dict[int, int] = field(default_factory=dict)  # tick -> 0..127
    key_pressures: dict[tuple[int, int], int] = field(default_factory=dict)  # (tick, pitch) -> 0..127
    parameters: dict[tuple[int, int], tuple[int, int | None]] = field(default_factory=dict)  # (tick, NRPN) -> data entry MSB, LSB or None
    bend_range: int | float = DEFAULT_BEND_RANGE
    written: set[int] = field(default_factory=set)  # the controllers the clips write
    pedalled: bool = False  # the sustain pedal was added automatically somewhere
    # where each value above comes from, by (kind, tick, number: the controller, the pitch of a key pressure or a key's
    # bend, the NRPN; None for bend and pressure), written by the same step that lays the value, so the one that wins a tick names it:
    # ("mix",), ("reset", occurrence id), ("pedal", occurrence id), or ("curve", occurrence id, the curve's kind and
    # number, its place in the clip (``Curve.place``), where its value was laid: ``Laid``, as ``curve_events`` keeps it
    # with the value). Not sent and no part of the sound: it is for comparing what is written with what is sent
    # (``Scheduled.source``).
    sources: dict[tuple[str, int, int | None], tuple[Any, ...]] = field(default_factory=dict)

    @property
    def pedalled_without_curve(self) -> bool:
        """Whether the sustain pedal is added automatically somewhere and no clip the track compiles has a sustain
        curve (one turns the automatic pedal off in its clip, a point kept but not played included). One indication
        for the whole track: it does not tell which occurrence's pedal is the automatic one."""
        return self.pedalled and SUSTAIN not in self.written


def holds_mix_level(controller: int, source: tuple[Any, ...] | None) -> bool:
    """Whether a value a track sends for ``controller``, laid with ``source`` (``Automation.sources``), is the track's
    mix level for it: the value that moves with the track's mix (``track_mix``) and with nothing else. So it is for a
    mix level's controller (``MIX_LEVEL_CONTROLLERS``) where the mix is laid at the start, where a section's reset lays
    the controller's rest (``rest_of``: its mix level), and where a curve's later pass returns to that rest before the
    curve's first point (a return that reads no sample, ``Occurrence.lay``), also where that value is carried over
    skipped bars, as it keeps its source there. A value a curve point, a fill or a hold lays is the curve's."""
    if controller not in MIX_LEVEL_CONTROLLERS or source is None:
        return False
    if source[0] in ("mix", "reset"):
        return True
    return source[0] == "curve" and source[-1].by == RETURN and source[-1].tick is None


def track_automation(state: dict[str, Any], track: dict[str, Any], instrument: dict[str, Any], layout: Layout, compiled: dict[str, Compiled]) -> Automation:
    """``compiled`` holds the track's clips, compiled, by section (``Layout.compile_track``). A curve sends what
    ``curve_events`` gives: all of it, each value as MIDI carries it."""
    mix = track_mix(instrument, track.get("mix"))
    defaults = mix.levels()

    def rest_of(number: int) -> int:
        """Where a controller the track uses rests: its mix level, else its own resting value."""
        return defaults.get(number, controller_rest(number))

    out = Automation(bend_range=bend_range_of(track))
    lanes = {CONTROLLER: out.controllers, BEND: out.bends, KEY_BEND: out.key_bends, PRESSURE: out.pressures, KEY_PRESSURE: out.key_pressures,
             PARAMETER: out.parameters}

    def lay(kind: str, at: int, number: int | None, value: Any, source: tuple[Any, ...]) -> None:
        """A value of a lane from a tick on, and where it comes from: a later one at the same tick replaces both."""
        lanes[kind][at if number is None else (at, number)] = value
        out.sources[(kind, at, number)] = source

    for number, value in defaults.items():
        lay(CONTROLLER, 0, number, value, ("mix",))

    automation = {section: clip.curves for section, clip in compiled.items()}
    out.written = {c.number for found in automation.values() for c in found if c.kind == CONTROLLER and c.number is not None}
    uses_bend = any(c.kind == BEND for found in automation.values() for c in found)
    uses_pressure = any(c.kind == PRESSURE for found in automation.values() for c in found)
    drums = body_drums(instrument)
    keyed = {
        (curve.kind, pitch) for occurrence in layout.occurrences if occurrence.section in compiled
        for curve, pitch, outside in layout.standing(compiled[occurrence.section], occurrence, drums=drums).curves
        if curve.kind in KEYED and not outside
    }
    # A bend of the whole channel ends every key's own, so only a track that never sends one ends them key by key: the
    # MIDI file, which has none of them, gets no bend for them either.
    rested = sorted((kind, pitch) for kind, pitch in keyed if kind == KEY_PRESSURE or not uses_bend)
    sections = (state.get("structure") or {}).get("sections", {})
    parameters: dict[int, tuple[int, int | None]] = {}

    def reset(at: int, source: tuple[Any, ...]) -> None:
        """Every controller the track uses anywhere back to its default (but Portamento Control, which holds none),
        and bend and pressure to rest."""
        for number in sorted(out.written - {PORTAMENTO_CONTROL}):
            lay(CONTROLLER, at, number, rest_of(number), source)
        if uses_bend:
            lay(BEND, at, None, 0, source)
        if uses_pressure:
            lay(PRESSURE, at, None, 0, source)
        for kind, pitch in rested:
            lay(kind, at, pitch, 0, source)

    for occurrence in layout.occurrences:
        at = occurrence.start_tick
        reset(at, ("reset", occurrence.id))  # every section starts clean, whether or not the track has a clip there
        if occurrence.section not in automation:
            continue
        here = automation[occurrence.section]
        standing = layout.standing(compiled[occurrence.section], occurrence, drums=drums)
        grid = layout.grids[occurrence.section]
        spans = layout.spans(occurrence)
        if mix.pedal and standing.plays_notes and not any(c.kind == CONTROLLER and c.number == SUSTAIN for c in here):
            lifts = section_lifts(sections[occurrence.section], grid)
            changes = []
            for span in spans:
                if span.pass_ is None:
                    changes.extend(row.start for row in span.rows)
                else:
                    first, end = span.source
                    changes.extend(span.song_tick(tick) for tick in lifts if first <= tick < end)
            for tick, value in pedal_changes(changes, at + occurrence.ticks):
                lay(CONTROLLER, tick, SUSTAIN, value, ("pedal", occurrence.id))
                out.pedalled = True
        for curve, number, outside in standing.curves:
            if outside:
                continue
            rest = (
                rest_of(number) if curve.kind == CONTROLLER
                else parameters.get(number) if curve.kind == PARAMETER
                else 0
            )
            lane = None if curve.kind in (BEND, PRESSURE) else number
            for tick, value, laid in curve_events(curve, occurrence, layout.end, rest, out.bend_range):
                lay(curve.kind, tick, lane, value, ("curve", occurrence.id, curve.kind, curve.number, curve.place, laid))
                if curve.kind == PARAMETER:
                    parameters[number] = value
    return out
