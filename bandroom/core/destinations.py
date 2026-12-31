"""Where a track's messages go: a MIDI port, and one of its 16 channels.

A track keeps its own port and channel from its creation on (``port``, ``channel``, counted from 1), and no change of
another track moves it. What it holds may name another: a note, a curve and an entry placed in a section each take a
``port`` and a ``channel`` of their own, and what one leaves out follows the track's. ``setup_channels`` are the further
channels that get the track's setup too (its instrument, mix and settings at the start), as a guitar's other strings.

A destination is no part of a synthesizer. Which parts receive a channel is the receiver's; where a port's channels are
in Bandroom's synthesizer is decided by what the song sends, as it is built (``smf.Sending.offsets``): what is written and
does not play keeps its channel here (``users``), and has no place there. Bytes a creator gives as they are (``data``) name
a port, and no channel here.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import product
from typing import Any, NamedTuple

from bandroom.core.state import SETUP_CHANNELS, instrument_tracks
from bandroom.dsl.clip_fields import CURVES, FOLLOWS, ROUTE_FIELDS, Route, clip_curves, written_route
from bandroom.errors import BandroomError
from bandroom.midi.numbers import CHANNELS, DRUM_CHANNEL, PORTS

FIRST_PORT = 1  # the port of what the song's own track sends without naming one, and of a file with no port event


class Destination(NamedTuple):
    """A port, counted from 1, and a channel as its messages carry it (0-15)."""

    port: int
    channel: int

    @property
    def shown(self) -> dict[str, int]:
        """As it is written and read: both counted from 1."""
        return {"port": self.port, "channel": self.channel + 1}

    def __str__(self) -> str:
        return f"port {self.port} channel {self.channel + 1}"


def sent_to(track: dict[str, Any], route: Route) -> Destination:
    """Where something of a track goes that is written for ``route``: each of the two it leaves out is the track's own."""
    port, channel = route
    return Destination(track["port"] if port is None else port, (track["channel"] if channel is None else channel) - 1)


def routed(track: dict[str, Any], item: dict[str, Any]) -> Destination:
    """Where something a track holds goes, by the port and channel it names itself (``sent_to``)."""
    return sent_to(track, written_route(item))


def own_destination(track: dict[str, Any]) -> Destination:
    return sent_to(track, FOLLOWS)


def setup_destinations(track: dict[str, Any]) -> tuple[Destination, ...]:
    """The channels a track sets up at the song's start, its own first."""
    return tuple(dict.fromkeys((own_destination(track), *(routed(track, item) for item in track.get(SETUP_CHANNELS, [])))))


def _held(state: dict[str, Any], name: str, track: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Everything a track holds that goes to a channel and may name which (a system exclusive entry other than settings
    goes to a port as a whole). Kept material that does not play counts too, since it plays again when the song has its
    place."""
    for field in ("instrument_changes", "mode_messages", "channel_messages"):
        yield from track.get(field, [])
    yield from (entry for entry in track.get("file_events", []) if "meta" not in entry and "packet" not in entry)
    yield from (entry for entry in track.get("system_exclusive", []) if "settings" in entry)
    for entry in state["clips"].get(name, {}).values():
        yield from entry["clip"].get("notes", [])
        for field in CURVES:
            yield from (curve for _, curve in clip_curves(entry["clip"], field))


def users(state: dict[str, Any]) -> dict[Destination, list[str]]:
    """Every channel the song's tracks name, played now or not (their own and further ones, and those of single notes,
    curves and entries), each with the tracks that name it, in track order."""
    out: dict[Destination, list[str]] = {}
    for name, track in instrument_tracks(state):
        named = (routed(track, item) for item in _held(state, name, track) if any(field in item for field in ROUTE_FIELDS))
        for destination in dict.fromkeys((*setup_destinations(track), *named)):
            out.setdefault(destination, []).append(name)
    return out


def free_destination(state: dict[str, Any], *, drums: bool, port: int | None = None) -> Destination:
    """Where a new track goes when its creation names no channel: the first one nothing in the song names, of ``port``, or
    port by port. Of a port, a drum kit takes channel 10 first, where every system plays drums, and a pitched instrument
    leaves it."""
    taken = users(state)
    channels = [*([DRUM_CHANNEL] if drums else []), *(channel for channel in range(CHANNELS) if channel != DRUM_CHANNEL)]
    for number, channel in product(range(FIRST_PORT, PORTS + 1) if port is None else (port,), channels):
        if (found := Destination(number, channel)) not in taken:
            return found
    raise BandroomError("NO_FREE_CHANNEL", f"Every channel {'of every port' if port is None else f'of port {port}'} that a new track takes by itself is named already", where="channel",
                        hint="Give the channel too, to share it with what goes there" + (", or another port." if port is not None else "."))
