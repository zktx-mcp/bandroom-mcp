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

What else is sent that acts on the lanes (``Turn``) is worked out last, in the
order it is sent: a bend is carried in the bend range in force where it plays,
and sent again where that range changes under it (``_carry_bends``); a pan the
track's part is given goes after the return to the mix's pan at its tick, and
holds until the next pan sent (``_part_pan``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, NamedTuple

from bandroom.core.layout import RETURN, Layout, curve_events
from bandroom.dsl.compile import Compiled
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, FILL, bend_range_of, bend_value, controller_rest
from bandroom.dsl.clip_fields import BEND, BENDS, CONTROLLER, KEY_BEND, KEY_PRESSURE, KEYED, PARAMETER, PRESSURE
from bandroom.export.mix import MIX_LEVELS, pedal_changes, section_lifts, track_mix

# The controllers that carry a track's mix levels (``MIX_LEVELS``).
MIX_LEVEL_CONTROLLERS = frozenset(MIX_LEVELS.values())
from bandroom.core.state import body_drums
from bandroom.export.exclusive_entries import OCTAVE_TUNING
from bandroom.export.system_exclusive import GM, GS, XG
from bandroom.midi.numbers import PAN, PORTAMENTO_CONTROL, SUSTAIN

# Where a message that acts on a track's lanes goes among the track's others at one tick (``smf.event_order``): a reset
# message sent before them, the track's own reset of all controllers, its settings, the lanes' values, and a reset
# message of a track after it in the file.
RESET, CONTROLLERS_RESET, SETTINGS, _LANES, LATER_RESET = range(5)


class Turn(NamedTuple):
    """Something sent that acts on a track's lanes: its tick, its step at the tick (``RESET`` ... ``LATER_RESET``); for
    settings, what an entry gives ({}: the track's own) and the entry's index in its list (-1: the track's own, which
    open it); for a reset message, the system it puts the synthesizer in (``system_exclusive.reset_system``)."""

    tick: int
    step: int
    settings: dict[str, Any] = {}
    entry: int = -1
    system: str = ""


class Beyond(NamedTuple):
    """A written bend wider than the bend range in force where it plays: its tick, the bend and the range in semitones,
    its source (``Automation.sources``), and whether the track gives that range (``given``) or a reset message left the
    synthesizer's. The channel carries the whole of the range there."""

    tick: int
    semitones: float
    bend_range: int | float
    source: tuple[Any, ...]
    given: bool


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
    beyond: list[Beyond] = field(default_factory=list)  # the bends wider than the range they play in
    # the ticks where the track's part is given a pan: a value of ``controllers`` that only returns the pan to the mix
    # goes out before it there, not after
    pan_ahead: set[int] = field(default_factory=set)
    # where an entry takes back the pan an earlier one gave the part, to the mix's: (tick, the entry's index) -> value
    pan_returns: dict[tuple[int, int], int] = field(default_factory=dict)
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


class _Range(NamedTuple):
    """A bend range in force on a track's channel from a place on: its tick and step, its semitones, and whether the
    track gives it (``Beyond.given``)."""

    tick: int
    step: int
    semitones: int | float
    given: bool


def _bend_ranges(own: int | float, turns: list[Turn]) -> list[_Range]:
    """The bend range in force on a track's channel from the start and from each place a message sets it: the track's
    own, what an entry gives, and after a reset message the synthesizer's until an entry gives another. What a tick's
    messages leave before its lanes counts, not what they pass through."""
    held: dict[tuple[int, int], _Range] = {}
    for turn in turns:
        if turn.step in (RESET, LATER_RESET):
            step = max(turn.step, SETTINGS)
            held[(turn.tick, step)] = _Range(turn.tick, step, DEFAULT_BEND_RANGE, False)
        elif turn.step == SETTINGS and (not turn.settings or "bend_range" in turn.settings):
            held[(turn.tick, SETTINGS)] = _Range(turn.tick, SETTINGS, turn.settings.get("bend_range", own), True)
    return list(held.values())


def _in_order(turns: list[Turn]) -> list[Turn]:
    """What acts on a track's lanes in the order it is sent, opened by the track's own settings."""
    return sorted([Turn(0, SETTINGS), *turns], key=lambda turn: turn[:2])


def still_set(turns: list[Turn]) -> dict[int, dict[str, Any]]:
    """What stands of the settings a track's entries gave, where each entry of {} comes, by that entry's index: of the
    settings a track has a value of without setting one (the bend range, the octave's tuning and the synthesizer's
    own), those given since the start or the last such entry that nothing sent since took over. A reset message ends
    all but the synthesizer's own, which no message resets. The GS scale tuning is written where the octave's tuning
    is, so it takes over from it, but in General MIDI 1, which takes no part setting."""
    out: dict[int, dict[str, Any]] = {}
    standing: dict[str, Any] = {}
    system = GS
    for turn in _in_order(turns):
        if turn.step in (RESET, LATER_RESET):
            standing, system = {name: value for name, value in standing.items() if name == "synthesizer"}, turn.system
        elif turn.step == SETTINGS and not turn.settings:
            out[turn.entry], standing = standing, {}
        elif turn.step == SETTINGS:
            if "scale_tuning" in turn.settings.get(GS, {}) and system != GM:
                standing.pop(OCTAVE_TUNING, None)
            standing |= {name: turn.settings[name] for name in ("bend_range", OCTAVE_TUNING) if name in turn.settings}
            if "synthesizer" in turn.settings:
                standing["synthesizer"] = {**standing.get("synthesizer", {}), **turn.settings["synthesizer"]}
    return out


def narrowest_range(track:dict[str, Any], turns: list[Turn]) -> int | float:
    """The narrowest bend range in force anywhere on a track's channel: no bend within it is ever too wide."""
    return min(held.semitones for held in _bend_ranges(bend_range_of(track), _in_order(turns)))


def _carry_bends(out: Automation, turns: list[Turn], ranges: list[_Range]) -> None:
    """The bends of a track whose bend range changes, laid in semitones, as its channel carries them (``bend_value``):
    each in the range in force where it plays. A range that changes under a bend that stands would move its pitch, so
    the bend is sent again there, in the new range, with the source it has; nothing that ended is: a bend of the channel
    ends every key's own, and a reset message or a reset of all controllers ends them all. One wider than its range is
    told (``Automation.beyond``)."""
    bends, key_bends, sources = dict(out.bends), dict(out.key_bends), out.sources
    ends, widens, bends_all, bends_key = range(4)  # what a step does, in the order of one tick's step
    steps: list[tuple[int, int, int, int, Any]] = [
        *((turn.tick, turn.step, ends, 0, None) for turn in turns if turn.step != SETTINGS),
        *((held.tick, held.step, widens, 0, held) for held in ranges),
        *((tick, _LANES, bends_all, 0, value) for tick, value in bends.items()),
        *((tick, _LANES, bends_key, pitch, value) for (tick, pitch), value in key_bends.items()),
    ]
    in_force = ranges[0]
    channel: tuple[float, tuple[Any, ...]] = (0, ())  # the bend that stands, and its source
    keys: dict[int, tuple[float, tuple[Any, ...]]] = {}
    sent: int | None = None  # the channel's bend as last sent in this range

    def send(tick: int, pitch: int | None, semitones: float, source: tuple[Any, ...]) -> int:
        carried = bend_value(semitones, in_force.semitones)
        if pitch is None:
            out.bends[tick] = carried
        else:
            out.key_bends[(tick, pitch)] = carried
        sources[(BEND if pitch is None else KEY_BEND, tick, pitch)] = source
        if abs(semitones) > in_force.semitones:
            out.beyond.append(Beyond(tick, semitones, in_force.semitones, source, in_force.given))
        return carried

    for tick, _, does, pitch, value in sorted(steps, key=lambda step: step[:4]):
        if does == ends:
            channel, sent = (0, ()), None
            keys.clear()
        elif does == widens:
            same, in_force = value.semitones == in_force.semitones, value
            if same:
                continue
            sent = None
            if tick in bends:
                continue  # a bend of the channel written here takes over from all of them
            if channel[0]:
                sent = send(tick, None, *channel)
            for key, (semitones, source) in keys.items():
                if (semitones or channel[0]) and (tick, key) not in key_bends:
                    send(tick, key, semitones, source)
        elif does == bends_all:
            source = sources[(BEND, tick, None)]
            channel = (value, source)
            if source[0] == "curve" and source[-1].by == FILL and bend_value(value, in_force.semitones) == sent:
                del out.bends[tick], sources[(BEND, tick, None)]  # a filled step that moves nothing is not placed (``curve_events``)
                continue
            keys.clear()
            sent = send(tick, None, value, source)
        else:
            source = sources[(KEY_BEND, tick, pitch)]
            keys[pitch] = (value, source)
            send(tick, pitch, value, source)


def _part_pan(out: Automation, turns: list[Turn], own: dict[str, Any], mix_pan: int) -> None:
    """The pan the track's part is given (``gs.pan``, ``xg.pan``) beside the pan its channel is sent, which set one
    thing: the later holds. Only at the tick the part's is given does a value that returns the pan to the mix go before
    it (``Automation.pan_ahead``): there the song says both, and the part's is the one it writes. The track's own
    settings coming back (an entry of {}) end a pan an earlier entry gave: by the part's own where the track gives one,
    else by the mix's (``Automation.pan_returns``), and only where that pan still holds, so a curve's stays. The mix's
    is a level of the channel, sent on it as the mix always is; which part receives the channel is not followed here.
    General MIDI 1 takes none for a part, so there is none to end."""
    def gives(settings: dict[str, Any]) -> bool:
        return any("pan" in settings.get(system, {}) for system in (GS, XG))

    given = {turn.tick for turn in turns if turn.step == SETTINGS and gives(turn.settings or own)}
    steps: list[tuple[int, int, int, Turn | None]] = [(turn.tick, turn.step, turn.entry, turn) for turn in turns if turn.step != CONTROLLERS_RESET]
    for tick, number in out.controllers:
        if number == PAN:
            ahead = tick in given and holds_mix_level(PAN, out.sources[(CONTROLLER, tick, PAN)])
            if ahead:
                out.pan_ahead.add(tick)
            steps.append((tick, SETTINGS, -2, None) if ahead else (tick, _LANES, 0, None))
    holds, system = False, GS  # whether an entry's or the track's own pan of the part holds, and the system it is sent to
    for tick, step, entry, turn in sorted(steps, key=lambda step: step[:3]):
        if turn is None:
            holds = False
        elif step != SETTINGS:
            holds, system = False, turn.system
        elif gives(turn.settings or own):
            holds = system != GM
        elif holds and not turn.settings:
            holds = False
            out.pan_returns[(tick, entry)] = mix_pan


def track_automation(state: dict[str, Any], track: dict[str, Any], instrument: dict[str, Any], layout: Layout, compiled: dict[str, Compiled],
                     turns: list[Turn]) -> Automation:
    """``compiled`` holds the track's clips, compiled, by section (``Layout.compile_track``); ``turns`` what else of the
    song acts on its lanes. A curve sends what ``curve_events`` gives: all of it, each value as MIDI carries it."""
    turns = _in_order(turns)
    ranges = _bend_ranges(bend_range_of(track), turns)
    # one range that reaches every bend carries each the same wherever it plays; else (None) the bends are laid in
    # semitones and carried last, where each one's range is known
    widest = max((abs(value) for clip in compiled.values() for curve in clip.curves if curve.kind in BENDS for _, value in curve.points), default=0)
    one_range = ranges[0].semitones if len({held.semitones for held in ranges}) == 1 and widest <= ranges[0].semitones else None
    mix = track_mix(instrument, track.get("mix"))
    defaults = mix.levels()

    def rest_of(number: int) -> int:
        """Where a controller the track uses rests: its mix level, else its own resting value."""
        return defaults.get(number, controller_rest(number))

    out = Automation()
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
            for tick, value, laid in curve_events(curve, occurrence, layout.end, rest, one_range):
                lay(curve.kind, tick, lane, value, ("curve", occurrence.id, curve.kind, curve.number, curve.place, laid))
                if curve.kind == PARAMETER:
                    parameters[number] = value
    if one_range is None:
        _carry_bends(out, turns, ranges)
    _part_pan(out, turns, track, defaults[PAN])
    return out
