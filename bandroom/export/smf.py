"""Standard MIDI File export and the common performance schedule.

Track 0 is the conductor: the song's names, time and key signatures, tempo, section markers, texts, system exclusive and
effects. A new instrument gets a MIDI track, which goes to the port and channel the track keeps, and to others where what
it holds names them (``core/destinations.py``), with its names, the agents that wrote it (a text meta event), its instrument
selections, its mix and settings, what it places in the sections, its curves and its notes, in the one order of
``automation.song_events``. Lyric meta events carry each note lyric on its note and each syllable of the lyrics a track sings
at the note it starts on (``lyric_events``; see ``core/lyrics.py``). A drum kit off channel 10 is made a drum part there with
a GS message, and an instrument on channel 10 an instrument's part, or as the track's drum map or part mode says.

The port what follows goes to is a port event (FF 21): each track of the file says its own after its names, and another
wherever it changes, before the group that belongs together (``_with_ports``). An imported file keeps its original
track grouping, order and port events, including the absence of any explicit port.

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
from fractions import Fraction
from math import lcm
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from functools import cache, cached_property, partial
from itertools import zip_longest
from typing import Any, NamedTuple

import mido

from bandroom.core.destinations import FIRST_PORT, users, Destination, own_destination, routed, setup_destinations
from bandroom.core.layout import SECTION_MARKS, Layout, clip_label, song_layout
from bandroom.core.lyrics import FIRST_NOTE, LINE_END, Fitted, sung_on, with_line_ends
from bandroom.core.placed import PlacedNote, placed_notes
from bandroom.core.state import INSTRUMENT_AT_START, TRACK_END, body_drums, instrument_tracks, library_body, require_project, state_hash, written_patch
from bandroom.dsl.automation import POINT
from bandroom.dsl.clip_fields import KEY_BEND, written_bends
from bandroom.dsl.compile import Compiled
from bandroom.dsl.parse import PPQ, TICK_ORDER, format_position
from bandroom.export.automation import (
    AFTER, CARRIED, EFFECT, ENDS, LYRIC, META, MIX, MIX_SOURCE, OPENING, PLACED, SEQUENCER_SPECIFIC, SETTING, Beyond, InstrumentUse, Key, Player, Selection, Sent, Walked, exclusive_key,
    file_key, file_number, file_order, order_key, played_entries, prefix_rows, song_events,
)
from bandroom.export.effects import OWN_REVERB, effect_messages
from bandroom.export.exclusive_entries import entry_messages
from bandroom.export.messages import KeyBendCall, OwnChoice, Patch, SettingsCall, effect_message, file_message, in_file, text_meta
from bandroom.export.synthesizer import PART_SYNTHESIZER, SONG_SYNTHESIZER, synthesizer_settings
from bandroom.export.tempo import KEY_PLACE, TEMPO_PLACE, effective_marks, key_events, microseconds_per_quarter, signature_events, tempo_events, time_map
from bandroom.errors import BandroomError
from bandroom.midi.numbers import CHANNELS, TEMPO_META, TIME_SIGNATURE_META
from bandroom.midi.read import frame_rate, map_value, with_extensions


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
    packet: str | None = None
    file_track: int = 0
    completed: bytes | None = None  # a complete system exclusive assembled at its final file packet
    undelivered: str | None = None  # one reason at the start of an incomplete or unsupported packet sequence

    @property
    def delivery(self) -> bytes | None:
        return self.completed if self.packet is not None else self.data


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
    """Where a track sets up its channels at its start (``destinations.setup_destinations``): the track by its id,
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
    rows = [*([(layout.track_start(track), None, track, setup_destinations(track))] if track.get(INSTRUMENT_AT_START, True) else []),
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


def _raw_map_kind(entry):
    """Every raw declaration a file reader can apply, including meters superseded in the score."""
    kind, data = entry.get("meta"), entry.get("data", ())
    if kind == TIME_SIGNATURE_META:
        return kind if len(data) >= 4 else None
    return kind if map_value(kind, data) is not None else None


def _in_selected_map(entry, tick, meters):
    kind = _raw_map_kind(entry)
    return tick in meters if kind == TIME_SIGNATURE_META else kind is not None


def export_bytes(state: dict[str, Any], *, moves: dict[InstrumentUse, Patch] | None = None, tracks: list[str] | None = None, playback: bool = False) -> ExportResult:
    """One SMF and its schedule. Only an RMIDI candidate can supply moves, by actual sent use.
    Replacing a selector never changes the written body or the rest of the performance.
    """
    require_project(state)
    decided = sending(state, moves=moves)
    layout = decided.layout
    header = state["song"].get("midi_file", {})
    warnings: list[str] = []
    # One stream per physical track, retaining the editing track responsible for each message.
    groups = {}
    ends = {}
    ports = {}
    patterns = layout.patterns
    form = header.get("format", 1)
    if form == 2 and len(patterns) != len(layout.sections):
        warnings.append("The arrangement no longer has one section per independent pattern. Using MIDI format 1.")
        form = 1
    included = {file_number(track) for name, track in instrument_tracks(state) if tracks is None or name in tracks}
    sequence_tracks = {s["pattern"] for s in state["structure"]["sections"].values() if "pattern" in s} if form == 2 else {0}
    if form != 1 and included - sequence_tracks:
        warnings.append(f"Added simultaneous tracks require MIDI format 1 instead of format {form}.")
        form = 1

    if tracks is not None:
        for destination, names in users(state).items():
            if set(names).intersection(tracks) and (others := set(names).difference(tracks)):
                warnings.append(f"{destination} also receives messages from omitted tracks: {', '.join(sorted(others))}.")

    selected = included if tracks is not None else None
    selected_meters = set() if form == 1 and selected is not None else None
    # A format 1 selection already has one effective declaration at each tick. Format 0, even when
    # selected, still carries its individual entries. Separate pattern clocks never compete.
    joins = {s.end_tick: [] for s in layout.sections[:-1]} if form != 2 and selected_meters is None else {}

    def place(number, origin, row, owner):
        if row.tick not in joins:
            groups.setdefault(number, []).append((file_key(number, row.key), origin, row))
            return
        source = row.source or (None,)
        section = kind = None
        if source[0] == "file_events":
            entry = owner["file_events"][source[1]]
            section, kind = entry["section"], _raw_map_kind(entry)
        elif source[:2] == (SETTING, "time_sig"):
            section, kind = source[2], TIME_SIGNATURE_META
        elif source[0] in (*SECTION_MARKS, "section", "implicit", "note"):
            section = source[1]
            if row.key[3] == META and row.message.type in ("set_tempo", "key_signature"):
                kind = row.message.bin()[1]
        original = number if row.file_track is None else row.file_track
        # A curve closes only in the walk's ENDS phase. Its source also follows the value
        # when a later change sends it again, at the place of that change or after it.
        closing = row.key[1] == ENDS or section in layout.by_id and row.tick == layout.by_id[section].end_tick
        joins[row.tick].append((closing, file_key(original, row.key), number, kind, origin, row))

    def add(number, origin, rows, end, own, owner):
        groups.setdefault(number, [])
        for row in rows:
            place(number, origin, row, owner)
        # The written end belongs to its holder even when a song mark opens this MTrk.
        if end is not None or number not in ends:
            ends[number] = end, origin
        if own is not None:
            ports[number] = own

    if form != 2:
        add(0, None, [], end_tick(layout, state["song"]), None if "opening" in header else FIRST_PORT, state["song"])
    if form == 1 and (patterns or selected is not None):
        conductor = _conductor(state, layout, decided.own_parts, simultaneous=bool(patterns), selected_meters=selected_meters)
    else:
        conductor = decided.conductor
    for row in conductor:
        number = row.file_track or 0
        if form == 2 and row.file_track is None:
            # New edits have no source MTrk. The section they play in owns their local time.
            section = (layout.by_id[row.source[1]] if row.source and row.source[0] in (*SECTION_MARKS, "section", "implicit")
                       else layout.section_of[min(layout.total_bars, layout.song_grid.bars_in(row.tick) + 1)])
            number = section.data["pattern"]
        if form == 1:
            if number in patterns or number not in included or selected is not None and getattr(row.message, "type", None) in ("time_signature", "set_tempo"):
                number = 0
        if form == 2 and selected is not None and number not in selected:
            continue
        place(number, None, row, state["song"])
    singing = sung_on(state, decided)  # the lyrics each track sings, fitted to its melody as it is sent

    note_count = 0
    for track_name, track in instrument_tracks(state):
        sent = decided.tracks[track_name]
        number = file_number(track)
        if form == 2 and number not in patterns:
            continue
        if tracks is not None and track_name not in tracks and not (track.get("file_metadata") and number in selected):
            if sent.end is not None:
                ends[number] = sent.end, track["id"]
            continue
        for section, clip in sent.compiled.items():
            entry = state["clips"][track_name][section]
            if clip.hash != entry["compiled_hash"]:
                warnings.append(f"{clip_label(track_name, section)}: compiled notes differ from when the clip was written ({entry['compiler']} -> {clip.compiler})")
        note_count += len(sent.placed)
        # in MIDI lyric events a carriage return ends a line
        lyrics = (Sent(e.key, text_meta("lyrics", e.text.replace(LINE_END, "\r")), None, e.source) for e in lyric_events(sent, singing.get(track_name, [])))
        rows = sent.rows
        if selected_meters is not None:
            # The selected conductor already includes the effective common map, even from an omitted part.
            rows = [row for row in rows if not (row.source and row.source[0] == "file_events" and
                    _in_selected_map(track["file_events"][row.source[1]], row.tick, selected_meters))]
        add(number, track["id"], _in_order([*rows, *lyrics]), sent.end, None if "file_track" in track else sent.to.port, track)

    if form == 2:
        for number in patterns:
            if selected is None or number in selected:
                groups.setdefault(number, [])
    # Only a competing map joins two local orders. Keep each side together, including the
    # text and note ends around its declarations, and order it by its source before routing it.
    def map_track(kind, number):
        return 0 if form == 1 and (kind == TEMPO_META or patterns) else number

    for entries in joins.values():
        last = {}
        for closing, _, number, kind, _, _ in entries:
            if closing and kind is not None:
                last[kind] = max(map_track(kind, number), last.get(kind, 0))
        shared = {kind: last[kind] for closing, _, _, kind, _, _ in entries if not closing and kind in last}
        for closing, order, number, kind, origin, row in entries:
            if kind in shared:
                number = map_track(kind, number)
                if not closing:
                    number = max(number, shared[kind])
            if number in shared.values():
                order = row.tick, not closing, order
            groups.setdefault(number, []).append((order, origin, row))

    sent_tracks = []
    for number in (patterns if form == 2 else sorted(groups)):
        if number not in groups:
            continue
        # Per-part sorting already breaks ties within kind. Stable merge preserves runs such as bank select + program.
        rows = [(origin, row) for _, origin, row in sorted(groups[number], key=lambda item: item[0])]
        last = next((row.tick for _, row in reversed(rows) if in_file(row.message)), 0)
        end, origin = ends.get(number, (None, None))
        if end is None:
            end = patterns[number].end_tick if number in patterns else layout.end
        end = max(last, end)
        ending = Sent((end, AFTER, 0, 0, 0), mido.MetaMessage("end_of_track"))
        sent_tracks.append((number, _with_ports([*rows, (origin, ending)], ports.get(number))))
    times = time_map(state, layout)
    starts = {n: section.start_tick for n, section in patterns.items()} if form == 2 else {}
    try:
        data = _encode(sent_tracks, form, header.get("division", PPQ), times, starts)
        if "extensions" in header:
            data = with_extensions(data, [n for n, _ in sent_tracks], header["extensions"])
    except BandroomError as exc:
        if not playback:
            raise
        data = b""
        warnings.append(exc.message)
    schedule: list[Scheduled] = []
    beside: list[Beside] = []
    setups: list[Setup] = []
    set_up = {track["id"]: tuple(map(decided.part, decided.tracks[name].setup)) for name, track in instrument_tracks(state)}
    rank = {number: n for n, (number, _) in enumerate(sent_tracks)}
    setups_in_order = sorted((file_key(rank[file_number(track)], order_key(layout.track_start(track), MIX, ())), track["id"])
                      for _, track in instrument_tracks(state) if file_number(track) in rank)

    def set_up_before(place: tuple[Any, ...] | None) -> None:
        """Locate an unsent mix level where the same channel's explicit level would go."""
        while len(setups) < len(setups_in_order):
            opening, id_ = setups_in_order[len(setups)]
            if place is not None and place < (opening, id_):
                return
            setups.append(Setup(id_, set_up[id_], len(schedule)))

    packets = {}
    for number, (origin, row) in file_order(sent_tracks, lambda pair: pair[1].tick):
        tick, message, use, source, port = row.tick, row.message, row.use, row.source, row.port
        set_up_before((file_key(rank[number], row.key), origin or 0))
        at = (tick, times.seconds(tick), len(schedule))
        to = (port or FIRST_PORT, 0 if port is None else decided.offsets[port])
        if isinstance(message, KeyBendCall):
            beside.append(KeyBend(*at, message.channel, message.key, message.bend, origin, source, *to))  # type: ignore[arg-type]
        elif isinstance(message, OwnChoice):
            beside.append(OwnMessage(*at, bytes(message.message.bin()), origin, source))
        elif isinstance(message, SettingsCall):
            beside.append(SynthesizerChange(*at, message.channel, message.settings, origin, source, *to))
        else:
            packet = getattr(message, "packet", None)
            schedule.append(Scheduled(tick, at[1], bytes(message.bin()), origin, use, source, port, to[1], packet, number))
            if packet:
                _complete(schedule, packets, number, message)
    set_up_before(None)
    parts: dict[int, dict[str, Any]] = {}  # what the tracks set on each channel, a later track's over an earlier one's
    for _, track in instrument_tracks(state):
        for part in set_up[track["id"]]:
            parts[part] = {**parts.get(part, {}), **track.get("synthesizer", {})}
    settings = synthesizer_settings(state["song"].get("synthesizer"), parts)
    return ExportResult(data, len(sent_tracks), note_count, decided.revision, tuple(rows[-1][0] for _, rows in sent_tracks), schedule=schedule, channels=decided.channels,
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
    state of another work at the same revision is another state."""
    key = state_hash(state)
    if key not in _BUILT:
        built = export_bytes(state, playback=True)
        _BUILT.clear()
        _BUILT[key] = built
    return _BUILT[key]


CONDUCTOR = "conductor"  # how the reads and answers name the file's first track, which carries what is the song's

def _complete(schedule, packets, number, message):
    """Attribute one outcome to each start. Joined fragments are delivered once, at the final packet."""
    index = len(schedule) - 1
    if message.packet == "escape":
        start, data = index, message.data
    else:
        if message.packet == "start":
            packets[number] = index, bytearray([0xF0])
            schedule[index] = replace(schedule[index], undelivered="incomplete system exclusive")
        if number not in packets:
            schedule[index] = replace(schedule[index], undelivered="continuation without a start")
            return
        start, buffer = packets[number]
        buffer.extend(message.data)
        if buffer[-1] != 0xF7:
            return
        del packets[number]
        data = bytes(buffer)
    if data.startswith(b"\xf0") and data.endswith(b"\xf7") and all(b < 128 for b in data[1:-1]):
        schedule[start] = replace(schedule[start], undelivered=None)
        schedule[index] = replace(schedule[index], completed=data)
    else:
        reason = "unsupported escape" if message.packet == "escape" else "unsupported system exclusive"
        schedule[start] = replace(schedule[start], undelivered=reason)


def _with_ports(rows, own):
    """Preserve explicit FF21 events. Supply only port transitions needed by newly routed messages."""
    out = []
    now = FIRST_PORT if own is None else None
    for origin, row in rows:
        if getattr(row.message, "type", None) == "midi_port":
            now = row.message.port + 1
        elif row.key[:2] != (0, OPENING):
            for port in (own if now is None else None, row.port if in_file(row.message) else None):
                if port not in (None, now):
                    now = port
                    out.append((origin, Sent(row.key, mido.MetaMessage("midi_port", port=port - 1), None, (SETTING, "port"), port)))
        out.append((origin, row))
    return out


def _last_event(rows: list[Sent]) -> Sent | None:
    """The last message of the file among what a track sends (a lyric goes out with a note, whose end is no earlier)."""
    return next((row for row in reversed(rows) if in_file(row.message)), None)


def end_owner(state, name):
    """A single file track can contain several editing parts but has one written End of Track."""
    if name is None or "file_track" not in state["tracks"][name]:
        return name
    number = state["tracks"][name]["file_track"]
    if not number:
        return None
    return next((other for other, part in instrument_tracks(state) if part.get("file_track") == number and TRACK_END in part), name)


def unmet_ends(decided: Sending, state: dict[str, Any]) -> dict[str | None, dict[str, Any]]:
    """The tracks whose ``track_end`` comes before their last event, so the file ends them at that event, by name (None
    for the song's conductor track, as a track may be called anything): the place of the end written, the place of the
    event, and what the event is."""
    out = {}
    ends = {file_number(state["tracks"][name]): (name, sent.end) for name, sent in decided.tracks.items() if sent.end is not None}
    if (written := end_tick(decided.layout, state["song"])) is not None:
        ends[0] = (None, written)
    latest = {}
    for row in decided.conductor:
        if in_file(row.message):
            latest[row.file_track or 0] = row
    for name, sent in decided.tracks.items():
        number = file_number(state["tracks"][name])
        if number in ends and (row := _last_event(sent.rows)) and (number not in latest or latest[number].tick <= row.tick):
            latest[number] = row
    for number, (name, written) in ends.items():
        last = latest.get(number)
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
    owner = end_owner(state, name)
    written = end_tick(decided.layout, state["song"] if owner is None else state["tracks"][owner])
    found: dict[Any, dict[Any, Sent]] = {}
    if written is None:
        return 0, {}
    for row in reversed(decided.conductor if name is None else decided.tracks[name].rows):
        if name is None and row.file_track:
            continue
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


def _conductor(state: dict[str, Any], layout: Layout, parts: Mapping[int, int], *, simultaneous: bool = False, selected_meters: set[int] | None = None) -> list[Sent]:
    """What the file's first track sends, in order: what opens it, the copyright first as the SMF specification asks,
    then at each tick time signature, key, tempo, section markers, the song's own markers, cue points and texts,
    sequencer-specific events, its system exclusive and its effects in the order they must arrive, but where a
    ``tick_order`` says otherwise. ``parts``: the part each track's own channel is, by the track's id, for the effects
    that play on one track. A state with no project yet sends nothing."""
    song = state["song"]
    rows: list[Sent] = []
    if song is None:
        return rows

    selected = selected_meters is not None
    opening = song.get("midi_file", {}).get("opening")

    def put(tick: int, kind: int, place: Any, message: Any, source: tuple[Any, ...] | None = None, *,
            initial: str | None = None, mark=None, **where: int) -> None:
        if source and source[0] == "file_events":
            if selected:
                entry = source[-1]
                rows.append(Sent(order_key(tick, kind, place, order=entry.get("tick_order", 0)), file_message(entry, 0), source=source[:2]))
            return  # otherwise emitted in its own list, with its original bytes and source
        # A default for reading a file is not an instruction to send. Keep the order across kinds when present.
        if source and source[0] == "implicit" and not simultaneous:
            setting = "bpm" if message.type == "set_tempo" else "key"
            if setting not in (opening or {}):
                return
        if source and source[0] in SECTION_MARKS:
            mark = layout.by_id[source[1]].data[source[0]][source[2]]
        if opening is not None and initial is not None and tick == 0 and mark is None:
            if initial not in opening:
                return
            where.update(part=PLACED, order=opening[initial])
        if mark:
            where.update(order=mark.get("tick_order", TICK_ORDER))
        if selected_meters is not None and message.type == "time_signature":
            selected_meters.add(tick)
        rows.append(Sent(order_key(tick, kind, place, **where), message, None, source, file_track=(mark or {}).get("file_track")))

    if "copyright" in song:
        put(0, META, (0,), text_meta("copyright", song["copyright"]), (SETTING, "copyright"), part=OPENING, initial="copyright")
    if "sequence_number" in song:
        put(0, META, (1,), mido.MetaMessage("sequence_number", number=song["sequence_number"]), (SETTING, "sequence_number"), part=OPENING, initial="sequence_number")
    put(0, META, (2,), text_meta("track_name", song["title"]), (SETTING, "title"), part=OPENING, initial="title")
    if "smpte_offset" in song:
        offset = song["smpte_offset"]
        put(0, META, (3,), mido.MetaMessage(
            "smpte_offset", frame_rate=offset["frame_rate"], hours=offset["hours"], minutes=offset["minutes"],
            seconds=offset["seconds"], frames=offset["frames"], sub_frames=offset["fractional_frames"],
        ), (SETTING, "smpte_offset"), part=OPENING, initial="smpte_offset")
    signatures = signature_events(state, layout)
    for tick, signature, click, mark, section_id in (effective_marks(signatures) if selected else signatures):
        if not simultaneous and mark is None and "time_sig" not in (opening or {}) and any(s.start_tick == tick and "pattern" in s.data for s in layout.sections):
            continue
        put(tick, META, (4, 0), mido.MetaMessage(
            "time_signature", numerator=signature.numerator, denominator=signature.denominator,
            clocks_per_click=click["clocks_per_click"], notated_32nd_notes_per_beat=click["notated_32nds_per_quarter"]), (SETTING, "time_sig", section_id), initial="time_sig", mark=mark)
    keys, tempos = key_events(state, layout), tempo_events(state, layout)
    if selected:
        # Apply file order before moving declarations from different MTrks onto the first one.
        keys, tempos = effective_marks(keys), effective_marks(tempos)
    for n, (tick, key, written) in enumerate(keys):
        put(tick, META, (KEY_PLACE, n), mido.MetaMessage("key_signature", key=key), written or (SETTING, "key"), initial="key" if written is None else None)
    for n, (tick, bpm, written) in enumerate(tempos):
        put(tick, META, (TEMPO_PLACE, n), mido.MetaMessage("set_tempo", tempo=microseconds_per_quarter(bpm)), written or (SETTING, "tempo"), initial="bpm" if written is None else None)
    for section in layout.sections:  # each section's marker, then the song's own
        if marker := section_marker(section.name, section.data):
            put(section.start_tick, META, (7, -1), text_meta("marker", marker), ("section", section.id))
    for name, kind, rank in (("markers", "marker", 7), ("cue_points", "cue_marker", 8), ("texts", "text", 9)):
        for n, at, entry in played_entries(layout, song.get(name)):
            put(at, META, (rank, n), text_meta(kind, entry["text"]), (name, n), order=entry.get("tick_order", TICK_ORDER))
    for n, at, entry in played_entries(layout, song.get("file_events"), closing=True):
        if selected_meters is not None and _in_selected_map(entry, at, selected_meters):
            continue
        rows.append(Sent(order_key(at, META, (n,), order=entry.get("tick_order", TICK_ORDER)), file_message(entry, 0),
                         None, ("file_events", n), entry.get("port") if "packet" in entry else None))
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


def _encode(tracks, form, division, times, starts):
    """Use the source division whenever exact. A combined score can require a different common unit."""
    rows = [[(row.tick, row.message) for _, row in track if in_file(row.message)] for _, track in tracks]
    bases = [starts.get(number, 0) for number, _ in tracks]
    if division < 0:
        rate = frame_rate(division)
        positions = [[(times.exact_seconds(t) - times.exact_seconds(base)) * rate for t, _ in track]
                     for track, base in zip(rows, bases)]
        if any(t.denominator != 1 for part in positions for t in part):
            division = PPQ
    if division > 0:
        if any((t - base) * division % PPQ for track, base in zip(rows, bases) for t, _ in track):
            division = 1
            for track, base in zip(rows, bases):
                for tick, _ in track:
                    division = lcm(division, Fraction(tick - base, PPQ).denominator)
                    if division > 32767:
                        raise BandroomError("MIDI_TIMING", "No MIDI beat division can encode these positions together exactly.",
                                            hint="The score is unchanged. Export fewer tracks or adjust the positions.")
        positions = [[(t - base) * division // PPQ for t, _ in track] for track, base in zip(rows, bases)]
    midi = mido.MidiFile(type=form, ticks_per_beat=division)
    for part, ticks in zip(rows, positions):
        track = mido.MidiTrack()
        now = 0
        for (_, message), at in zip(part, ticks):
            if not 0 <= at - now <= 0x0FFFFFFF:
                raise BandroomError("MIDI_TIMING", "The interval is outside the MIDI delta-time range.", hint="Check the event positions.")
            track.append(message.copy(time=int(at - now)))
            now = at
        midi.tracks.append(track)
    buf = io.BytesIO()
    midi.save(file=buf)
    return buf.getvalue()
