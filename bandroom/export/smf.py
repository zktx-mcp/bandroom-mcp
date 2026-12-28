"""Standard MIDI File export (SMF type 1, PPQ 480).

Track 0 is the conductor: tempo, time signature, key signature and section
markers. Every song track gets a MIDI track with its name, the agents that
wrote it (a text meta event), a program change and its notes, on a channel of
its own (see ``sending``). Lyric meta events carry each note lyric on its
note and each syllable of the lyrics a track sings at the note it starts on
(``lyric_events``; see ``core/lyrics.py``). The first drum track plays on channel 10; another drum
track is made a drum part on its own channel with a GS message, or with the
drum map or part mode a drum track chooses. Each
track also starts with its mix (volume, pan, reverb, chorus and delay sends: the
instrument family's defaults unless the track sets its own), and piano
tracks get sustain pedal changes that follow the chords (see ``mix.py``).
The song's effects, when set, are system
exclusive messages at the start of the conductor track (see ``effects.py``); a
track's GS and XG part settings are system exclusive messages addressed to its
channel at its start (see ``system_exclusive.py``). System exclusive and
sequencer-specific events the song or a track places on its bars go out as
given, or as the messages of what an entry names (see ``exclusive_entries.py``).

What the synthesizer plays that no MIDI message carries (the bends of single
keys, a choice only it has and the synthesizer's own settings) is decided here
too, and handed on beside the file (``ExportResult``).

A track's tuning, modulation depth range and bend range are registered
parameters at its start; an entry of the track can set any of them, of its part
settings and of the synthesizer's own settings later, or send its own again
(``_entry_events``). Its channel mode messages sit on the song's bars. What of
these acts on the track's bends and pan is told to the lanes (``_turns``).

Names, texts, markers and lyrics are meta events whose text is written as UTF-8
bytes where each event is made (``text_meta``), so the file and the schedule
carry the same bytes.

Curves written in clips (controllers, pitch bend, channel and key pressure, NRPN
values; see ``dsl/automation.py``) are filled in between their points. At the
start of every section, whether or not the track has a clip there, each
controller the track uses anywhere returns to its default unless the clip sets
it there, so a clip sounds the same wherever and however often its section
plays (see ``automation.py``).

The same state always produces the same bytes.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple

import mido

from bandroom.core.gm import instrument_name
from bandroom.core.layout import Layout, clip_label, song_layout
from bandroom.core.lyrics import FIRST_NOTE, LINE_END, Fitted, sung_on, with_line_ends
from bandroom.core.placed import PlacedNote, placed_notes
from bandroom.core.state import body_drums, instrument_tracks, library_body, require_project, written_patch
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, bend_range_of
from bandroom.dsl.clip_fields import BEND, CONTROLLER, KEY_BEND, KEY_PRESSURE, PARAMETER, PRESSURE, written_bends
from bandroom.dsl.compile import Compiled
from bandroom.dsl.parse import PPQ, format_position
from bandroom.errors import BandroomError
from bandroom.export.automation import CONTROLLERS_RESET, LATER_RESET, RESET, SETTINGS, Automation, Beyond, Turn, narrowest_range, still_set, track_automation
from bandroom.export.effects import OWN_REVERB, OWN_REVERB_DATA, effect_messages
from bandroom.export.exclusive_entries import OCTAVE_TUNING, entry_messages, octave_tuning_message
from bandroom.export.synthesizer import PART_SYNTHESIZER, SONG_SYNTHESIZER, synthesizer_settings
from bandroom.export.system_exclusive import chosen_drum_part, drum_part_messages, part_messages, reset_system
from bandroom.export.tempo import key_points, microseconds_per_quarter, signature_points, tempo_points, time_map
from bandroom.midi.numbers import (
    BANK_SELECT, BANK_SELECT_LSB, CENTER_7_BIT, CENTER_14_BIT, CHANNELS, DATA_ENTRY, DATA_ENTRY_LSB, DRUM_CHANNEL, MODE_CONTROLLERS, NRPN,
    NULL_PARAMETER, PAN, TEXT_META, RPN, RPN_BEND_RANGE, RPN_COARSE_TUNING, RPN_FINE_TUNING, RPN_MODULATION_DEPTH_RANGE, data_entry,
    SF2_DIRECT_GENERATORS, SF2_GENERATOR_MSB,
    CENTS_PER_SEMITONE, data_entry_in_128ths, split_14_bit, whole_cents,
)

OTHER_CHANNELS = [c for c in range(CHANNELS) if c != DRUM_CHANNEL]

# The order of events on one tick, the one place it is decided: meta (a sequence number must be first);
# sequencer-specific meta events; the system exclusive placed on the song's bars (a reset before what it would undo);
# the song's effects; the messages that make a drum track's part the drum part it plays as (they set the part's bank and
# program to their own, so before the program change); bank select and program change, the opening one after the track's
# program name; what a track's entries set on single keys of its drum kit (selecting a kit sets its keys to the kit's
# own); channel mode messages (a reset of all controllers before the setup it would undo); registered parameters; GS and
# XG part settings (none of the registered parameters undoes them); controllers; note off; lyric; note on.
(_META, _SEQUENCER_SPECIFIC, _EXCLUSIVE, _EFFECT, _DRUM_PART, _PROGRAM, _DRUM_KEY, _MODE, _REGISTERED, _PART_SETTING, _AUTOMATION, _OFF, _LYRIC,
 _ON) = range(14)

# An event as the build places it on a track: (tick, kind, index within the kind, message), and for the bank select and
# program change of an instrument use, that use (``InstrumentUse``) as a fifth item; for a note's or a lane value's
# message, None there and where it comes from (``Scheduled.source``) as a sixth.
Event = tuple[Any, ...]


@dataclass(frozen=True)
class InstrumentUse:
    """One instrument use the song sends, decided once in ``sending`` and carried by the messages that make it (its bank
    select and program change, ``Scheduled.use``): the track by its id, which of the track's uses it is (None for the
    track's own instrument, else the index of the change in its ``instrument_changes``), the library instrument it
    names as the track holds it (``id@version``), and the soundfont that instrument names ("" for the default one)."""

    track: int
    change: int | None
    instrument: str
    soundfont: str


@dataclass(frozen=True)
class Scheduled:
    """One message of the file as the studio's dispatcher sends it (``ExportResult.schedule``): its tick, its seconds
    on the song's time map, its bytes as the file carries them (a meta event as FF, its type and its data), the track
    it comes from by its id (None for the conductor), and for the bank select and program change of an instrument use,
    that use (None for every other message). ``source``: where a note's or a lane value's message comes from, as the
    build decided it, for comparing what is written with what is sent (written twins, repeats, returned and projected
    values): a note's ("note", occurrence id, pass, the authored note's index in the clip's 'notes', as the compiler
    gives it: ``Note.index``), a lane value's ``Automation.sources`` entry; None for the rest. It changes no byte. Of it,
    the performance's identity (``Performance.id``) and what the page and the engine run are given (``Performance.rows``)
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
    track's own order puts it (``event_order``: after the channel's bend, before the notes); the channel, the key, the
    bend (-8192 to 8191 over the bend range), its track by its id, and its source, as a lane value's."""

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


class _Bend(NamedTuple):
    """A key's bend among a track's events, in the place of a message (``_timed``), which ``export_bytes`` keeps apart."""

    channel: int
    key: int
    bend: int


class _Own(NamedTuple):
    """An ``OwnMessage`` among a track's events, as ``_Bend``."""

    message: mido.Message

    @property
    def is_meta(self) -> bool:
        """As every message of ``Sending.exclusive`` answers, where one of these may be."""
        return False


class _Set(NamedTuple):
    """A ``SynthesizerChange`` among a track's or the song's events, as ``_Bend``."""

    channel: int | None
    settings: dict[str, Any]

    @property
    def is_meta(self) -> bool:
        """As ``_Own.is_meta``."""
        return False


_NOT_MESSAGES = (_Bend, _Own, _Set)  # what stands among a track's events and is no message of the file


def in_file(message: Any) -> bool:
    """Whether an event of a track or the song (``Sending.exclusive``) is a message of the file."""
    return not isinstance(message, _NOT_MESSAGES)


@dataclass
class ExportResult:
    data: bytes
    tracks: int
    notes: int
    revision: int  # the state the bytes were built from
    # Every message of ``data`` in the one order they are sent in: by tick, then the conductor and the tracks in file
    # order, then each track's own order (``event_order``), End of Track last. What the studio plays and reads.
    schedule: list[Scheduled] = field(default_factory=list)
    # What the engine plays and the file cannot carry: what it takes at a place among the messages, in order, and the
    # synthesizer's own settings as the song starts, the song's and each channel's (``synthesizer_settings``).
    beside: list[Beside] = field(default_factory=list)
    synthesizer: dict[str, dict[str, Any]] = field(default_factory=lambda: synthesizer_settings(None, {}))
    not_in_file: list[str] = field(default_factory=list)  # those two as the replies name them (``_not_in_file``)
    warnings: list[str] = field(default_factory=list)


Patch = tuple[int, int, int]  # program, bank MSB, bank LSB


def program_messages(channel: int, patch: Patch) -> list[mido.Message]:
    """Choose an instrument on a channel with its two bank selects and program change."""
    program, bank, bank_lsb = patch
    return [
        mido.Message("control_change", channel=channel, control=BANK_SELECT, value=bank),
        mido.Message("control_change", channel=channel, control=BANK_SELECT_LSB, value=bank_lsb),
        mido.Message("program_change", channel=channel, program=program),
    ]


def _channels(tracks: list[tuple[str, dict[str, Any]]], drums: set[str], plays: Callable[[str], bool]) -> dict[str, int | None]:
    """The MIDI channel (0-15) each track plays on: the first drum track on 10 (index 9), the rest in track order.

    Every other channel is free for the other tracks, a second drum track among
    them (it is made a drum part there, see ``system_exclusive.drum_part_data``). When a song
    has more such tracks than channels, the ones that play nothing give way
    (``Layout.plays``): they get None, and the file carries only what of theirs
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


def track_channels(state: dict[str, Any], layout: Layout) -> dict[str, int | None]:
    """The channel ``sending`` gives each track, for a caller that needs nothing else of what the song sends: a track's
    clips are compiled only where a crowded song asks whether it plays."""
    tracks = instrument_tracks(state)
    drums = {name for name, track in tracks if body_drums(library_body(state, track["instrument"]))}
    return _channels(tracks, drums, lambda name: layout.plays(layout.compile_track(name, state["clips"].get(name, {})), drums=name in drums))


@dataclass(frozen=True)
class TrackSending:
    """What the build sends for one track. Decided once, in ``sending``: the bytes of every route and the views read
    it, and none decides it again."""

    channel: int | None  # None: it plays nothing and gave its channel up, or it plays and found none (the build refuses)
    plays: bool  # whether it plays: notes or automation that reach what plays
    compiled: dict[str, Compiled]  # its clips, compiled, in the sections the song plays
    placed: list[PlacedNote]  # its notes laid out on the song; sent when it has a channel
    # Where its channel selects an instrument, as (tick, the use, its instrument's body): its own at the start, then the
    # changes the song plays (one whose position is no longer in the song is kept but not played); none without a channel.
    instruments: list[tuple[int, InstrumentUse, dict[str, Any]]]
    mode: list[tuple[int, dict[str, Any]]]  # its channel mode messages sent, as (tick, entry); none without a channel
    exclusive: list[Event]  # its exclusive events sent; no channel needed
    automation: Automation | None  # what its lanes send (the mix, the pedal, the clips' curves); None without a channel


@dataclass(frozen=True)
class Sending:
    """What the build sends, for every route alike: the one place each of these is decided."""

    revision: int
    layout: Layout
    tracks: dict[str, TrackSending]  # in track order
    channels: dict[int, int]  # each channel given, by its track's id: where an effect that names a track finds it
    exclusive: list[Event]  # the song's own exclusive events sent
    refused: BandroomError | None  # why the song cannot be sent (a track that plays found no channel); then nothing is


def sending(state: dict[str, Any]) -> Sending:
    """Decide what the song sends: each track's channel, whether it plays, the instruments, mode and exclusive
    messages and lane values it sends, and whether the song can be sent at all. Only instrument tracks send: a vocal
    track has no channel, and its words are sent as lyric events on the instrument track its fit follows."""
    layout = song_layout(state)
    tracks = instrument_tracks(state)
    bodies = {name: library_body(state, track["instrument"]) for name, track in tracks}
    drums = {name for name, _ in tracks if body_drums(bodies[name])}
    compiled = {name: layout.compile_track(name, state["clips"].get(name, {})) for name, _ in tracks}
    plays = {name: layout.plays(compiled[name], drums=name in drums) for name, _ in tracks}
    channels = _channels(tracks, drums, plays.__getitem__)
    refused = next((
        BandroomError(
            "TOO_MANY_TRACKS",
            f"A MIDI file carries {CHANNELS} channels: the first drum track and {len(OTHER_CHANNELS)} others; this song has more tracks that play",
            where=name,
            hint="Fewer tracks play once one is emptied (its clips written with \"notes\": [] and \"unset\" for the automation they hold, points kept past "
                 "the end included), deleted, or combined with another. Which part to leave out or combine is the person's choice unless they left it to the AI.",
        )
        for name, _ in tracks if channels[name] is None and plays[name]
    ), None)
    by_id = {track["id"]: channel for name, track in tracks if (channel := channels[name]) is not None}
    out: dict[str, TrackSending] = {}
    for name, track in tracks:
        channel = channels[name]
        sends = channel is not None
        uses = [(0, track["instrument"], None, bodies[name]), *(
            (at, change["instrument"], n, library_body(state, change["instrument"]))
            for n, at, change in played_entries(layout, track.get("instrument_changes")))]
        turns = _turns(state, layout, track) if sends else []
        out[name] = TrackSending(
            channel=channel,
            plays=plays[name],
            compiled=compiled[name],
            placed=placed_notes(layout, compiled[name], drums=name in drums),
            instruments=[(at, InstrumentUse(track["id"], n, ref, body.get("soundfont") or ""), body) for at, ref, n, body in uses] if sends else [],
            # one whose position is no longer in the song is kept but not sent
            mode=[(at, entry) for _, at, entry in played_entries(layout, track.get("mode_messages"))] if sends else [],
            exclusive=placed_exclusive(layout, track, by_id, turns, {at for at, *_ in uses} if name in drums else None),
            automation=track_automation(state, track, bodies[name], layout, compiled[name], turns) if sends else None,
        )
    return Sending(state["revision"], layout, out, by_id, placed_exclusive(layout, state.get("song") or {}, by_id, []), refused)


def _turns(state: dict[str, Any], layout: Layout, track: dict[str, Any]) -> list[Turn]:
    """What else the song sends that acts on a track's lanes (``automation.Turn``): the reset messages, the song's and
    any track's, before or after what the track sends at their tick (``event_order``: the conductor first, then the
    tracks in file order), told by the bytes that go out, whether an entry names one or gives its bytes
    (``reset_system``); its own resets of all controllers; and what its entries set. Of other bytes an entry gives,
    nothing is read."""
    out: list[Turn] = []
    step = RESET
    for owner in (state.get("song") or {}, *(other for _, other in instrument_tracks(state))):
        out += [Turn(at, step, system=system) for _, at, entry in played_entries(layout, owner.get("system_exclusive")) if "message" in entry or "data" in entry
                for data in entry_messages(entry, {}) if (system := reset_system(data)) is not None]
        if owner is track:
            step = LATER_RESET
    out += [Turn(at, CONTROLLERS_RESET) for _, at, entry in played_entries(layout, track.get("mode_messages")) if entry["message"] == "reset_all_controllers"]
    out += [Turn(at, SETTINGS, entry["settings"], n) for n, at, entry in played_entries(layout, track.get("system_exclusive")) if "settings" in entry]
    return out


def bends_beyond(state: dict[str, Any], layout: Layout, name: str) -> list[Beyond]:
    """A track's bends written wider than the bend range in force where they play (``Automation.beyond``), for a write or
    a read that needs no more of what the song sends: decided as ``sending`` decides them, for this track alone, and
    laid out only where one reaches further than the narrowest range the track plays in. Whether the track has a channel
    to send them on is ``track_channels``'."""
    track, clips = state["tracks"][name], state["clips"].get(name, {})
    widest = max((reach for entry in clips.values() for reach, *_ in written_bends(entry["clip"])), default=0)
    if not widest or widest <= narrowest_range(track, turns := _turns(state, layout, track)):
        return []
    return track_automation(state, track, library_body(state, track["instrument"]), layout, layout.compile_track(name, clips), turns).beyond


def rpn_values(track: dict[str, Any], *, ranged: bool = False) -> list[tuple[int, int, int]]:
    """The registered parameters a track sets, as (parameter, data entry MSB, LSB): bend range (semitones and cents),
    fine tuning (cents as 14 bits, 8192 in tune), coarse tuning (semitones, 64 in tune) and modulation depth range
    (semitones and 128ths of one). ``ranged``: the bend range also where it is the default every channel starts with,
    for a place where the channel may hold another."""
    out: list[tuple[int, int, int]] = []
    bend_range = bend_range_of(track)
    if ranged or bend_range != DEFAULT_BEND_RANGE:
        semitones, cents = divmod(whole_cents(bend_range), CENTS_PER_SEMITONE)
        out.append((RPN_BEND_RANGE, semitones, cents))
    if "fine_tuning" in track:
        out.append((RPN_FINE_TUNING, *data_entry(CENTER_14_BIT + track["fine_tuning"] * CENTER_14_BIT / CENTS_PER_SEMITONE)))
    if "coarse_tuning" in track:
        out.append((RPN_COARSE_TUNING, CENTER_7_BIT + track["coarse_tuning"], 0))
    if "modulation_depth_range" in track:
        out.append((RPN_MODULATION_DEPTH_RANGE, *data_entry_in_128ths(track["modulation_depth_range"])))
    return out


def _parameter_messages(channel: int, select: tuple[int, int], number: int, entry: list[tuple[int, int]]) -> list[mido.Message]:
    """Set a parameter: select it by the pair of controllers ``select`` (MSB first), then its data ``entry``, as
    (controller, value) in the order they are sent."""
    pairs = [*zip(select, split_14_bit(number)), *entry]
    return [mido.Message("control_change", channel=channel, control=control, value=value) for control, value in pairs]


def rpn_messages(channel: int, values: list[tuple[int, int, int]]) -> list[mido.Message]:
    """Set registered parameters: select each (CC101, CC100), its data entry (CC6, CC38), then select none."""
    out: list[mido.Message] = []
    for number, msb, lsb in values:
        out += _parameter_messages(channel, RPN, number, [(DATA_ENTRY, msb), (DATA_ENTRY_LSB, lsb)])
    if out:
        out += [mido.Message("control_change", channel=channel, control=control, value=value) for control, value in zip(RPN, NULL_PARAMETER)]
    return out


def nrpn_messages(channel: int, number: int, msb: int, lsb: int | None) -> list[mido.Message]:
    """Set a non-registered parameter: select it (CC99, CC98), then its data entry MSB (CC6) and, when given, LSB (CC38).
    An NRPN selecting a SoundFont generator directly (``SF2_GENERATOR_MSB``, ``SF2_DIRECT_GENERATORS``) takes its LSB
    first, 0 for a whole value, then the MSB that applies it."""
    selector, generator = split_14_bit(number)
    if selector == SF2_GENERATOR_MSB and generator in SF2_DIRECT_GENERATORS:
        entry = [(DATA_ENTRY_LSB, lsb or 0), (DATA_ENTRY, msb)]
    else:
        entry = [(DATA_ENTRY, msb)] + ([(DATA_ENTRY_LSB, lsb)] if lsb is not None else [])
    return _parameter_messages(channel, NRPN, number, entry)


def mode_message(channel: int, entry: dict[str, Any]) -> mido.Message:
    """A channel mode message; mono_on carries how many channels."""
    return mido.Message("control_change", channel=channel, control=MODE_CONTROLLERS[entry["message"]], value=entry.get("channels", 0))


def settings_messages(channel: int, settings: dict[str, Any], drum_part: list[list[int]], *, ranged: bool = False) -> list[tuple[int, mido.Message]]:
    """What sets ``settings`` (a track's, or an entry's of it) on its channel, each message with its kind
    (``event_order``): the bend range, tuning and GS and XG part settings among them, after the messages that make the
    channel a drum part (``drum_part``). ``ranged``: the bend range also where it is the default (``rpn_values``)."""
    return [
        *((_DRUM_PART, mido.Message("sysex", data=data)) for data in drum_part),
        *((_REGISTERED, message) for message in rpn_messages(channel, rpn_values(settings, ranged=ranged))),
        *((_PART_SETTING, mido.Message("sysex", data=data)) for data in part_messages(channel, settings)),
    ]


def _own_again(channel: int, track: dict[str, Any], drum_part: list[list[int]], standing: dict[str, Any]) -> list[tuple[int, Any]]:
    """What returns a channel to the track's own settings: what the track itself sets, sent again, and the settings a
    track has a value of without setting one, where an entry's still stands (``standing``: ``automation.still_set``):
    the bend range, no octave tuning and the synthesizer's own settings (the pan returns to the mix's as the lanes
    decide, ``automation._part_pan``)."""
    out: list[tuple[int, Any]] = list(settings_messages(channel, track, drum_part, ranged="bend_range" in standing))
    if OCTAVE_TUNING in standing:  # before the part settings, whose scale tuning would stand
        first = next((n for n, (kind, _) in enumerate(out) if kind == _PART_SETTING), len(out))
        out.insert(first, (_PART_SETTING, mido.Message("sysex", data=octave_tuning_message(channel, [0] * 12))))
    if changed := standing.get("synthesizer"):
        own = track.get("synthesizer", {})
        out.append((_PART_SETTING, _Set(channel, {name: own.get(name, PART_SYNTHESIZER[name].default) for name in changed})))
    return out


def _entry_events(entry: dict[str, Any], owner: dict[str, Any], channels: dict[int, int], kit: bool | None, standing: dict[str, Any]) -> list[tuple[int, Any]]:
    """What an entry of a ``system_exclusive`` list sends, each message with its kind. ``settings`` send what they give
    and nothing the entry does not name; empty, they send the track's own again (``_own_again``; ``standing``: what
    stands there of the settings entries gave). A drum part message
    can select another kit (``chosen_drum_part``), so besides one the entry gives there is only the track's own, with
    its settings where its instrument is selected after them. ``kit``: whether that is at the entry's place, None for no
    drum track. A track without a channel has none to set."""
    if "settings" in entry:
        given, channel = entry["settings"], channels.get(owner["id"])
        if channel is None:
            return []
        if not given:
            return _own_again(channel, owner, drum_part_messages(channel, owner) if kit else [], standing)
        out: list[tuple[int, Any]] = list(settings_messages(channel, given, [] if kit is None else chosen_drum_part(channel, given), ranged="bend_range" in given))
        if OCTAVE_TUNING in given:
            out.append((_PART_SETTING, mido.Message("sysex", data=octave_tuning_message(channel, given[OCTAVE_TUNING]))))
        if "synthesizer" in given:
            out.append((_PART_SETTING, _Set(channel, given["synthesizer"])))
        return out
    if "synthesizer" in entry:
        return [(_EXCLUSIVE, _Set(None, entry["synthesizer"]))]
    kind = _DRUM_KEY if "drum_keys" in entry else _EXCLUSIVE
    # an entry of effects can choose what only the synthesizer has; bytes an entry gives itself go out as given
    return [(kind, _effect_message(data) if "effects" in entry else mido.Message("sysex", data=data)) for data in entry_messages(entry, channels)]


def placed_exclusive(layout: Layout, owner: dict[str, Any], channels: dict[int, int], turns: list[Turn], kits: set[int] | None = None) -> list[Event]:
    """The system exclusive and sequencer-specific events the song or a track places on the song's bars, in the order
    given, an entry's messages together (their index: the entry's in its list, then the message's in the entry); one
    whose position is no longer in the song is kept but not sent. ``channels``: ``Sending.channels``; ``turns``: a
    track's (``_turns``), none for the song or a track without a channel; ``kits``: the ticks where a drum track
    selects its instrument, None for any other track and the song."""
    out: list[Event] = []
    standing = still_set(turns)
    for n, at, entry in played_entries(layout, owner.get("system_exclusive")):
        kit = None if kits is None else at in kits
        out += [(at, kind, (n, k), message) for k, (kind, message) in enumerate(_entry_events(entry, owner, channels, kit, standing.get(n, {})))]
    for n, at, entry in played_entries(layout, owner.get("sequencer_specific")):
        out.append((at, _SEQUENCER_SPECIFIC, n, mido.MetaMessage("sequencer_specific", data=entry["data"])))
    return out


def _effect_message(data: list[int]) -> mido.Message | _Own:
    """An effect setting's message, kept out of the file when it chooses what only the synthesizer has."""
    message = mido.Message("sysex", data=data)
    return _Own(message) if data == OWN_REVERB_DATA else message


def played_entries(layout: Layout, entries: list[dict[str, Any]] | None) -> Iterator[tuple[int, int, dict[str, Any]]]:
    """The entries of a positioned list that the song plays, as (index in the list, song tick, entry), in list order;
    one whose position is no longer in the song is kept but not sent."""
    for n, entry in enumerate(entries or []):
        if (at := layout.played_tick(entry)) is not None:
            yield n, at, entry


def text_meta(kind: str, text: str) -> mido.UnknownMetaMessage:
    """A meta event that carries text (``TEXT_META``: a name, a text, a marker, a lyric), with its text as UTF-8 bytes.
    The bytes are decided here, once, where the event is made: the file and the schedule carry them as they are,
    whatever text encoding the MIDI library is set to while it writes or reads (mido keeps one for the whole process)."""
    return mido.UnknownMetaMessage(type_byte=TEXT_META[kind], data=text.encode("utf-8"))


def midi_instrument_name(body: dict[str, Any]) -> str:
    """The track's instrument name in the MIDI file: the sound's name, and its soundfont when that is not the default one."""
    name = instrument_name(body)
    return f"{name} ({body['soundfont']})" if body.get("soundfont") else name


def export_bytes(state: dict[str, Any], *, moves: dict[InstrumentUse, Patch] | None = None) -> ExportResult:
    """One SMF and its schedule. Only an RMIDI candidate can supply moves, by actual sent use.
    Replacing a selector never changes the written body or the rest of the performance.
    """
    require_project(state)
    decided = sending(state)
    if decided.refused is not None:
        raise decided.refused
    patches = moves or {}
    layout = decided.layout
    midi = mido.MidiFile(type=1, ticks_per_beat=PPQ)  # every text is bytes already (``text_meta``)
    warnings: list[str] = []
    # each track's messages as the file sends them: (tick, message, the instrument use it makes or None, its source or
    # None), with who sends them (a track's id, None for the conductor), in file order
    sent_tracks: list[tuple[int | None, list[tuple[int, Any, InstrumentUse | None, tuple[Any, ...] | None]]]] = []

    def add(origin: int | None, events: list[Event]) -> None:
        timed = _timed(events, layout.end)
        midi.tracks.append(_to_track([row for row in timed if in_file(row[1])]))
        sent_tracks.append((origin, timed))

    add(None, _conductor(state, decided))
    singing = sung_on(state, decided)  # the lyrics each track sings, fitted to its melody as it is sent

    note_count = 0
    for track_name, track in instrument_tracks(state):
        sent = decided.tracks[track_name]
        channel = sent.channel
        clips = state["clips"].get(track_name, {})
        # What the track carries on no channel: its names, texts, system exclusive and sequencer-specific events. A
        # program name names the program selection right after it (RP-019): with a channel it goes just before the
        # opening selection (below); with none there is no selection, and it stays a name of the track on its own.
        own: list[Event] = []
        program_name = text_meta("program_name", track["program_name"]) if "program_name" in track else None
        if "device_name" in track:
            own.append((0, _META, 0, text_meta("device_name", track["device_name"])))
        if program_name is not None and channel is None:
            own.append((0, _META, 3, program_name))
        own += _timed_texts(layout, track.get("texts"), "text", 4)
        own += sent.exclusive
        events: list[Event] = [(0, _META, 0, text_meta("track_name", track_name)), *own]
        authors = sorted({entry["author"] for entry in clips.values()})
        if authors:
            events.append((0, _META, 1, text_meta("text", f"bandroom:author={','.join(authors)}")))
        if channel is None:  # it plays nothing and gave its channel way: only what needs none, if anything
            if own:
                add(track["id"], events)
            continue
        # its settings, before an entry's own at the start, whose index is a pair too (``placed_exclusive``)
        opening = settings_messages(channel, track, drum_part_messages(channel, track) if body_drums(sent.instruments[0][2]) else [])
        events += [(0, kind, (-1, n), message) for n, (kind, message) in enumerate(opening)]
        if program_name is not None:  # immediately before the opening use's bank select, with no use of its own
            events.append((0, _PROGRAM, -1, program_name))
        for at, use, body in sent.instruments:
            events.append((at, _META, 2, text_meta("instrument_name", midi_instrument_name(body))))
            # the use goes with the messages that make it, into the schedule
            events += [(at, _PROGRAM, n, message, use) for n, message in enumerate(program_messages(channel, patches.get(use, written_patch(body))))]
        # A reset of all controllers leaves registered parameters as they are (RP-015), so the tuning and bend range
        # need not go out again.
        events += [(at, _MODE, n, mode_message(channel, entry)) for n, (at, entry) in enumerate(sent.mode)]

        for section, clip in sent.compiled.items():
            entry = clips[section]
            if clip.hash != entry["compiled_hash"]:
                warnings.append(f"{clip_label(track_name, section)}: compiled notes differ from when the clip was written ({entry['compiler']} -> {clip.compiler})")

        # Notes as stored, overlapping ones of a pitch and twins included: each start and each end at its own time (a
        # note past the end of the song ends there, ``placed_notes``). They go out in time order: on one tick, ends
        # before starts, and notes of one pitch starting together shortest first (``compile_notes``).
        for placed in sent.placed:
            note = placed.note
            source = ("note", placed.occurrence.id, placed.pass_, note.index)
            events.append((placed.start, _ON, note.pitch, mido.Message("note_on", channel=channel, note=note.pitch, velocity=note.velocity), None, source))
            events.append((placed.end, _OFF, note.pitch, mido.Message("note_off", channel=channel, note=note.pitch, velocity=note.release_velocity), None, source))
            note_count += 1
        # in MIDI lyric events a carriage return ends a line
        events += [(e.tick, e.kind, e.index, text_meta("lyrics", e.text.replace(LINE_END, "\r")), None, e.source)
                   for e in lyric_events(sent, singing.get(track_name, []))]

        # Controller values, pitch bend and pressure: the mix, the pedal and the clips' automation.
        lanes = sent.automation
        assert lanes is not None  # a track with a channel sends its lanes
        came = lanes.sources
        for (tick, number), value in lanes.controllers.items():
            # the return to the mix's pan before the pan the part is given there: ahead of its settings
            ahead = number == PAN and tick in lanes.pan_ahead
            events.append((tick, *((_PART_SETTING, (-2, number)) if ahead else (_AUTOMATION, number)),
                           mido.Message("control_change", channel=channel, control=number, value=value), None, came[(CONTROLLER, tick, number)]))
        for (tick, n), value in lanes.pan_returns.items():  # with what else its entry sends (``placed_exclusive``)
            events.append((tick, _PART_SETTING, (n, -1), mido.Message("control_change", channel=channel, control=PAN, value=value), None, ("mix",)))
        for tick, value in lanes.bends.items():
            events.append((tick, _AUTOMATION, 200, mido.Message("pitchwheel", channel=channel, pitch=value), None, came[(BEND, tick, None)]))
        for (tick, pitch), value in lanes.key_bends.items():  # after the channel's bend, which ends every key's own
            events.append((tick, _AUTOMATION, 500 + pitch, _Bend(channel, pitch, value), None, came[(KEY_BEND, tick, pitch)]))
        for tick, value in lanes.pressures.items():
            events.append((tick, _AUTOMATION, 201, mido.Message("aftertouch", channel=channel, value=value), None, came[(PRESSURE, tick, None)]))
        for (tick, pitch), value in lanes.key_pressures.items():
            events.append((tick, _AUTOMATION, 300 + pitch, mido.Message("polytouch", channel=channel, note=pitch, value=value), None,
                           came[(KEY_PRESSURE, tick, pitch)]))
        for (tick, number), (msb, lsb) in lanes.parameters.items():
            # Each value selects its parameter again, so the four messages stay together whatever else is sent there.
            events += [(tick, _AUTOMATION, 1000 + number * 4 + n, message, None, came[(PARAMETER, tick, number)])
                       for n, message in enumerate(nrpn_messages(channel, number, msb, lsb))]
        add(track["id"], events)

    buf = io.BytesIO()
    midi.save(file=buf)
    times = time_map(state, layout)
    # at one tick, the conductor first, then the tracks in file order, each in its own order (sorted keeps it)
    ordered = sorted(((tick, place, origin, message, use, source) for place, (origin, timed) in enumerate(sent_tracks) for tick, message, use, source in timed),
                     key=lambda row: (row[0], row[1]))
    schedule: list[Scheduled] = []
    beside: list[Beside] = []
    for tick, _, origin, message, use, source in ordered:
        if isinstance(message, _Bend):
            beside.append(KeyBend(tick, times.seconds(tick), len(schedule), message.channel, message.key, message.bend, origin, source))
        elif isinstance(message, _Own):
            beside.append(OwnMessage(tick, times.seconds(tick), len(schedule), bytes(message.message.bin()), origin))
        elif isinstance(message, _Set):
            beside.append(SynthesizerChange(tick, times.seconds(tick), len(schedule), message.channel, message.settings, origin))
        else:
            schedule.append(Scheduled(tick, times.seconds(tick), bytes(message.bin()), origin, use, source))
    settings = synthesizer_settings(state["song"].get("synthesizer"), {
        decided.channels[track["id"]]: track.get("synthesizer") for _, track in instrument_tracks(state) if track["id"] in decided.channels})
    return ExportResult(buf.getvalue(), len(midi.tracks), note_count, decided.revision, schedule=schedule, beside=beside, synthesizer=settings,
                        not_in_file=_not_in_file(state, decided, beside), warnings=warnings + [
                            f"{name}: from {found['from']} to {found['to']} bends are written wider than the bend range that plays there (up to {found['widest']} "
                            f"semitones in a range of {found['bend_range']}), and only the whole of the range plays"
                            for name, found in bends_beyond_range(decided).items()])


def bends_beyond_range(decided: Sending) -> dict[str, dict[str, Any]]:
    """The tracks that bend further than the bend range in force where the bend plays (``Automation.beyond``), each as
    ``beyond_places`` tells it. A write of the bend or of the track's range that makes one is refused
    (``rules._check_bends``); a change of the song's form, or a reset message, can."""
    return {name: beyond_places(sent.automation.beyond, decided.layout) for name, sent in decided.tracks.items()
            if sent.automation is not None and sent.automation.beyond}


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


def _conductor(state: dict[str, Any], decided: Sending) -> list[Event]:
    song, layout = state["song"], decided.layout
    # At tick 0, in the order the SMF specification asks: sequence number first, then the name, copyright and the
    # SMPTE start, then time signature, key and tempo.
    events: list[Event] = [(0, _META, 1, text_meta("track_name", song["title"]))]
    if "sequence_number" in song:
        events.append((0, _META, 0, mido.MetaMessage("sequence_number", number=song["sequence_number"])))
    if "copyright" in song:
        events.append((0, _META, 2, text_meta("copyright", song["copyright"])))
    if "smpte_offset" in song:
        offset = song["smpte_offset"]
        events.append((0, _META, 3, mido.MetaMessage(
            "smpte_offset", frame_rate=offset["frame_rate"], hours=offset["hours"], minutes=offset["minutes"],
            seconds=offset["seconds"], frames=offset["frames"], sub_frames=offset["fractional_frames"],
        )))
    for tick, signature in signature_points(state, layout):
        events.append((tick, _META, 4, mido.MetaMessage("time_signature", numerator=signature.numerator, denominator=signature.denominator)))
    for tick, key in key_points(state, layout):
        events.append((tick, _META, 5, mido.MetaMessage("key_signature", key=key)))
    for tick, bpm in tempo_points(state, layout):
        events.append((tick, _META, 6, mido.MetaMessage("set_tempo", tempo=microseconds_per_quarter(bpm))))
    for occurrence in layout.occurrences:  # each section's name, then the song's own markers
        events.append((occurrence.start_tick, _META, 7, text_meta("marker", occurrence.section)))
    for field, kind, rank in (("markers", "marker", 7), ("cue_points", "cue_marker", 8), ("texts", "text", 9)):
        events += _timed_texts(layout, song.get(field), kind, rank)
    # The song's own system exclusive first, then its effects in the order they must arrive.
    events += decided.exclusive
    for n, data in enumerate(effect_messages(state.get("effects"), decided.channels)):
        events.append((0, _EFFECT, n, _effect_message(data)))
    return events


def _timed_texts(layout: Layout, items: list[dict[str, Any]] | None, kind: str, rank: int) -> list[Event]:
    """Text meta events placed on the song's bars; one whose position is no longer in the song is kept but not played."""
    return [(at, _META, rank, text_meta(kind, item["text"])) for _, at, item in played_entries(layout, items)]


def event_order(event: tuple[Any, ...]) -> tuple[int, int, Any]:
    """The order a track's events go out in, the one order of what is sent: by tick, then by kind (``_META`` ...
    ``_ON``), then by their index within the kind (for lyrics, the note's place in ``TrackSending.placed``; for the
    messages of an exclusive entry, a pair, ``placed_exclusive``)."""
    return event[0], event[1], event[2]


NOTE_LYRIC, LYRICS = "note lyric", "lyrics"  # where a lyric event comes from (``LyricEvent.source``)


class LyricEvent(NamedTuple):
    """A lyric event a track sends: its tick, ``_LYRIC`` and its index among the track's lyric events (the place in
    ``TrackSending.placed`` of the note it starts on), as ``event_order`` reads them; its text, how long what it names
    lasts, in ticks, and where it comes from: a note lyric, ("note lyric", occurrence id, pass, the note's index in its
    clip), or a syllable of lyrics the track guides, ("lyrics", the vocal track's name, the syllable's number). Its text is as
    written, each line ending one ``LINE_END`` (``with_line_ends``)."""

    tick: int
    kind: int
    index: int
    text: str
    length: int
    source: tuple[Any, ...]


def lyric_events(sent: TrackSending, sung: list[Fitted]) -> list[LyricEvent]:
    """The lyric events a track sends, from both sources, kept apart by ``source``: each note lyric on its note, and
    the onset of each syllable sung of the lyrics the track sings (``sung``, fitted to its melody as it is). The file's
    lyric events, and what the studio shows, in ``event_order``."""
    out = [LyricEvent(placed.start, _LYRIC, n, with_line_ends(placed.note.lyric), placed.note.duration,
                      (NOTE_LYRIC, placed.occurrence.id, placed.pass_, placed.note.index))
           for n, placed in enumerate(sent.placed) if placed.note.lyric is not None]
    for lyrics in sung:
        out += [LyricEvent(s.start, _LYRIC, s.numbers[0] - FIRST_NOTE, with_line_ends(s.text), s.end - s.start, (LYRICS, lyrics.name, s.number))
                for s in lyrics.sung]
    return out


def _timed(events: list[Event], song_end: int) -> list[tuple[int, Any, InstrumentUse | None, tuple[Any, ...] | None]]:
    """A track's messages as (tick, message, the instrument use it makes or None, its source or None) in the order it
    sends them (``event_order``), ending with its End of Track at the song's end."""
    timed = [(event[0], event[3], *(tuple(event[4:6]) + (None, None))[:2]) for event in sorted(events, key=event_order)]
    return [*timed, (max(song_end, timed[-1][0] if timed else 0), mido.MetaMessage("end_of_track"), None, None)]


def _to_track(timed: list[tuple[int, Any, InstrumentUse | None, tuple[Any, ...] | None]]) -> mido.MidiTrack:
    track = mido.MidiTrack()
    now = 0
    for tick, message, *_ in timed:
        track.append(message.copy(time=tick - now))
        now = tick
    return track
