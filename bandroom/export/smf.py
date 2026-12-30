"""Standard MIDI File export (SMF type 1, PPQ 480).

Track 0 is the conductor: the song's names, time and key signatures, tempo, section markers, texts, system exclusive and
effects. Every song track gets a MIDI track, which goes to the port and channel the track keeps, and to others where what
it holds names them (``core/destinations.py``), with its names, the agents that wrote it (a text meta event), its instrument
selections, its mix and settings, what it places in the sections, its curves and its notes, in the one order of
``automation.song_events``. Lyric meta events carry each note lyric on its note and each syllable of the lyrics a track sings
at the note it starts on (``lyric_events``; see ``core/lyrics.py``). A drum kit off channel 10 is made a drum part there with
a GS message, and an instrument on channel 10 an instrument's part, or as the track's drum map or part mode says.

The port what follows goes to is a port event (FF 21): each track of the file says its own after its names, and another
wherever it changes, before the whole group of events that belongs together (``_with_ports``). So it is always said: a
reader takes no port from a track's name.

A track that sends its instrument starts with its mix (volume, pan, reverb, chorus and delay sends: the instrument
family's defaults unless the track sets its own; see ``mix.py``). Nothing else is sent that the song does not say: a
section's start or end returns no value, and no pedal is added.

The song's effects, when set, are system exclusive messages at the start of the conductor track (see ``effects.py``); a
track's GS and XG part settings are system exclusive messages addressed to its channel at its start (see
``system_exclusive.py``). System exclusive and sequencer-specific events the song or a track places go out as given, or as
the messages of what an entry names (see ``exclusive_entries.py``).

What the synthesizer plays that no MIDI message carries (the bends of single keys, a choice only it has and the
synthesizer's own settings) is decided here too, and handed on beside the file (``ExportResult``).

Each MIDI track ends where the song does, or where its ``track_end`` says; one whose last event is later ends there. How
long the song lasts is its sections' (``ExportResult.end``), whatever its tracks' ends say.

The same state always produces the same bytes.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache, cached_property, partial
from itertools import zip_longest
from typing import Any, NamedTuple

import mido

from bandroom.core.destinations import FIRST_PORT, Destination, own_destination, routed, setup_destinations
from bandroom.core.layout import SECTION_MARKS, Layout, clip_label, song_layout
from bandroom.core.lyrics import FIRST_NOTE, LINE_END, Fitted, sung_on, with_line_ends
from bandroom.core.placed import PlacedNote, placed_notes
from bandroom.core.state import INSTRUMENT_AT_START, TRACK_END, body_drums, instrument_tracks, library_body, require_project, state_hash, written_patch
from bandroom.dsl.automation import POINT
from bandroom.dsl.clip_fields import KEY_BEND, written_bends
from bandroom.dsl.compile import Compiled
from bandroom.dsl.parse import PPQ, TICK_ORDER, format_position
from bandroom.export.automation import (
    AFTER, CARRIED, EFFECT, LYRIC, META, MIX, MIX_SOURCE, OPENING, SEQUENCER_SPECIFIC, SETTING, Beyond, InstrumentUse, Key, Player, Selection, Sent, Walked, exclusive_key,
    file_order, order_key, played_entries, prefix_rows, song_events,
)
from bandroom.export.effects import OWN_REVERB, effect_messages
from bandroom.export.exclusive_entries import entry_messages
from bandroom.export.messages import KeyBendCall, OwnChoice, Patch, SettingsCall, effect_message, in_file, text_meta
from bandroom.export.synthesizer import PART_SYNTHESIZER, SONG_SYNTHESIZER, synthesizer_settings
from bandroom.export.tempo import key_events, microseconds_per_quarter, signature_points, tempo_events, time_map
from bandroom.midi.numbers import CHANNELS


@dataclass(frozen=True)
class Scheduled:
    """One message of the file as the studio's dispatcher sends it (``ExportResult.schedule``): its tick, its seconds
    on the song's time map, its bytes as the file carries them (a meta event as FF, its type and its data), the track
    it comes from by its id (None for the conductor), and for the bank select and program change of an instrument use,
    that use (None for every other message). ``source``: where the message comes from, as the build decided it
    (``automation.Sent.source``), for comparing what is written with what is sent. It changes no byte. Of it, the
    performance's identity (``Performance.id``) and what the page and the engine run are given (``Performance.rows``)
    carry only whether a controller value is its track's mix level (``engine.holds_mix``). ``port``: the port it goes to,
    counted from 1 (None for what goes to none, a text), and ``offset``: where that port's channels start in Bandroom's
    synthesizer (``Sending.offsets``), whose parts its channel and its system exclusive address from there."""

    tick: int
    seconds: float
    data: bytes
    origin: int | None
    use: InstrumentUse | None = None
    source: tuple[Any, ...] | None = None
    port: int | None = None
    offset: int = 0


@dataclass(frozen=True)
class KeyBend:
    """A bend of one key (a clip's ``key_bend``), which no MIDI message carries: the file has none of it, so the
    schedule stays the file's messages one for one, and the engine takes these beside it. Its tick and seconds, as a
    ``Scheduled``'s; the schedule message it goes before, by its index (the schedule's length: after the last), where its
    track's own order puts it (after the channel's bend, before the notes); the channel, the key, the bend (-8192 to 8191
    over the bend range), its track by its id, its source, as a curve value's, and its port and where that is in the
    synthesizer, as a ``Scheduled``'s."""

    tick: int
    seconds: float
    before: int
    channel: int
    key: int
    bend: int
    origin: int
    source: tuple[Any, ...] | None = None
    port: int = FIRST_PORT
    offset: int = 0

    @property
    def part(self) -> int:
        """The channel among all of the synthesizer's."""
        return self.offset + self.channel


@dataclass(frozen=True)
class OwnMessage:
    """A message that makes a choice only Bandroom's synthesizer has (``effects.OWN_REVERB``): in a file it would claim
    a value its standard does not have, so the file has none of it and the engine takes it beside the schedule, as a
    ``KeyBend``: its tick and seconds, the schedule message it goes before, its bytes, who sends it (a track's id, None
    for the conductor), and its source, as a ``Scheduled``'s."""

    tick: int
    seconds: float
    before: int
    data: bytes
    origin: int | None
    source: tuple[Any, ...] | None = None


@dataclass(frozen=True)
class SynthesizerChange:
    """The synthesizer's own settings an entry changes at its place (``synthesizer.py``), which no MIDI message carries:
    beside the schedule, as a ``KeyBend``: its tick and seconds, the schedule message it goes before, the channel whose
    settings they are (None: the song's), the settings by name (None for a track's: it follows the song's), who sets
    them (a track's id, None for the song), its source, as a ``Scheduled``'s, and the channel's port and where that is in
    the synthesizer."""

    tick: int
    seconds: float
    before: int
    channel: int | None
    settings: dict[str, Any]
    origin: int | None
    source: tuple[Any, ...] | None = None
    port: int = FIRST_PORT
    offset: int = 0

    @property
    def part(self) -> int | None:
        """The channel among all of the synthesizer's; None for the song's settings."""
        return None if self.channel is None else self.offset + self.channel


Beside = KeyBend | OwnMessage | SynthesizerChange


@dataclass(frozen=True)
class Setup:
    """Where a track sets up its channels at the song's start (``destinations.setup_destinations``): the track by its id,
    those channels among all of the synthesizer's, and the schedule message its mix levels go before, by its index. So a
    level the track does not send, set by the person as the song plays, is taken where the song would send it, after what
    earlier tracks send the same channel and before what later ones do."""

    origin: int
    parts: tuple[int, ...]
    before: int


@dataclass
class ExportResult:
    data: bytes
    tracks: int
    notes: int
    revision: int  # the state the bytes were built from
    origins: tuple[int | None, ...] = ()  # whose each track of ``data`` is, in file order: a track's id, None for the conductor
    # Every message of ``data`` in the one order they are sent in: by tick, then the conductor and the tracks in file
    # order, then each track's own order (``automation.song_events``), its End of Track last. What the studio plays and reads.
    schedule: list[Scheduled] = field(default_factory=list)
    channels: int = CHANNELS  # how many channels the synthesizer needs for it: 16 for each port the song sends to (``Sending.offsets``)
    setups: list[Setup] = field(default_factory=list)  # where each track's mix is held at the start, in file order
    # What the engine plays and the file cannot carry: what it takes at a place among the messages, in order, and the
    # synthesizer's own settings as the song starts, the song's and each channel's (``synthesizer_settings``).
    beside: list[Beside] = field(default_factory=list)
    synthesizer: dict[str, dict[str, Any]] = field(default_factory=lambda: synthesizer_settings(None, {}))
    not_in_file: list[str] = field(default_factory=list)  # those two as the replies name them (``_not_in_file``)
    warnings: list[str] = field(default_factory=list)
    end: tuple[int, float] = (0, 0.0)  # where the song ends, its sections', in ticks and seconds: no track's end moves it


@dataclass(frozen=True)
class TrackSending:
    """What the build sends for one track. Decided once, in ``sending``: the bytes of every route and the views read
    it, and none decides it again."""

    to: Destination  # the track's own port and channel
    setup: tuple[Destination, ...]  # the channels it sets up at the start, its own first
    plays: bool  # whether it plays: notes, automation or channel messages that reach what plays
    compiled: dict[str, Compiled]  # its clips, compiled, in the sections the song plays
    placed: list[PlacedNote]  # its notes laid out on the song
    end: int | None  # where its ``track_end`` puts its end, in song ticks; None without one the song has a place for
    set_there: tuple[Destination, ...]  # the channels its ``settings`` entries set on their places
    _walk: Callable[[], Walked]

    @cached_property
    def _walked(self) -> Walked:
        return self._walk()

    @property
    def rows(self) -> list[Sent]:
        """Everything it sends, in order, but the lyrics (``lyric_events``) and its End of Track."""
        return self._walked.rows

    @cached_property
    def reaches(self) -> tuple[Destination, ...]:
        """Every channel it sends something to: the ones it sets up, its own first, then the others in their order."""
        named = ((row.port, getattr(row.message, "channel", None)) for row in self.rows if not getattr(row.message, "is_meta", False))
        others = {Destination(port, channel) for port, channel in named if port is not None and channel is not None} | set(self.set_there)
        return (*self.setup, *sorted(others.difference(self.setup)))

    @property
    def beyond(self) -> list[Beyond]:
        """Its bends wider than the bend range in force where they play, whichever track gave its channel that range."""
        return self._walked.beyond

    @property
    def stepped(self) -> list[int]:
        """Where it sends a data increment or decrement for a bend range (``automation.Walked``)."""
        return self._walked.stepped


@dataclass(frozen=True)
class Sending:
    """What the build sends, for every route alike: the one place each of these is decided."""

    revision: int
    layout: Layout
    tracks: dict[str, TrackSending]  # in track order
    _song: Callable[[Mapping[int, int]], list[Sent]]  # what the conductor track sends, given each track's own part (``_conductor``)
    _own: dict[int, Destination]  # each track's own port and channel, by its id

    @cached_property
    def offsets(self) -> dict[int, int]:
        """Where each port's 16 channels start in Bandroom's synthesizer, by port: first the ports the file sends to, the
        lowest first, each after the last, port 1 always among them, as a player of the file finds them (every one stands
        in it as a port event: ``_with_ports``); then those only the synthesizer is asked something of (a key's bend, its
        own settings, a channel set up with no message). What is written and does not play sends to none, so it moves
        nothing."""
        # which port an effect goes to does not hang on which part it plays on, which hangs on the ports
        rows = [*self._song(dict.fromkeys(self._own, 0)), *(row for sent in self.tracks.values() for row in sent.rows)]
        carried = {FIRST_PORT, *(to.port for to in self._own.values()), *(row.port for row in rows if row.port is not None and in_file(row.message))}
        beside = {*(row.port for row in rows if row.port is not None), *(to.port for sent in self.tracks.values() for to in sent.reaches)}
        return {port: n * CHANNELS for n, port in enumerate((*sorted(carried), *sorted(beside - carried)))}

    @property
    def own_parts(self) -> dict[int, int]:
        """Each instrument track's own channel among all of the synthesizer's (``part``), by the track's id: where an effect
        that names the track plays."""
        return {id_: self.part(to) for id_, to in self._own.items()}

    @cached_property
    def conductor(self) -> list[Sent]:
        """Everything the file's first track sends, in order, but its End of Track."""
        return self._song(self.own_parts)

    @property
    def channels(self) -> int:
        """How many channels the synthesizer needs: 16 for each port."""
        return len(self.offsets) * CHANNELS

    def part(self, to: Destination) -> int:
        """A channel of a port among all of the synthesizer's, counted from 0."""
        return self.offsets[to.port] + to.channel


def _selections(state: dict[str, Any], layout: Layout, track: dict[str, Any]) -> tuple[Selection, ...]:
    """Where a track selects an instrument: its own at the start, on each channel it sets up, unless it leaves that out,
    then the changes the song plays."""
    rows = [*([(0, None, track, setup_destinations(track))] if track.get(INSTRUMENT_AT_START, True) else []),
            *((at, n, change, (routed(track, change),)) for n, at, change in played_entries(layout, track.get("instrument_changes")))]
    return tuple(Selection(at, InstrumentUse(track["id"], n, holder["instrument"], body.get("soundfont") or ""), body, holder, to)
                 for at, n, holder, to in rows for body in [library_body(state, holder["instrument"])])


def sending(state: dict[str, Any], *, moves: dict[InstrumentUse, Patch] | None = None) -> Sending:
    """Decide what the song sends: where each track goes, whether it plays, and everything it sends in order. Only
    instrument tracks send: a vocal track has no channel, and its words are sent as lyric events on the instrument track
    its fit follows. ``moves``: the numbers an instrument use is sent with in place of its own, which only an RMIDI
    candidate supplies (``export_bytes``)."""
    layout = song_layout(state)
    players = []
    for name, track in instrument_tracks(state):
        body, clips = library_body(state, track["instrument"]), state["clips"].get(name, {})
        compiled = layout.compile_track(name, clips)
        players.append(Player(name, track, body, _selections(state, layout, track), tuple(sorted({entry["author"] for entry in clips.values()})), compiled,
                              placed_notes(layout, compiled, drums=body_drums(body))))

    @cache
    def walked() -> dict[int, Walked]:  # one walk of the whole song, made when something of it is read
        return song_events(layout, state.get("song") or {}, players, patches=moves or {}, patch_of=written_patch)

    return Sending(state["revision"], layout, {
        player.name: TrackSending(
            to=own_destination(player.track), setup=setup_destinations(player.track),
            plays=layout.plays(player.compiled, drums=body_drums(player.body)) or any(True for _ in played_entries(layout, player.track.get("channel_messages"))),
            compiled=player.compiled, placed=player.placed, end=end_tick(layout, player.track),
            set_there=tuple(routed(player.track, entry) for _, _, entry in played_entries(layout, player.track.get("system_exclusive")) if "settings" in entry), _walk=lambda id_=player.track["id"]: walked()[id_])
        for player in players}, partial(_conductor, state, layout), {player.track["id"]: own_destination(player.track) for player in players})


def sends_exclusive_data(state: dict[str, Any], layout: Layout) -> bool:
    """Whether the song sends a system exclusive message given as its bytes (a ``data`` entry of the song's or a
    track's ``system_exclusive``, where it plays), not something by name: bytes whose effect on the parts (which
    channel each receives, its controllers) only the synthesizer decides, at the moment it takes them. Every other
    message the build sends leaves each part receiving its own channel and sets a part's controllers only by channel
    messages, resets and the pan given to the part itself (the studio's song processor follows those: playback.js
    ``studio.mixesLive``)."""
    owners = [state.get("song") or {}, *(track for _, track in instrument_tracks(state))]
    return any("data" in entry for owner in owners for _, _, entry in played_entries(layout, owner.get("system_exclusive")))


def end_tick(layout: Layout, owner: dict[str, Any]) -> int | None:
    """Where the ``track_end`` of the song's conductor or of a track is, in song ticks; None without one, and where the
    song has no such place now."""
    end = owner.get(TRACK_END)
    return None if end is None else layout.played_tick(end, closing=True)


def bends_beyond(state: dict[str, Any]) -> dict[str, list[Beyond]]:
    """The tracks with bends written wider than the bend range in force where they play (``TrackSending.beyond``), for a
    write or a read that needs no more of what the song sends: decided by ``sending`` alone, which walks the song wherever
    one bends at all. A channel's range is what any track gave it by then, in the order the song is sent, so no track is
    judged alone and none by the range it gives."""
    bent = any(reach for name, _ in instrument_tracks(state) for entry in state["clips"].get(name, {}).values() for reach, *_ in written_bends(entry["clip"]))
    return {name: sent.beyond for name, sent in sending(state).tracks.items() if sent.beyond} if bent else {}


def export_bytes(state: dict[str, Any], *, moves: dict[InstrumentUse, Patch] | None = None) -> ExportResult:
    """One SMF and its schedule. Only an RMIDI candidate can supply moves, by actual sent use.
    Replacing a selector never changes the written body or the rest of the performance.
    """
    require_project(state)
    decided = sending(state, moves=moves)
    layout = decided.layout
    midi = mido.MidiFile(type=1, ticks_per_beat=PPQ)  # every text is bytes already (``text_meta``)
    warnings: list[str] = []
    # what each track of the file sends, with who sends it (a track's id, None for the conductor), in file order
    sent_tracks: list[tuple[int | None, list[Sent]]] = []

    def add(origin: int | None, rows: list[Sent], end: int | None, port: int) -> None:
        """One track of the file, on ``port`` where nothing it sends says another, ending where ``end`` says, else with the
        song, and no earlier than its last event."""
        last = _last_event(rows)
        ending = Sent((max(layout.end if end is None else end, last.tick if last else 0), AFTER, 0, 0, 0), mido.MetaMessage("end_of_track"))
        rows = _with_ports([*rows, ending], port)
        midi.tracks.append(_to_track([row for row in rows if in_file(row.message)]))
        sent_tracks.append((origin, rows))

    add(None, decided.conductor, end_tick(layout, state["song"]), FIRST_PORT)
    singing = sung_on(state, decided)  # the lyrics each track sings, fitted to its melody as it is sent

    note_count = 0
    for track_name, track in instrument_tracks(state):
        sent = decided.tracks[track_name]
        for section, clip in sent.compiled.items():
            entry = state["clips"][track_name][section]
            if clip.hash != entry["compiled_hash"]:
                warnings.append(f"{clip_label(track_name, section)}: compiled notes differ from when the clip was written ({entry['compiler']} -> {clip.compiler})")
        note_count += len(sent.placed)
        # in MIDI lyric events a carriage return ends a line
        lyrics = (Sent(e.key, text_meta("lyrics", e.text.replace(LINE_END, "\r")), None, e.source) for e in lyric_events(sent, singing.get(track_name, [])))
        add(track["id"], _in_order([*sent.rows, *lyrics]), sent.end, sent.to.port)

    buf = io.BytesIO()
    midi.save(file=buf)
    times = time_map(state, layout)
    schedule: list[Scheduled] = []
    beside: list[Beside] = []
    setups: list[Setup] = []
    set_up = {track["id"]: tuple(map(decided.part, decided.tracks[name].setup)) for name, track in instrument_tracks(state)}
    rank = {id_: n for n, id_ in enumerate(set_up)}  # the tracks in file order, the conductor before them

    def set_up_before(place: tuple[Any, ...] | None) -> None:
        """The setups that come before what goes next (its tick, its track's rank and its place there; None: the end)."""
        for id_ in list(set_up)[len(setups):]:
            if place is not None and place < (0, rank[id_], _MIX_PLACE):
                return
            setups.append(Setup(id_, set_up[id_], len(schedule)))

    for origin, row in file_order(sent_tracks, lambda row: row.tick):
        tick, (_, message, use, source, port) = row.tick, row
        set_up_before((tick, -1 if origin is None else rank[origin], row.key[:4]))
        at = (tick, times.seconds(tick), len(schedule))
        to = (port or FIRST_PORT, 0 if port is None else decided.offsets[port])
        if isinstance(message, KeyBendCall):
            beside.append(KeyBend(*at, message.channel, message.key, message.bend, origin, source, *to))  # type: ignore[arg-type]
        elif isinstance(message, OwnChoice):
            beside.append(OwnMessage(*at, bytes(message.message.bin()), origin, source))
        elif isinstance(message, SettingsCall):
            beside.append(SynthesizerChange(*at, message.channel, message.settings, origin, source, *to))
        else:
            schedule.append(Scheduled(tick, at[1], bytes(message.bin()), origin, use, source, port, to[1]))
    set_up_before(None)
    parts: dict[int, dict[str, Any]] = {}  # what the tracks set on each channel, a later track's over an earlier one's
    for _, track in instrument_tracks(state):
        for part in set_up[track["id"]]:
            parts[part] = {**parts.get(part, {}), **track.get("synthesizer", {})}
    settings = synthesizer_settings(state["song"].get("synthesizer"), parts)
    return ExportResult(buf.getvalue(), len(midi.tracks), note_count, decided.revision, tuple(origin for origin, _ in sent_tracks), schedule=schedule, channels=decided.channels,
                        setups=setups, beside=beside, synthesizer=settings, not_in_file=_not_in_file(state, decided, beside), end=(layout.end, times.length), warnings=[
                            *warnings,
                            *(f"{name}: from {found['from']} to {found['to']} bends are written wider than the bend range that plays there (up to {found['widest']} "
                              f"semitones in a range of {found['bend_range']}), and only the whole of the range plays"
                              for name, found in bends_beyond_range(decided).items()),
                            *(f"{name}: data increment or decrement (CC96, CC97) at {format_position(sent.stepped[0], layout.song_grid)} steps the bend range where Bandroom's "
                              "synthesizer does not: bends after it are sent for the range written, and a device that takes the steps bends further or less"
                              for name, sent in decided.tracks.items() if sent.stepped),
                            *(f"{CONDUCTOR if name is None else name}: its End of Track is at {told['at']}, with its last event, not at its track_end {told['track_end']}"
                              for name, told in unmet_ends(decided, state).items()),
                        ])


_BUILT: dict[str, ExportResult] = {}  # the last build, by the state it is of (``state_hash``)


def last_build(state: dict[str, Any]) -> ExportResult:
    """The song's build (``export_bytes``), for the performance and the reads that need all of it. The same state gives the
    same bytes, so the last one is kept by the state it is of, and what is asked again on every poll costs no build: a
    state of another work at the same revision (a backup restored, a new draft) is another state."""
    key = state_hash(state)
    if key not in _BUILT:
        built = export_bytes(state)
        _BUILT.clear()
        _BUILT[key] = built
    return _BUILT[key]


CONDUCTOR = "conductor"  # how the reads and answers name the file's first track, which carries what is the song's

_MIX_PLACE = order_key(0, MIX, ())[:4]  # where a track's mix starts in its order (``Setup.before``)


def _with_ports(rows: list[Sent], own: int) -> list[Sent]:
    """What a track of the file sends, in order, with the port events (FF 21) that say where each part of it goes: the
    track's ``own`` after its names, whatever comes next, and one wherever the port changes. An event that goes with a
    message on a port (the names of an instrument selected there) has that port itself, so a port event stands before all
    of them and never between them."""
    out: list[Sent] = []
    now: int | None = None
    for row in rows:
        if row.key[:2] != (0, OPENING):
            for port in (own if now is None else None, row.port if in_file(row.message) else None):
                if port not in (None, now):
                    now = port
                    out.append(Sent(row.key, mido.MetaMessage("midi_port", port=port - 1), None, (SETTING, "port"), port))
        out.append(row)
    return out


def _last_event(rows: list[Sent]) -> Sent | None:
    """The last message of the file among what a track sends (a lyric goes out with a note, whose end is no earlier)."""
    return next((row for row in reversed(rows) if in_file(row.message)), None)


def unmet_ends(decided: Sending, state: dict[str, Any]) -> dict[str | None, dict[str, Any]]:
    """The tracks whose ``track_end`` comes before their last event, so the file ends them at that event, by name (None
    for the song's conductor track, as a track may be called anything): the place of the end written, the place of the
    event, and what the event is."""
    out = {}
    ends: dict[str | None, Any] = {name: (sent.end, sent.rows) for name, sent in decided.tracks.items() if sent.end is not None}
    if (written := end_tick(decided.layout, state["song"])) is not None:
        ends = {None: (written, decided.conductor), **ends}
    for name, (written, rows) in ends.items():
        last = _last_event(rows)
        if last is not None and last.tick > written:
            out[name] = _unmet(written, last, decided.layout)
    return out


def _unmet(written: int, event: Sent, layout: Layout) -> dict[str, Any]:
    return {"track_end": format_position(written, layout.song_grid), "at": format_position(event.tick, layout.song_grid), "event": _described(event, layout)}


def newly_past_end(decided: Sending, state: dict[str, Any], name: str | None, before: Sending, state_before: dict[str, Any], name_before: str | None) -> dict[str, Any] | None:
    """An event a write put after the ``track_end`` a track had already (``name``; None: the song's conductor track), as
    ``unmet_ends`` tells one; None when it put none there. An end that was unmet before stays in no other write's way: what
    was after it may be edited, moved nearer and taken away. So the events after it now are held against those of their
    kind that were there before, one by one from the last on: none may be later than the one it is held against, or have
    none."""
    written, now = _past_end(decided, state, name)
    _, then = _past_end(before, state_before, name_before)
    for kind, events in now.items():
        for row, was in zip_longest(events, then.get(kind, [])):
            if row is not None and (was is None or row.tick > was.tick):
                return _unmet(written, row, decided.layout)
    return None


def _past_end(decided: Sending, state: dict[str, Any], name: str | None) -> tuple[int, dict[Any, list[Sent]]]:
    """Where a track's ``track_end`` is, and what was written that it sends after it, the last first, by kind: the starts
    of notes, their ends, the points of each curve, the entries of each list. What the build makes of what is written (a
    curve's values between its points, the tempo) is no event of its own: of each only how far it goes counts, by the last
    event. A bend sent again in another range, or the mix's pan, comes with the entry that has it sent."""
    written = end_tick(decided.layout, state["song"] if name is None else state["tracks"][name])
    found: dict[Any, dict[Any, Sent]] = {}
    if written is None:
        return 0, {}
    for row in reversed(decided.conductor if name is None else decided.tracks[name].rows):
        if row.tick <= written:
            break
        if not in_file(row.message) or row.source == MIX_SOURCE:
            continue
        field_name = None if _of_a_setting(row.source) else row.source[0]  # type: ignore[index]
        if field_name == CARRIED:
            continue
        if field_name == "curve":
            curve, laid = row.source[:4], row.source[-1]  # type: ignore[index]
            if decided.layout.by_id[curve[1]].song_tick(laid.tick) != row.tick:
                continue
            found.setdefault(curve, {}).setdefault(None, row)
            if laid.by == POINT:
                found.setdefault((*curve, POINT), {}).setdefault(row.source, row)
        elif field_name is None:
            found.setdefault(None, {}).setdefault(None, row)
        else:
            kind = (field_name, row.message.type) if field_name == "note" else field_name
            found.setdefault(kind, {}).setdefault(row.source, row)
    return written, {kind: list(events.values()) for kind, events in found.items()}


def _of_a_setting(source: tuple[Any, ...] | None) -> bool:
    """Whether a message is no written event of its own: what a setting sends, and the song's tempo and key, which the
    build makes of the marks and values of its sections (``tempo.Written``)."""
    return source is None or source[0] in (SETTING, *SECTION_MARKS) or source[0] == "section" and len(source) > 2


def _described(row: Sent, layout: Layout) -> str:
    """What an event is, by where it is written."""
    if row.source == MIX_SOURCE or _of_a_setting(row.source):
        return "one of its settings"
    field_name, *rest = row.source  # type: ignore[misc]
    if field_name == CARRIED:
        return "a bend sent again for a new bend range"
    if field_name in ("note", "curve", "section"):
        section = layout.names[rest[0]]
        what = {"note": lambda: f"notes[{rest[1]}]", "curve": lambda: rest[1], "section": lambda: "marker"}[field_name]()
        return f"{what} of section {section}"
    return f"{field_name}[{rest[0]}]"


def bends_beyond_range(decided: Sending) -> dict[str, dict[str, Any]]:
    """The tracks that bend further than the bend range in force where the bend plays (``TrackSending.beyond``), each as
    ``beyond_places`` tells it. A write of the bend or of the track's range that makes one is refused
    (``rules._check_bends``); a change of the song's form, or a reset message, can."""
    return {name: beyond_places(sent.beyond, decided.layout) for name, sent in decided.tracks.items() if sent.beyond}


def beyond_places(beyond: list[Beyond], layout: Layout) -> dict[str, Any]:
    """Bends wider than the range they play in, as the answers and reads tell them: the first and last place on the
    song's bars, the widest of the bends and the range it plays in, in semitones."""
    widest = max(beyond, key=lambda bend: abs(bend.semitones))
    return {"from": format_position(beyond[0].tick, layout.song_grid), "to": format_position(beyond[-1].tick, layout.song_grid),
            "widest": abs(widest.semitones), "bend_range": widest.bend_range}


def _not_in_file(state: dict[str, Any], decided: Sending, beside: list[Beside]) -> list[str]:
    """What the song asks of Bandroom's synthesizer that no MIDI message carries, so that a player of the file plays
    without it, each by the field that sets it: "synthesizer.gain" (the song's), "reverb.type", "system_exclusive.reverb.type"
    and "system_exclusive.synthesizer.gain" (placed in the song), "Lead.synthesizer.pan", "Lead.system_exclusive.synthesizer.pan",
    "Lead.key_bend". A setting left at what the synthesizer starts with asks for nothing."""
    placed: dict[int | None, dict[str, None]] = {}  # the settings the song's and each track's entries change, by who sets them
    for row in beside:
        if isinstance(row, SynthesizerChange):
            placed.setdefault(row.origin, {}).update(dict.fromkeys(f"system_exclusive.synthesizer.{name}" for name in row.settings))
    out = [f"synthesizer.{name}" for name, value in state["song"].get("synthesizer", {}).items() if value != SONG_SYNTHESIZER[name].default]
    out += placed.get(None, {})
    from_the_start = ((state.get("effects") or {}).get("reverb") or {}).get("type") == OWN_REVERB
    out += ["reverb.type"] if from_the_start else []
    if sum(isinstance(row, OwnMessage) for row in beside) > from_the_start:
        out.append("system_exclusive.reverb.type")
    bent = {row.origin for row in beside if isinstance(row, KeyBend)}
    for track_name, track in instrument_tracks(state):
        out += [f"{track_name}.synthesizer.{name}" for name, value in track.get("synthesizer", {}).items() if value != PART_SYNTHESIZER[name].default]
        out += [f"{track_name}.{name}" for name in placed.get(track["id"], {})]
        out += [f"{track_name}.{KEY_BEND}"] if track["id"] in bent else []
    return out


def section_marker(name: str, data: dict[str, Any]) -> str:
    """The text of the marker event at a section's start: the one it gives, else its name; "" sends none."""
    return data.get("marker", name)


def _conductor(state: dict[str, Any], layout: Layout, parts: Mapping[int, int]) -> list[Sent]:
    """What the file's first track sends, in order: what opens it, the copyright first as the SMF specification asks,
    then at each tick time signature, key, tempo, section markers, the song's own markers, cue points and texts,
    sequencer-specific events, its system exclusive and its effects in the order they must arrive, but where a
    ``tick_order`` says otherwise. ``parts``: the part each track's own channel is, by the track's id, for the effects
    that play on one track. A state with no project yet sends nothing."""
    song = state["song"]
    rows: list[Sent] = []
    if song is None:
        return rows

    def put(tick: int, kind: int, place: Any, message: Any, source: tuple[Any, ...] | None = None, **where: int) -> None:
        rows.append(Sent(order_key(tick, kind, place, **where), message, None, source))

    if "copyright" in song:
        put(0, META, (0,), text_meta("copyright", song["copyright"]), (SETTING, "copyright"), part=OPENING)
    if "sequence_number" in song:
        put(0, META, (1,), mido.MetaMessage("sequence_number", number=song["sequence_number"]), (SETTING, "sequence_number"), part=OPENING)
    put(0, META, (2,), text_meta("track_name", song["title"]), (SETTING, "title"), part=OPENING)
    if "smpte_offset" in song:
        offset = song["smpte_offset"]
        put(0, META, (3,), mido.MetaMessage(
            "smpte_offset", frame_rate=offset["frame_rate"], hours=offset["hours"], minutes=offset["minutes"],
            seconds=offset["seconds"], frames=offset["frames"], sub_frames=offset["fractional_frames"],
        ), (SETTING, "smpte_offset"), part=OPENING)
    for tick, signature, click in signature_points(state, layout):
        put(tick, META, (4, 0), mido.MetaMessage(
            "time_signature", numerator=signature.numerator, denominator=signature.denominator,
            clocks_per_click=click["clocks_per_click"], notated_32nd_notes_per_beat=click["notated_32nds_per_quarter"]), (SETTING, "time_sig"))
    for n, (tick, key, written) in enumerate(key_events(state, layout)):
        put(tick, META, (5, n), mido.MetaMessage("key_signature", key=key), written or (SETTING, "key"))
    for n, (tick, bpm, written) in enumerate(tempo_events(state, layout)):
        put(tick, META, (6, n), mido.MetaMessage("set_tempo", tempo=microseconds_per_quarter(bpm)), written or (SETTING, "tempo"))
    for section in layout.sections:  # each section's marker, then the song's own
        if marker := section_marker(section.name, section.data):
            put(section.start_tick, META, (7, -1), text_meta("marker", marker), ("section", section.id))
    for name, kind, rank in (("markers", "marker", 7), ("cue_points", "cue_marker", 8), ("texts", "text", 9)):
        for n, at, entry in played_entries(layout, song.get(name)):
            put(at, META, (rank, n), text_meta(kind, entry["text"]), (name, n), order=entry.get("tick_order", TICK_ORDER))
    for n, at, entry in played_entries(layout, song.get("sequencer_specific")):
        put(at, SEQUENCER_SPECIFIC, (n,), mido.MetaMessage("sequencer_specific", data=entry["data"]), ("sequencer_specific", n), order=entry.get("tick_order", TICK_ORDER))
    for n, at, entry in played_entries(layout, song.get("system_exclusive")):
        # an entry of effects can choose what only the synthesizer has; bytes an entry gives itself go out as given
        messages = [SettingsCall(None, entry["synthesizer"])] if "synthesizer" in entry else [
            effect_message(data) if "effects" in entry else mido.Message("sysex", data=data) for data in entry_messages(entry, parts)]
        rows += [Sent(exclusive_key(at, n, entry), message, None, ("system_exclusive", n), entry.get("port", FIRST_PORT)) for message in messages]
    for n, data in enumerate(effect_messages(state.get("effects"), parts)):
        rows.append(Sent(order_key(0, EFFECT, (n,)), effect_message(data), None, (SETTING, "effects"), FIRST_PORT))
    return _in_order([*prefix_rows(layout, song, FIRST_PORT), *rows])


def _in_order(rows: list[Sent]) -> list[Sent]:
    """What a track sends, each at its place in the track's order, those of one place as given."""
    return sorted(rows, key=lambda row: row.key)


NOTE_LYRIC, LYRICS = "note lyric", "lyrics"  # where a lyric event comes from (``LyricEvent.source``)


class LyricEvent(NamedTuple):
    """A lyric event a track sends: its place in the track's order; its text, how long what it names lasts, in ticks, and
    where it comes from: a note lyric, ("note lyric", section id, the note's index in its clip), or a syllable of lyrics the
    track guides, ("lyrics", the vocal track's name, the syllable's number). Its text is as written, each line ending one
    ``LINE_END`` (``with_line_ends``)."""

    key: Key
    text: str
    length: int
    source: tuple[Any, ...]

    @property
    def tick(self) -> int:
        return self.key[0]


def lyric_events(sent: TrackSending, sung: list[Fitted]) -> list[LyricEvent]:
    """The lyric events a track sends, from both sources, kept apart by ``source``: each note lyric on its note, and
    the onset of each syllable sung of the lyrics the track sings (``sung``, fitted to its melody as it is). Each goes
    right before the note starts at its note's ``tick_order``. The file's lyric events, and what the studio shows, in the
    order of their keys."""
    def before(n: int) -> Key:
        placed = sent.placed[n]
        return order_key(placed.start, LYRIC, n, order=placed.note.tick_order)

    out = [LyricEvent(before(n), with_line_ends(placed.note.lyric), placed.note.duration, (NOTE_LYRIC, placed.section.id, placed.note.index))
           for n, placed in enumerate(sent.placed) if placed.note.lyric is not None]
    for lyrics in sung:
        out += [LyricEvent(before(s.numbers[0] - FIRST_NOTE), with_line_ends(s.text), s.end - s.start, (LYRICS, lyrics.name, s.number)) for s in lyrics.sung]
    return out


def _to_track(rows: list[Sent]) -> mido.MidiTrack:
    track = mido.MidiTrack()
    now = 0
    for row in rows:
        track.append(row.message.copy(time=row.tick - now))
        now = row.tick
    return track
