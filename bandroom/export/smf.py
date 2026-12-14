"""Standard MIDI File export (SMF type 1, PPQ 480).

Track 0 is the conductor: tempo, time signature, key signature and section
markers. Every song track gets a MIDI track with its name, the agents that
wrote it (a text meta event), a program change and its notes, on a channel of
its own (see ``sending``). Sung syllables are written as lyric meta
events on their notes. The first drum track plays on channel 10; another drum
track is made a drum part on its own channel with a GS message. Each
track also starts with its mix (volume, pan, reverb, chorus and delay sends: the
instrument family's defaults unless the track sets its own), and piano
tracks get sustain pedal changes that follow the chords (see ``mix.py``).
The song's effects (reverb, chorus, delay, equalizer), when set, are system
exclusive messages at the start of the conductor track (see ``effects.py``); a
track's GS part settings are system exclusive messages addressed to its channel
at its start (see ``system_exclusive.py``). System exclusive and
sequencer-specific events the song or a track places on its bars go out as
given.

A track's tuning, modulation depth range and bend range are registered
parameters at its start; its channel mode messages sit on the song's bars.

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
from typing import Any

import mido

from bandroom.core.gm import instrument_name
from bandroom.core.layout import Layout, clip_label, song_layout
from bandroom.core.placed import PlacedNote, placed_notes
from bandroom.core.state import body_drums, ordered_tracks, library_body, require_project, written_patch
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, bend_range_of
from bandroom.dsl.compile import Compiled
from bandroom.dsl.parse import PPQ
from bandroom.errors import BandroomError
from bandroom.export.automation import Automation, track_automation
from bandroom.export.effects import effect_messages
from bandroom.export.system_exclusive import drum_part_data, entry_data, part_messages
from bandroom.export.tempo import key_points, microseconds_per_quarter, signature_points, tempo_points
from bandroom.midi.numbers import (
    BANK_SELECT, BANK_SELECT_LSB, CENTER_7_BIT, CENTER_14_BIT, CHANNELS, DATA_ENTRY, DATA_ENTRY_LSB, DRUM_CHANNEL, MODE_CONTROLLERS, NRPN,
    NULL_PARAMETER, PROGRAM_NAME, RPN, RPN_BEND_RANGE, RPN_COARSE_TUNING, RPN_FINE_TUNING, RPN_MODULATION_DEPTH_RANGE, data_entry,
    CENTS_PER_SEMITONE, DATA_BYTES, data_entry_in_128ths, split_14_bit, whole_cents,
)

OTHER_CHANNELS = [c for c in range(CHANNELS) if c != DRUM_CHANNEL]

# The order of events on one tick, the one place it is decided: meta (a sequence number must be first);
# sequencer-specific meta events; the system exclusive placed on the song's bars (a reset before what it would undo);
# the song's effects; a second drum track's drum part message (it sets the part's bank and program to its own, so
# before the program change); bank select and program change; channel mode messages (a reset of all controllers before
# the setup it would undo); registered parameters; GS part settings (none of the registered parameters undoes them);
# controllers; note off; lyric; note on.
_META, _SEQUENCER_SPECIFIC, _EXCLUSIVE, _EFFECT, _DRUM_PART, _PROGRAM, _MODE, _REGISTERED, _PART_SETTING, _AUTOMATION, _OFF, _LYRIC, _ON = range(13)


@dataclass
class ExportResult:
    data: bytes
    tracks: int
    notes: int
    revision: int  # the state the bytes were built from
    route: str
    copies: list[dict[str, Any]] | None = None  # the RMIDI route: each sound the file selects, from where, to where
    # The studio route: each soundfont an instrument the bytes play names by its path, in path order. What the studio
    # holds of each is the assignment's (``soundfont.studio_bank_lsb``), not the bank LSB the bytes send for it.
    selected: tuple[str, ...] | None = None
    warnings: list[str] = field(default_factory=list)


# An instrument's sound numbers on a route: where the synthesizer finds it, as program, bank MSB (CC0) and bank LSB
# (CC32). The build chooses them, for each route (``ROUTES``); nothing after it chooses again.
PatchOf = Callable[[dict[str, Any]], tuple[int, int, int]]

# The routes the build sends the song on: the standard file (``.mid``, ``common.mid``), the studio's synthesizer, and
# the MIDI inside an RMIDI download.
ROUTES = ("file", "studio", "rmidi")


def own_patch(body: dict[str, Any]) -> tuple[int, int, int]:
    """The instrument's own program, bank and bank LSB: what the file sends."""
    return written_patch(body)


def soundfont_patch(bank_lsb_of: dict[str, int]) -> PatchOf:
    """The studio's numbers: its synthesizer holds several soundfonts side by side, each moved to its own bank LSB
    (``bank_lsb_of``, by soundfont path, the one assignment ``soundfont.studio_bank_lsb`` makes; the default
    soundfont keeps 0). An instrument from the default soundfont, which names no path, and one from a soundfont the
    assignment gives no bank LSB are sent at 0 too: for the second that is the default one's position, not its own.

    A soundfont lists its sounds by program and bank only (an SF2 preset has one bank number), so the bank LSB
    position is free to tell the soundfonts apart. An instrument's own bank LSB selects nothing in a soundfont; there
    it plays the sound at its program and bank, as a synthesizer does with a bank LSB it does not have.
    """
    return lambda body: (*written_patch(body)[:2], bank_lsb_of.get(body.get("soundfont") or "", 0))


# --- the RMIDI download's sounds ---------------------------------------------------
# An RMIDI file (``.rmi``) is a MIDI file with a soundfont inside, so it plays with the song's own sounds wherever it
# is opened. The studio builds that soundfont from the copies listed here: each sound is copied from its soundfont to
# the program and bank given, and the MIDI inside selects it there. A sound keeps its own numbers unless a sound from
# another soundfont already has them; then it moves to a free bank at the same program (a drum kit to a free program,
# since drum kits are chosen by program).

SoundKey = tuple[str, int, int, bool]  # soundfont ("" for the default one), program, bank, drum kit


def sound_key(body: dict[str, Any]) -> SoundKey:
    return body.get("soundfont") or "", *written_patch(body)[:2], body_drums(body)


def _rmidi_copies(played: list[tuple[int | None, int, dict[str, Any]]]) -> dict[SoundKey, dict[str, Any]]:
    """Each sound the file selects (``played``: each track's channel, the tick and the sound, in the order they are
    selected), once, by its ``sound_key``: where it comes from, the whole patch the MIDI selects it by in the file (``to_program``,
    ``to_bank`` as the bank MSB, ``to_bank_lsb``), and where the song first selects it on a channel (``first_use``:
    [channel, tick], None when no track with a channel selects it). TOO_MANY_SOUNDS when no number is left for one."""
    seen: dict[SoundKey, dict[str, Any]] = {}
    taken: set[tuple[int, int, bool]] = set()
    for channel, tick, body in played:
        key = sound_key(body)
        if key in seen:
            if seen[key]["first_use"] is None and channel is not None:
                seen[key]["first_use"] = [channel, tick]
            continue
        soundfont, program, bank, drums = key
        if drums:
            to_program, to_bank = _free_number(program, lambda p: (p, 0, True) in taken), 0
        else:
            to_program, to_bank = program, _free_number(bank, lambda b: (program, b, False) in taken)
        if to_program is None or to_bank is None:
            raise BandroomError("TOO_MANY_SOUNDS", f"No free program or bank number for {instrument_name(body)} in the RMIDI soundfont", hint="Use fewer sounds at that program.")
        taken.add((to_program, to_bank, drums))
        seen[key] = {
            "soundfont": soundfont or None, "program": program, "bank": bank, "drums": drums, "name": instrument_name(body),
            "to_program": to_program, "to_bank": to_bank, "to_bank_lsb": 0,
            "first_use": None if channel is None else [channel, tick],
        }
    return seen


def _free_number(own: int, taken: Callable[[int], bool]) -> int | None:
    """A program or bank number for a sound: its ``own`` when that is free, else the first free one of 0-127; None
    when none is."""
    if not taken(own):
        return own
    return next((n for n in DATA_BYTES if not taken(n)), None)


def _route_patch(route: str, decided: Sending, bank_lsb_of: dict[str, int] | None) -> tuple[PatchOf, dict[str, Any]]:
    """The sound numbers the build sends on ``route``, and what they select there (``ExportResult``): for the RMIDI
    route the copies, for the studio the soundfonts it names."""
    played = [(sent.channel, tick, body) for sent in decided.tracks.values() for tick, body in sent.instruments]
    if route == "file":
        return own_patch, {}
    if route == "studio":
        # each soundfont the song selects by its path
        return soundfont_patch(bank_lsb_of or {}), {"selected": tuple(sorted({body["soundfont"] for _, _, body in played if body.get("soundfont")}))}
    if route == "rmidi":
        copies = _rmidi_copies(played)
        placed = {key: (c["to_program"], c["to_bank"], c["to_bank_lsb"]) for key, c in copies.items()}
        return (lambda body: placed[sound_key(body)]), {"copies": list(copies.values())}
    raise ValueError(f"No route {route!r}")


def program_messages(channel: int, body: dict[str, Any], patch: PatchOf = own_patch) -> list[mido.Message]:
    """Choose an instrument on a channel: bank select (CC0, CC32; bank 0 for a General MIDI sound), then the program."""
    program, bank, bank_lsb = patch(body)
    return [
        mido.Message("control_change", channel=channel, control=BANK_SELECT, value=bank),
        mido.Message("control_change", channel=channel, control=BANK_SELECT_LSB, value=bank_lsb),
        mido.Message("program_change", channel=channel, program=program),
    ]


def _channels(tracks: list[tuple[str, dict[str, Any]]], drums: set[str], plays: dict[str, bool]) -> dict[str, int | None]:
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
        elif crowded and not plays[name]:
            out[name] = None
        else:
            out[name] = next(free_channels, None)
    return out


@dataclass(frozen=True)
class TrackSending:
    """What the build sends for one track. Decided once, in ``sending``: the bytes of every route and the views read
    it, and none decides it again."""

    channel: int | None  # None: it plays nothing and gave its channel up, or it plays and found none (the build refuses)
    plays: bool  # whether it plays: notes or automation that reach what plays
    compiled: dict[str, Compiled]  # its clips, compiled, in the sections the song plays
    placed: list[PlacedNote]  # its notes laid out on the song; sent when it has a channel
    # Where its channel selects an instrument, as (tick, instrument body): its own at the start, then the changes the
    # song plays (one whose position is no longer in the song is kept but not played); none without a channel.
    instruments: list[tuple[int, dict[str, Any]]]
    mode: list[tuple[int, dict[str, Any]]]  # its channel mode messages sent, as (tick, entry); none without a channel
    exclusive: list[tuple[int, int, int, mido.Message | mido.MetaMessage]]  # its exclusive events sent; no channel needed
    automation: Automation | None  # what its lanes send (the mix, the pedal, the clips' curves); None without a channel


@dataclass(frozen=True)
class Sending:
    """What the build sends, for every route alike: the one place each of these is decided."""

    revision: int
    layout: Layout
    tracks: dict[str, TrackSending]  # in track order
    exclusive: list[tuple[int, int, int, mido.Message | mido.MetaMessage]]  # the song's own exclusive events sent
    refused: BandroomError | None  # why the song cannot be sent (a track that plays found no channel); then nothing is


def sending(state: dict[str, Any]) -> Sending:
    """Decide what the song sends: each track's channel, whether it plays, the instruments, mode and exclusive
    messages and lane values it sends, and whether the song can be sent at all."""
    layout = song_layout(state)
    tracks = ordered_tracks(state)
    bodies = {name: library_body(state, track["instrument"]) for name, track in tracks}
    drums = {name for name, _ in tracks if body_drums(bodies[name])}
    compiled = {name: layout.compile_track(name, state["clips"].get(name, {})) for name, _ in tracks}
    plays = {name: layout.plays(compiled[name], drums=name in drums) for name, _ in tracks}
    channels = _channels(tracks, drums, plays)
    refused = next((
        BandroomError(
            "TOO_MANY_TRACKS",
            f"A MIDI file carries {CHANNELS} channels: the first drum track and {len(OTHER_CHANNELS)} others; this song has more tracks that play",
            where=name,
            hint="Empty a track the song does not need (write its clips with \"notes\": [] and \"unset\" for the automation they hold, points kept past the end included), or move the notes of several tracks onto fewer tracks.",
        )
        for name, _ in tracks if channels[name] is None and plays[name]
    ), None)
    out: dict[str, TrackSending] = {}
    for name, track in tracks:
        channel = channels[name]
        sends = channel is not None
        changes = [(at, library_body(state, change["instrument"])) for _, at, change in played_entries(layout, track.get("instrument_changes"))]
        out[name] = TrackSending(
            channel=channel,
            plays=plays[name],
            compiled=compiled[name],
            placed=placed_notes(layout, compiled[name], drums=name in drums),
            instruments=[(0, bodies[name]), *changes] if sends else [],
            # one whose position is no longer in the song is kept but not sent
            mode=[(at, entry) for _, at, entry in played_entries(layout, track.get("mode_messages"))] if sends else [],
            exclusive=placed_exclusive(layout, track),
            automation=track_automation(state, track, bodies[name], layout, compiled[name]) if sends else None,
        )
    return Sending(state["revision"], layout, out, placed_exclusive(layout, state.get("song") or {}), refused)


def rpn_values(track: dict[str, Any]) -> list[tuple[int, int, int]]:
    """The registered parameters a track sets, as (parameter, data entry MSB, LSB): bend range (semitones and cents),
    fine tuning (cents as 14 bits, 8192 in tune), coarse tuning (semitones, 64 in tune) and modulation depth range
    (semitones and 128ths of one)."""
    out: list[tuple[int, int, int]] = []
    bend_range = bend_range_of(track)
    if bend_range != DEFAULT_BEND_RANGE:
        semitones, cents = divmod(whole_cents(bend_range), CENTS_PER_SEMITONE)
        out.append((RPN_BEND_RANGE, semitones, cents))
    if "fine_tuning" in track:
        out.append((RPN_FINE_TUNING, *data_entry(CENTER_14_BIT + track["fine_tuning"] * CENTER_14_BIT / CENTS_PER_SEMITONE)))
    if "coarse_tuning" in track:
        out.append((RPN_COARSE_TUNING, CENTER_7_BIT + track["coarse_tuning"], 0))
    if "modulation_depth_range" in track:
        out.append((RPN_MODULATION_DEPTH_RANGE, *data_entry_in_128ths(track["modulation_depth_range"])))
    return out


def _parameter_messages(channel: int, select: tuple[int, int], number: int, msb: int, lsb: int | None) -> list[mido.Message]:
    """Set a parameter: select it by the pair of controllers ``select`` (MSB first), then its data entry MSB (CC6) and,
    when given, LSB (CC38)."""
    pairs = [*zip(select, split_14_bit(number)), (DATA_ENTRY, msb)] + ([(DATA_ENTRY_LSB, lsb)] if lsb is not None else [])
    return [mido.Message("control_change", channel=channel, control=control, value=value) for control, value in pairs]


def rpn_messages(channel: int, values: list[tuple[int, int, int]]) -> list[mido.Message]:
    """Set registered parameters: select each (CC101, CC100), its data entry (CC6, CC38), then select none."""
    out: list[mido.Message] = []
    for number, msb, lsb in values:
        out += _parameter_messages(channel, RPN, number, msb, lsb)
    if out:
        out += [mido.Message("control_change", channel=channel, control=control, value=value) for control, value in zip(RPN, NULL_PARAMETER)]
    return out


def nrpn_messages(channel: int, number: int, msb: int, lsb: int | None) -> list[mido.Message]:
    """Set a non-registered parameter: select it (CC99, CC98), then its data entry MSB (CC6) and, when given, LSB (CC38)."""
    return _parameter_messages(channel, NRPN, number, msb, lsb)


def mode_message(channel: int, entry: dict[str, Any]) -> mido.Message:
    """A channel mode message; mono_on carries how many channels."""
    return mido.Message("control_change", channel=channel, control=MODE_CONTROLLERS[entry["message"]], value=entry.get("channels", 0))


def placed_exclusive(layout: Layout, owner: dict[str, Any]) -> list[tuple[int, int, int, mido.Message | mido.MetaMessage]]:
    """The system exclusive and sequencer-specific events the song or a track places on the song's bars, in the order
    given; one whose position is no longer in the song is kept but not sent."""
    out: list[tuple[int, int, int, mido.Message | mido.MetaMessage]] = []
    for n, at, entry in played_entries(layout, owner.get("system_exclusive")):
        out.append((at, _EXCLUSIVE, n, mido.Message("sysex", data=entry_data(entry))))
    for n, at, entry in played_entries(layout, owner.get("sequencer_specific")):
        out.append((at, _SEQUENCER_SPECIFIC, n, mido.MetaMessage("sequencer_specific", data=entry["data"])))
    return out


def played_entries(layout: Layout, entries: list[dict[str, Any]] | None) -> Iterator[tuple[int, int, dict[str, Any]]]:
    """The entries of a positioned list that the song plays, as (index in the list, song tick, entry), in list order;
    one whose position is no longer in the song is kept but not sent."""
    for n, entry in enumerate(entries or []):
        if (at := layout.played_tick(entry)) is not None:
            yield n, at, entry


def midi_instrument_name(body: dict[str, Any]) -> str:
    """The track's instrument name in the MIDI file: the sound's name, and its soundfont when that is not the default one."""
    name = instrument_name(body)
    return f"{name} ({body['soundfont']})" if body.get("soundfont") else name


def export_bytes(state: dict[str, Any], *, route: str = "file", bank_lsb_of: dict[str, int] | None = None) -> ExportResult:
    """The song as a standard MIDI file, sent on ``route`` (``ROUTES``).

    Every route sends what ``sending`` decides; only the sound numbers differ, and the build chooses them here. The
    file uses each instrument's own program and bank. The studio, which plays several soundfonts at once, gives each
    soundfont its own bank LSB (``bank_lsb_of``); the RMIDI route renumbers the sounds it carries so two soundfonts'
    sounds at the same numbers do not collide, and hands out the copies (``ExportResult.copies``).
    The result names the revision it was built from.
    """
    require_project(state)
    decided = sending(state)
    if decided.refused is not None:
        raise decided.refused
    patch, selects = _route_patch(route, decided, bank_lsb_of)
    layout = decided.layout
    midi = mido.MidiFile(type=1, ticks_per_beat=PPQ, charset="utf-8")
    warnings: list[str] = []

    midi.tracks.append(_conductor(state, layout, decided.exclusive))

    note_count = 0
    for track_name, track in ordered_tracks(state):
        sent = decided.tracks[track_name]
        channel = sent.channel
        clips = state["clips"].get(track_name, {})
        # What the track carries on no channel: its names, texts, system exclusive and sequencer-specific events.
        own: list[tuple[int, int, int, mido.Message | mido.MetaMessage]] = []
        if "device_name" in track:
            own.append((0, _META, 0, mido.MetaMessage("device_name", name=track["device_name"])))
        if "program_name" in track:
            own.append((0, _META, 3, program_name_message(track["program_name"])))
        own += _timed_texts(layout, track.get("texts"), "text", 4)
        own += sent.exclusive
        events: list[tuple[int, int, int, mido.Message | mido.MetaMessage]] = [(0, _META, 0, mido.MetaMessage("track_name", name=track_name)), *own]
        authors = sorted({entry["author"] for entry in clips.values()})
        if authors:
            events.append((0, _META, 1, mido.MetaMessage("text", text=f"bandroom:author={','.join(authors)}")))
        if channel is None:  # it plays nothing and gave its channel way: only what needs none, if anything
            if own:
                midi.tracks.append(_to_track(events, layout.end))
            continue
        if body_drums(sent.instruments[0][1]) and channel != DRUM_CHANNEL:
            events.append((0, _DRUM_PART, 0, mido.Message("sysex", data=drum_part_data(channel))))
        for at, body in sent.instruments:
            events.append((at, _META, 2, mido.MetaMessage("instrument_name", name=midi_instrument_name(body))))
            events += [(at, _PROGRAM, n, message) for n, message in enumerate(program_messages(channel, body, patch))]
        events += [(0, _REGISTERED, n, message) for n, message in enumerate(rpn_messages(channel, rpn_values(track)))]
        events += [(0, _PART_SETTING, n, mido.Message("sysex", data=data)) for n, data in enumerate(part_messages(channel, track.get("gs")))]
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
            events.append((placed.start, _ON, note.pitch, mido.Message("note_on", channel=channel, note=note.pitch, velocity=note.velocity)))
            events.append((placed.end, _OFF, note.pitch, mido.Message("note_off", channel=channel, note=note.pitch, velocity=note.release_velocity)))
            note_count += 1
        # in MIDI lyric events a carriage return ends a line
        events += [(at, kind, n, mido.MetaMessage("lyrics", text=placed.note.lyric.replace("\n", "\r"))) for at, kind, n, placed in lyric_events(sent)]

        # Controller values, pitch bend and pressure: the mix, the pedal and the clips' automation.
        lanes = sent.automation
        assert lanes is not None  # a track with a channel sends its lanes
        for (tick, number), value in lanes.controllers.items():
            events.append((tick, _AUTOMATION, number, mido.Message("control_change", channel=channel, control=number, value=value)))
        for tick, value in lanes.bends.items():
            events.append((tick, _AUTOMATION, 200, mido.Message("pitchwheel", channel=channel, pitch=value)))
        for tick, value in lanes.pressures.items():
            events.append((tick, _AUTOMATION, 201, mido.Message("aftertouch", channel=channel, value=value)))
        for (tick, pitch), value in lanes.key_pressures.items():
            events.append((tick, _AUTOMATION, 300 + pitch, mido.Message("polytouch", channel=channel, note=pitch, value=value)))
        for (tick, number), (msb, lsb) in lanes.parameters.items():
            # Each value selects its parameter again, so the four messages stay together whatever else is sent there.
            events += [(tick, _AUTOMATION, 1000 + number * 4 + n, message) for n, message in enumerate(nrpn_messages(channel, number, msb, lsb))]
        midi.tracks.append(_to_track(events, layout.end))

    buf = io.BytesIO()
    midi.save(file=buf)
    return ExportResult(buf.getvalue(), len(midi.tracks), note_count, decided.revision, route, warnings=warnings, **selects)


def _conductor(state: dict[str, Any], layout: Layout, exclusive: list[tuple[int, int, int, mido.Message | mido.MetaMessage]]) -> mido.MidiTrack:
    song = state["song"]
    # At tick 0, in the order the SMF specification asks: sequence number first, then the name, copyright and the
    # SMPTE start, then time signature, key and tempo.
    events: list[tuple[int, int, int, mido.MetaMessage]] = [
        (0, _META, 1, mido.MetaMessage("track_name", name=song["title"])),
    ]
    if "sequence_number" in song:
        events.append((0, _META, 0, mido.MetaMessage("sequence_number", number=song["sequence_number"])))
    if "copyright" in song:
        events.append((0, _META, 2, mido.MetaMessage("copyright", text=song["copyright"])))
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
        events.append((occurrence.start_tick, _META, 7, mido.MetaMessage("marker", text=occurrence.section)))
    for field, kind, rank in (("markers", "marker", 7), ("cue_points", "cue_marker", 8), ("texts", "text", 9)):
        events += _timed_texts(layout, song.get(field), kind, rank)
    # The song's own system exclusive first, then its effects in the order they must arrive.
    events += exclusive
    for n, data in enumerate(effect_messages(state.get("effects"))):
        events.append((0, _EFFECT, n, mido.Message("sysex", data=data)))
    return _to_track(events, layout.end)


def program_name_message(name: str) -> mido.UnknownMetaMessage:
    """The Program Name meta event (FF 08): the name of the program the track plays, as UTF-8 text."""
    return mido.UnknownMetaMessage(type_byte=PROGRAM_NAME, data=tuple(name.encode("utf-8")))


def _timed_texts(layout: Layout, items: list[dict[str, Any]] | None, kind: str, rank: int) -> list[tuple[int, int, int, mido.MetaMessage]]:
    """Text meta events placed on the song's bars; one whose position is no longer in the song is kept but not played."""
    return [(at, _META, rank, mido.MetaMessage(kind, text=item["text"])) for _, at, item in played_entries(layout, items)]


def event_order(event: tuple[int, int, int, Any]) -> tuple[int, int, int]:
    """The order a track's events go out in, the one order of what is sent: by tick, then by kind (``_META`` ...
    ``_ON``), then by their index within the kind (for lyrics, the note's place in ``TrackSending.placed``)."""
    return event[0], event[1], event[2]


def lyric_events(sent: TrackSending) -> list[tuple[int, int, int, PlacedNote]]:
    """The sung syllables a track sends, as events (tick, ``_LYRIC``, index, the placed note carrying the syllable):
    the file's lyric events, and what a reader of the lyrics takes in ``event_order``."""
    return [(placed.start, _LYRIC, n, placed) for n, placed in enumerate(sent.placed) if placed.note.lyric is not None]


def _to_track(events: list[tuple[int, int, int, Any]], song_end: int) -> mido.MidiTrack:
    track = mido.MidiTrack()
    now = 0
    for tick, _, _, message in sorted(events, key=event_order):
        track.append(message.copy(time=tick - now))
        now = tick
    track.append(mido.MetaMessage("end_of_track", time=max(song_end - now, 0)))
    return track
