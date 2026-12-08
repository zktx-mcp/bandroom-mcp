"""Comparing two MIDI files by what they mean, not how their bytes are laid out.

Two files mean the same when every track holds the same events at the same
ticks. Differences that carry no meaning are ignored: how times are split into
deltas, running status, a Note On with velocity 0 written for a Note Off, and
the order of events at the same tick when that order changes nothing.

Order at the same tick does matter within a group whose messages build on
each other, so inside each group it is compared as written:
- one channel's notes of one pitch (an Off and an On at the same tick),
- one channel's parameter-number messages (CC 6, 38, 96-101: select a
  parameter, then set it),
- one channel's other controller of one number, program, pitch bend and pressure,
- all system exclusive messages of a track (a type resets the settings sent before it),
- each kind of meta event of a track.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from bandroom.midi.read import Event, MidiFile

PARAMETER_CONTROLLERS = {6, 38, 96, 97, 98, 99, 100, 101}


@dataclass(frozen=True)
class Difference:
    track: int
    tick: int
    group: str
    left: tuple[str, ...]
    right: tuple[str, ...]

    def __str__(self) -> str:
        return f"track {self.track}, tick {self.tick}, {self.group}: {list(self.left)} != {list(self.right)}"


def group_of(event: Event) -> str:
    """The events whose order at one tick matters to each other share a group."""
    channel = f"channel {event.channel + 1}" if event.channel is not None else ""
    if event.kind in ("note_on", "note_off", "polytouch"):
        return f"{channel} note {event.get('note')}"
    if event.kind == "control_change":
        number = event.get("control")
        return f"{channel} parameter numbers" if number in PARAMETER_CONTROLLERS else f"{channel} controller {number}"
    if event.kind == "sysex":
        return "system exclusive"
    return f"{channel} {event.kind}".strip()


def describe(event: Event) -> str:
    values = ", ".join(f"{name}={_short(value)}" for name, value in event.values)
    return f"{event.kind}({values})" if values else event.kind


def compare(left: MidiFile, right: MidiFile) -> list[Difference]:
    """Every place where the two files mean something different, in time order. Empty when they mean the same."""
    out: list[Difference] = []
    if left.format != right.format or left.ticks_per_beat != right.ticks_per_beat or left.track_count != right.track_count:
        head = lambda f: (f"format {f.format}", f"ticks_per_beat {f.ticks_per_beat}", f"tracks {f.track_count}")  # noqa: E731
        out.append(Difference(-1, 0, "header", head(left), head(right)))
    a, b = _grouped(left), _grouped(right)
    for key in sorted(set(a) | set(b)):
        if a.get(key, ()) != b.get(key, ()):
            track, tick, group = key
            out.append(Difference(track, tick, group, a.get(key, ()), b.get(key, ())))
    return sorted(out, key=lambda d: (d.tick, d.track, d.group))


def _grouped(midi: MidiFile) -> dict[tuple[int, int, str], tuple[str, ...]]:
    groups: dict[tuple[int, int, str], list[Event]] = defaultdict(list)
    for event in midi.events:
        groups[(event.track, event.tick, group_of(event))].append(event)
    return {key: tuple(describe(e) for e in sorted(events, key=lambda e: e.order)) for key, events in groups.items()}


def _short(value: Any) -> str:
    if isinstance(value, tuple) and len(value) > 12:
        return f"({len(value)} bytes: {', '.join(map(str, value[:8]))}, ...)"
    return repr(value)
