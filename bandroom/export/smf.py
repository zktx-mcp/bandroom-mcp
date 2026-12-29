"""Standard MIDI File export (SMF type 1, PPQ 480).

Track 0 is the conductor: the song's names, time and key signatures, tempo, section markers, texts, system exclusive and
effects. Every song track gets a MIDI track, on a channel of its own (see ``sending``), with its names, the agents that
wrote it (a text meta event), its instrument selections, its mix and settings, what it places in the sections, its curves
and its notes, in the one order of ``automation.track_events``. Lyric meta events carry each note lyric on its note and each
syllable of the lyrics a track sings at the note it starts on (``lyric_events``; see ``core/lyrics.py``). The first drum
track plays on channel 10; another drum track is made a drum part on its own channel with a GS message, or with the drum
map or part mode a drum track chooses.

A track starts with its mix (volume, pan, reverb, chorus and delay sends: the instrument family's defaults unless the
track sets its own; see ``mix.py``). Nothing else is sent that the song does not say: a section's start or end returns no
value, and no pedal is added.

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
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property, partial
from itertools import zip_longest
from typing import Any, NamedTuple

import mido

from bandroom.core.layout import Layout, clip_label, song_layout
from bandroom.core.lyrics import FIRST_NOTE, LINE_END, Fitted, sung_on, with_line_ends
from bandroom.core.placed import PlacedNote, placed_notes
from bandroom.core.state import TRACK_END, body_drums, instrument_tracks, library_body, require_project, state_hash, written_patch
from bandroom.dsl.automation import POINT
from bandroom.dsl.clip_fields import KEY_BEND, written_bends
from bandroom.dsl.compile import Compiled
from bandroom.dsl.parse import PPQ, TICK_ORDER, format_position
from bandroom.errors import BandroomError
from bandroom.export.automation import (
    AFTER, EFFECT, LYRIC, META, MIX_SOURCE, OPENING, SEQUENCER_SPECIFIC, Beyond, InstrumentUse, Key, Reset, Sent, Uses, Walked, exclusive_key, file_order,
    narrowest_range, order_key, played_entries, resets, track_events,
)
from bandroom.export.effects import OWN_REVERB, effect_messages
from bandroom.export.exclusive_entries import entry_messages
from bandroom.export.messages import KeyBendCall, OwnChoice, Patch, SettingsCall, effect_message, in_file, text_meta
from bandroom.export.synthesizer import PART_SYNTHESIZER, SONG_SYNTHESIZER, synthesizer_settings
from bandroom.export.tempo import key_points, microseconds_per_quarter, signature_points, tempo_points, time_map
from bandroom.midi.numbers import CHANNELS, DRUM_CHANNEL

OTHER_CHANNELS = [c for c in range(CHANNELS) if c != DRUM_CHANNEL]


@dataclass(frozen=True)
class Scheduled:
    """One message of the file as the studio's dispatcher sends it (``ExportResult.schedule``): its tick, its seconds
    on the song's time map, its bytes as the file carries them (a meta event as FF, its type and its data), the track
    it comes from by its id (None for the conductor), and for the bank select and program change of an instrument use,
    that use (None for every other message). ``source``: where the message comes from, as the build decided it
    (``automation.Sent.source``), for comparing what is written with what is sent. It changes no byte. Of it, the
    performance's identity (``Performance.id``) and what the page and the engine run are given (``Performance.rows``)
    carry only whether a controller value is its track's mix level (``engine.holds_mix``)."""

    tick: int
    seconds: float
    data: bytes
    origin: int | None
    use: InstrumentUse | None = None
    source: tuple[Any, ...] | None = None


@dataclass(frozen=True)
class KeyBend:
    """A bend of one key (a clip's ``key_bend``), which no MIDI message carries: the file has none of it, so the
    schedule stays the file's messages one for one, and the engine takes these beside it. Its tick and seconds, as a
    ``Scheduled``'s; the schedule message it goes before, by its index (the schedule's length: after the last), where its
    track's own order puts it (after the channel's bend, before the notes); the channel, the key, the bend (-8192 to 8191
    over the bend range), its track by its id, and its source, as a curve value's."""

    tick: int
    seconds: float
    before: int
    channel: int
    key: int
    bend: int
    origin: int
    source: tuple[Any, ...] | None = None


@dataclass(frozen=True)
class OwnMessage:
    """A message that makes a choice only Bandroom's synthesizer has (``effects.OWN_REVERB``): in a file it would claim
    a value its standard does not have, so the file has none of it and the engine takes it beside the schedule, as a
    ``KeyBend``: its tick and seconds, the schedule message it goes before, its bytes, and who sends it (a track's id,
    None for the conductor)."""

    tick: int
    seconds: float
    before: int
    data: bytes
    origin: int | None


@dataclass(frozen=True)
class SynthesizerChange:
    """The synthesizer's own settings an entry changes at its place (``synthesizer.py``), which no MIDI message carries:
    beside the schedule, as a ``KeyBend``: its tick and seconds, the schedule message it goes before, the channel whose
    settings they are (None: the song's), the settings by name (None for a track's: it follows the song's), and who sets
    them (a track's id, None for the song)."""

    tick: int
    seconds: float
    before: int
    channel: int | None
    settings: dict[str, Any]
    origin: int | None


Beside = KeyBend | OwnMessage | SynthesizerChange


@dataclass
class ExportResult:
    data: bytes
    tracks: int
    notes: int
    revision: int  # the state the bytes were built from
    origins: tuple[int | None, ...] = ()  # whose each track of ``data`` is, in file order: a track's id, None for the conductor
    # Every message of ``data`` in the one order they are sent in: by tick, then the conductor and the tracks in file
    # order, then each track's own order (``automation.track_events``), its End of Track last. What the studio plays and reads.
    schedule: list[Scheduled] = field(default_factory=list)
    # What the engine plays and the file cannot carry: what it takes at a place among the messages, in order, and the
    # synthesizer's own settings as the song starts, the song's and each channel's (``synthesizer_settings``).
    beside: list[Beside] = field(default_factory=list)
    synthesizer: dict[str, dict[str, Any]] = field(default_factory=lambda: synthesizer_settings(None, {}))
    not_in_file: list[str] = field(default_factory=list)  # those two as the replies name them (``_not_in_file``)
    warnings: list[str] = field(default_factory=list)
    end: tuple[int, float] = (0, 0.0)  # where the song ends, its sections', in ticks and seconds: no track's end moves it


def _channels(tracks: list[tuple[str, dict[str, Any]]], drums: set[str], plays: Callable[[str], bool]) -> dict[str, int | None]:
    """The MIDI channel (0-15) each track plays on: the first drum track on 10 (index 9), the rest in track order.

    Every other channel is free for the other tracks, a second drum track among
    them (it is made a drum part there, see ``system_exclusive.drum_part_data``). When a song
    has more such tracks than channels, the ones that play nothing give way
    (``_track_plays``): they get None, and the file carries only what of theirs
    needs no channel. A track that plays and still finds no
    channel gets None too; the build refuses such a song.
    """
    first_drums = next((name for name, _ in tracks if name in drums), None)
    others = [name for name, _ in tracks if name != first_drums]
    crowded = len(others) > len(OTHER_CHANNELS)
    free_channels = iter(OTHER_CHANNELS)
    out: dict[str, int | None] = {}
    for name, _ in tracks:
        if name == first_drums:
            out[name] = DRUM_CHANNEL
        elif crowded and not plays(name):
            out[name] = None
        else:
            out[name] = next(free_channels, None)
    return out


def _track_plays(layout: Layout, track: dict[str, Any], compiled: dict[str, Compiled], *, drums: bool) -> bool:
    """Whether a track needs a channel for what it plays: notes or curves that reach what plays (``Layout.plays``), or a
    channel message it places itself."""
    return layout.plays(compiled, drums=drums) or any(True for _ in played_entries(layout, track.get("channel_messages")))


def track_channels(state: dict[str, Any], layout: Layout) -> dict[str, int | None]:
    """The channel ``sending`` gives each track, for a caller that needs nothing else of what the song sends: a track's
    clips are compiled only where a crowded song asks whether it plays."""
    tracks = instrument_tracks(state)
    drums = {name for name, track in tracks if body_drums(library_body(state, track["instrument"]))}
    return _channels(tracks, drums, lambda name: _track_plays(layout, state["tracks"][name], layout.compile_track(name, state["clips"].get(name, {})), drums=name in drums))


@dataclass(frozen=True)
class TrackSending:
    """What the build sends for one track. Decided once, in ``sending``: the bytes of every route and the views read
    it, and none decides it again."""

    channel: int | None  # None: it plays nothing and gave its channel up, or it plays and found none (the build refuses)
    plays: bool  # whether it plays: notes, automation or channel messages that reach what plays
    compiled: dict[str, Compiled]  # its clips, compiled, in the sections the song plays
    placed: list[PlacedNote]  # its notes laid out on the song; sent when it has a channel
    end: int | None  # where its ``track_end`` puts its end, in song ticks; None without one the song has a place for
    _walk: Callable[[], Walked]

    @cached_property
    def _walked(self) -> Walked:
        return self._walk()

    @property
    def rows(self) -> list[Sent]:
        """Everything it sends, in order, but the lyrics (``lyric_events``) and its End of Track."""
        return self._walked.rows

    @property
    def beyond(self) -> list[Beyond]:
        """Its bends wider than the bend range in force where they play."""
        return self._walked.beyond

    @property
    def stepped(self) -> list[int]:
        """Where it sends a data increment or decrement for its bend range (``automation.Walked``)."""
        return self._walked.stepped


@dataclass(frozen=True)
class Sending:
    """What the build sends, for every route alike: the one place each of these is decided."""

    revision: int
    layout: Layout
    tracks: dict[str, TrackSending]  # in track order
    channels: dict[int, int]  # each channel given, by its track's id: where an effect that names a track finds it
    refused: BandroomError | None  # why the song cannot be sent (a track that plays found no channel); then nothing is


def _uses(state: dict[str, Any], layout: Layout, track: dict[str, Any]) -> Uses:
    """Where a track selects an instrument: its own at the start, then the changes the song plays."""
    rows = [(0, None, track), *((at, n, change) for n, at, change in played_entries(layout, track.get("instrument_changes")))]
    return Uses(tuple(
        (at, InstrumentUse(track["id"], n, holder["instrument"], body.get("soundfont") or ""), body, holder)
        for at, n, holder in rows for body in [library_body(state, holder["instrument"])]
    ))


def _resets(state: dict[str, Any], layout: Layout) -> list[Reset]:
    return resets(layout, [(None, state.get("song") or {}), *((track["id"], track) for _, track in instrument_tracks(state))])


def sending(state: dict[str, Any], *, moves: dict[InstrumentUse, Patch] | None = None) -> Sending:
    """Decide what the song sends: each track's channel, whether it plays, and everything it sends in order, and whether
    the song can be sent at all. Only instrument tracks send: a vocal track has no channel, and its words are sent as lyric
    events on the instrument track its fit follows. ``moves``: the numbers an instrument use is sent with in place of its
    own, which only an RMIDI candidate supplies (``export_bytes``)."""
    layout = song_layout(state)
    tracks = instrument_tracks(state)
    drums = {name for name, track in tracks if body_drums(library_body(state, track["instrument"]))}
    compiled = {name: layout.compile_track(name, state["clips"].get(name, {})) for name, _ in tracks}
    plays = {name: _track_plays(layout, track, compiled[name], drums=name in drums) for name, track in tracks}
    channels = _channels(tracks, drums, plays.__getitem__)
    refused = next((
        BandroomError(
            "TOO_MANY_TRACKS",
            f"A MIDI file carries {CHANNELS} channels: the first drum track and {len(OTHER_CHANNELS)} others; this song has more tracks that play",
            where=name,
            hint="Fewer tracks play once one is emptied (its clips written with \"notes\": [] and \"unset\" for the automation they hold, points kept past "
                 "the end included, and its channel_messages taken away), deleted, or combined with another. Which part to leave out or combine is the person's choice "
                 "unless they left it to the AI.",
        )
        for name, _ in tracks if channels[name] is None and plays[name]
    ), None)
    by_id = {track["id"]: channel for name, track in tracks if (channel := channels[name]) is not None}
    reset = _resets(state, layout)
    out: dict[str, TrackSending] = {}
    for name, track in tracks:
        placed = placed_notes(layout, compiled[name], drums=name in drums)
        out[name] = TrackSending(
            channel=channels[name], plays=plays[name], compiled=compiled[name], placed=placed, end=end_tick(layout, track),
            _walk=partial(
                track_events, layout, name, track, channel=channels[name], channels=by_id, uses=_uses(state, layout, track),
                authors=sorted({entry["author"] for entry in state["clips"].get(name, {}).values()}), compiled=compiled[name], placed=placed, reset=reset,
                patches=moves or {}, patch_of=written_patch),
        )
    return Sending(state["revision"], layout, out, by_id, refused)


def end_tick(layout: Layout, owner: dict[str, Any]) -> int | None:
    """Where the ``track_end`` of the song's conductor or of a track is, in song ticks; None without one, and where the
    song has no such place now."""
    end = owner.get(TRACK_END)
    return None if end is None else layout.played_tick(end, closing=True)


def bends_beyond(state: dict[str, Any], layout: Layout, name: str) -> list[Beyond]:
    """A track's bends written wider than the bend range in force where they play (``TrackSending.beyond``), for a write or
    a read that needs no more of what the song sends: decided as ``sending`` decides them, for this track alone, and
    walked only where one reaches further than the narrowest range the track can play in. Whether the track has a channel
    to send them on is ``track_channels``'."""
    track, clips = state["tracks"][name], state["clips"].get(name, {})
    widest = max((reach for entry in clips.values() for reach, *_ in written_bends(entry["clip"])), default=0)
    reset = _resets(state, layout) if widest else []
    if not widest or widest <= narrowest_range(track, reset=bool(reset)):
        return []
    compiled = layout.compile_track(name, clips)
    drums = body_drums(library_body(state, track["instrument"]))
    return track_events(layout, name, track, channel=0, channels={}, uses=_uses(state, layout, track), authors=[], compiled=compiled,
                        placed=placed_notes(layout, compiled, drums=drums), reset=reset, patches={}, patch_of=written_patch).beyond


def export_bytes(state: dict[str, Any], *, moves: dict[InstrumentUse, Patch] | None = None) -> ExportResult:
    """One SMF and its schedule. Only an RMIDI candidate can supply moves, by actual sent use.
    Replacing a selector never changes the written body or the rest of the performance.
    """
    require_project(state)
    decided = sending(state, moves=moves)
    if decided.refused is not None:
        raise decided.refused
    layout = decided.layout
    midi = mido.MidiFile(type=1, ticks_per_beat=PPQ)  # every text is bytes already (``text_meta``)
    warnings: list[str] = []
    # what each track of the file sends, with who sends it (a track's id, None for the conductor), in file order
    sent_tracks: list[tuple[int | None, list[Sent]]] = []

    def add(origin: int | None, rows: list[Sent], end: int | None) -> None:
        """One track of the file, ending where ``end`` says, else with the song, and no earlier than its last event."""
        last = _last_event(rows)
        rows = [*rows, Sent((max(layout.end if end is None else end, last.tick if last else 0), AFTER, 0, 0, 0), mido.MetaMessage("end_of_track"))]
        midi.tracks.append(_to_track([row for row in rows if in_file(row.message)]))
        sent_tracks.append((origin, rows))

    add(None, _conductor(state, decided), end_tick(layout, state["song"]))
    singing = sung_on(state, decided)  # the lyrics each track sings, fitted to its melody as it is sent

    note_count = 0
    for track_name, track in instrument_tracks(state):
        sent = decided.tracks[track_name]
        for section, clip in sent.compiled.items():
            entry = state["clips"][track_name][section]
            if clip.hash != entry["compiled_hash"]:
                warnings.append(f"{clip_label(track_name, section)}: compiled notes differ from when the clip was written ({entry['compiler']} -> {clip.compiler})")
        if sent.channel is None:  # it plays nothing and gave its channel way: only what needs none, if anything
            named = [row for row in sent.rows if row.key[1] == OPENING]
            if len(sent.rows) > len(named) or sent.end is not None or any(key in track for key in ("device_name", "program_name", "file_author")):
                add(track["id"], sent.rows, sent.end)
            continue
        note_count += len(sent.placed)
        # in MIDI lyric events a carriage return ends a line
        lyrics = (Sent(e.key, text_meta("lyrics", e.text.replace(LINE_END, "\r")), None, e.source) for e in lyric_events(sent, singing.get(track_name, [])))
        add(track["id"], _in_order([*sent.rows, *lyrics]), sent.end)

    buf = io.BytesIO()
    midi.save(file=buf)
    times = time_map(state, layout)
    schedule: list[Scheduled] = []
    beside: list[Beside] = []
    for origin, row in file_order(sent_tracks):
        tick, (_, message, use, source) = row.tick, row
        at = (tick, times.seconds(tick), len(schedule))
        if isinstance(message, KeyBendCall):
            beside.append(KeyBend(*at, message.channel, message.key, message.bend, origin, source))  # type: ignore[arg-type]
        elif isinstance(message, OwnChoice):
            beside.append(OwnMessage(*at, bytes(message.message.bin()), origin))
        elif isinstance(message, SettingsCall):
            beside.append(SynthesizerChange(*at, message.channel, message.settings, origin))
        else:
            schedule.append(Scheduled(tick, at[1], bytes(message.bin()), origin, use, source))
    settings = synthesizer_settings(state["song"].get("synthesizer"), {
        decided.channels[track["id"]]: track.get("synthesizer") for _, track in instrument_tracks(state) if track["id"] in decided.channels})
    return ExportResult(buf.getvalue(), len(midi.tracks), note_count, decided.revision, tuple(origin for origin, _ in sent_tracks), schedule=schedule, beside=beside, synthesizer=settings,
                        not_in_file=_not_in_file(state, decided, beside), end=(layout.end, times.length), warnings=[
                            *warnings,
                            *(f"{name}: from {found['from']} to {found['to']} bends are written wider than the bend range that plays there (up to {found['widest']} "
                              f"semitones in a range of {found['bend_range']}), and only the whole of the range plays"
                              for name, found in bends_beyond_range(decided).items()),
                            *(f"{name}: data increment or decrement (CC96, CC97) at {format_position(sent.stepped[0], layout.song_grid)} steps the bend range where Bandroom's "
                              "synthesizer does not: bends after it are sent for the range written, and a device that takes the steps bends further or less"
                              for name, sent in decided.tracks.items() if sent.channel is not None and sent.stepped),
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
        ends = {None: (written, _conductor(state, decided)), **ends}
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
    for row in reversed(_conductor(state, decided) if name is None else decided.tracks[name].rows):
        if row.tick <= written:
            break
        if not in_file(row.message) or row.source == MIX_SOURCE:
            continue
        field_name = row.source[0] if row.source else None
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


def _described(row: Sent, layout: Layout) -> str:
    """What an event is, by where it is written."""
    if row.source is None or row.source == MIX_SOURCE:
        return "one of its settings"
    field_name, *rest = row.source
    if field_name in ("note", "curve", "section"):
        section = layout.names[rest[0]]
        what = {"note": lambda: f"notes[{rest[1]}]", "curve": lambda: rest[1], "section": lambda: "marker"}[field_name]()
        return f"{what} of section {section}"
    return f"{field_name}[{rest[0]}]"


def bends_beyond_range(decided: Sending) -> dict[str, dict[str, Any]]:
    """The tracks that bend further than the bend range in force where the bend plays (``TrackSending.beyond``), each as
    ``beyond_places`` tells it. A write of the bend or of the track's range that makes one is refused
    (``rules._check_bends``); a change of the song's form, or a reset message, can."""
    return {name: beyond_places(sent.beyond, decided.layout) for name, sent in decided.tracks.items() if sent.channel is not None and sent.beyond}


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
        if track["id"] in decided.channels:
            out += [f"{track_name}.synthesizer.{name}" for name, value in track.get("synthesizer", {}).items() if value != PART_SYNTHESIZER[name].default]
            out += [f"{track_name}.{name}" for name in placed.get(track["id"], {})]
            out += [f"{track_name}.{KEY_BEND}"] if track["id"] in bent else []
    return out


def section_marker(name: str, data: dict[str, Any]) -> str:
    """The text of the marker event at a section's start: the one it gives, else its name; "" sends none."""
    return data.get("marker", name)


def _conductor(state: dict[str, Any], decided: Sending) -> list[Sent]:
    """What the file's first track sends, in order: what opens it, the copyright first as the SMF specification asks,
    then at each tick time signature, key, tempo, section markers, the song's own markers, cue points and texts,
    sequencer-specific events, its system exclusive and its effects in the order they must arrive, but where a
    ``tick_order`` says otherwise."""
    song, layout = state["song"], decided.layout
    rows: list[Sent] = []

    def put(tick: int, kind: int, place: Any, message: Any, source: tuple[Any, ...] | None = None, **where: int) -> None:
        rows.append(Sent(order_key(tick, kind, place, **where), message, None, source))

    if "copyright" in song:
        put(0, META, (0,), text_meta("copyright", song["copyright"]), part=OPENING)
    if "sequence_number" in song:
        put(0, META, (1,), mido.MetaMessage("sequence_number", number=song["sequence_number"]), part=OPENING)
    put(0, META, (2,), text_meta("track_name", song["title"]), part=OPENING)
    if "smpte_offset" in song:
        offset = song["smpte_offset"]
        put(0, META, (3,), mido.MetaMessage(
            "smpte_offset", frame_rate=offset["frame_rate"], hours=offset["hours"], minutes=offset["minutes"],
            seconds=offset["seconds"], frames=offset["frames"], sub_frames=offset["fractional_frames"],
        ), part=OPENING)
    for tick, signature, click in signature_points(state, layout):
        put(tick, META, (4, 0), mido.MetaMessage(
            "time_signature", numerator=signature.numerator, denominator=signature.denominator,
            clocks_per_click=click["clocks_per_click"], notated_32nd_notes_per_beat=click["notated_32nds_per_quarter"]))
    for n, (tick, key) in enumerate(key_points(state, layout)):
        put(tick, META, (5, n), mido.MetaMessage("key_signature", key=key))
    for n, (tick, bpm) in enumerate(tempo_points(state, layout)):
        put(tick, META, (6, n), mido.MetaMessage("set_tempo", tempo=microseconds_per_quarter(bpm)))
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
            effect_message(data) if "effects" in entry else mido.Message("sysex", data=data) for data in entry_messages(entry, decided.channels)]
        rows += [Sent(exclusive_key(at, n, entry), message, None, ("system_exclusive", n)) for message in messages]
    for n, data in enumerate(effect_messages(state.get("effects"), decided.channels)):
        put(0, EFFECT, (n,), effect_message(data))
    return _in_order(rows)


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
