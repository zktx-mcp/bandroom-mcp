"""Standard MIDI File export (SMF type 1, PPQ 480).

Track 0 is the conductor: tempo, time signature, key signature and section
markers. Every instrument gets its own track with its name, the agents that
wrote it (a text meta event), a program change and its notes. Sung syllables
are written as lyric meta events on their notes. Drums use channel 10. Each
track also starts with its mix (volume, pan, reverb send, chorus send: the
instrument family's defaults unless the track sets its own), and piano
tracks get sustain pedal changes that follow the chords (see ``mix.py``).
The song's reverb and chorus settings, when set, are system exclusive
messages at the start of the conductor track (see ``effects.py``).

A track's tuning, modulation depth range and bend range are registered
parameters at its start; its channel mode messages sit on the song's bars.

Curves written in clips (controllers, pitch bend, channel and key pressure, NRPN
values; see ``dsl/automation.py``) are filled in between their points. At the
start of every section a track plays, each controller the track uses anywhere
returns to its default unless the clip sets it there, so a clip sounds the same
wherever and however often its section plays.

The same state always produces the same bytes.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from collections.abc import Callable
from typing import Any

import mido

from bandroom.core.gm import instrument_name
from bandroom.core.state import bar_table, ordered_tracks, library_body, played_tick, section_grid, section_layout, section_room, tick_at, track_is_empty
from bandroom.dsl.compile import clip_lyrics, clip_releases, compile_clip, notes_hash
from bandroom.dsl.automation import DEFAULT_BEND_RANGE
from bandroom.dsl.parse import PPQ, parse_time_sig
from bandroom.errors import BandroomError
from bandroom.export.automation import clip_section_ticks, track_automation
from bandroom.export.effects import effect_messages
from bandroom.export.tempo import tempo_points

DRUM_CHANNEL = 9
OTHER_CHANNELS = [c for c in range(16) if c != DRUM_CHANNEL]

# Order of simultaneous events: meta, program change, channel setup, controller, note off, lyric, note on.
_META, _PROGRAM, _SETUP, _AUTOMATION, _OFF, _LYRIC, _ON = range(7)


@dataclass
class ExportResult:
    data: bytes
    tracks: int
    notes: int
    warnings: list[str] = field(default_factory=list)


# An instrument's patch: where the synthesizer finds it, as program, bank MSB (CC0) and bank LSB (CC32).
PatchOf = Callable[[dict[str, Any]], tuple[int, int, int]]


def own_patch(body: dict[str, Any]) -> tuple[int, int, int]:
    """The instrument's own program, bank and bank LSB: what a MIDI file sends."""
    return body["program"], body.get("bank", 0), body.get("bank_lsb", 0)


def soundfont_patch(bank_lsb_of: dict[str, int]) -> PatchOf:
    """Each instrument's patch for a synthesizer that holds several soundfonts side by side, each moved to its own bank
    LSB (``bank_lsb_of``, by soundfont path; the default soundfont keeps 0).

    A soundfont lists its sounds by program and bank only (an SF2 preset has one bank number), so the bank LSB
    position is free to tell the soundfonts apart. An instrument's own bank LSB selects nothing in a soundfont; there
    it plays the sound at its program and bank, as a synthesizer does with a bank LSB it does not have.
    """
    return lambda body: (body["program"], body.get("bank", 0), bank_lsb_of.get(body.get("soundfont") or "", 0))


def program_messages(channel: int, body: dict[str, Any], patch: PatchOf = own_patch) -> list[mido.Message]:
    """Choose an instrument on a channel: bank select (CC0, CC32; bank 0 for a General MIDI sound), then the program."""
    program, bank, bank_lsb = patch(body)
    return [
        mido.Message("control_change", channel=channel, control=0, value=bank),
        mido.Message("control_change", channel=channel, control=32, value=bank_lsb),
        mido.Message("program_change", channel=channel, program=program),
    ]


def track_channels(state: dict[str, Any]) -> dict[str, int | None]:
    """The MIDI channel (0-15) each track plays on: the first drum track on 10 (index 9), the rest in track order.

    Every other channel is free for the other tracks, a second drum track among
    them (it is made a drum part there, see ``drum_part_message``). When a song
    has more such tracks than channels, the ones that play nothing give way: they
    get None and are left out of the file. A track that plays and still finds no
    channel gets None too; the export refuses such a song.
    """
    tracks = ordered_tracks(state)
    drums = [track_name for track_name, track in tracks if library_body(state, track["instrument"]).get("drums", False)]
    others = [track_name for track_name, _ in tracks if not drums or track_name != drums[0]]
    crowded = len(others) > len(OTHER_CHANNELS)
    free_channels = iter(OTHER_CHANNELS)
    out: dict[str, int | None] = {}
    for track_name, track in tracks:
        if drums and track_name == drums[0]:
            out[track_name] = DRUM_CHANNEL
        elif crowded and track_is_empty(state, track_name):
            out[track_name] = None
        else:
            out[track_name] = next(free_channels, None)
    return out


# Registered parameters a track sets at its start: (RPN, track setting).
RPN_BEND_RANGE, RPN_FINE_TUNING, RPN_COARSE_TUNING, RPN_MODULATION_DEPTH_RANGE = 0, 1, 2, 5


def rpn_values(track: dict[str, Any]) -> list[tuple[int, int, int]]:
    """The registered parameters a track sets, as (parameter, data entry MSB, LSB): bend range (semitones and cents),
    fine tuning (cents as 14 bits, 8192 in tune), coarse tuning (semitones, 64 in tune) and modulation depth range
    (semitones and 128ths of one)."""
    out: list[tuple[int, int, int]] = []
    bend_range = track.get("bend_range", DEFAULT_BEND_RANGE)
    if bend_range != DEFAULT_BEND_RANGE:
        out.append((RPN_BEND_RANGE, bend_range, 0))
    if "fine_tuning" in track:
        value = max(0, min(16383, round(8192 + track["fine_tuning"] * 8192 / 100)))
        out.append((RPN_FINE_TUNING, value >> 7, value & 127))
    if "coarse_tuning" in track:
        out.append((RPN_COARSE_TUNING, 64 + track["coarse_tuning"], 0))
    if "modulation_depth_range" in track:
        value = min(16383, round(track["modulation_depth_range"] * 128))
        out.append((RPN_MODULATION_DEPTH_RANGE, value >> 7, value & 127))
    return out


def rpn_messages(channel: int, values: list[tuple[int, int, int]]) -> list[mido.Message]:
    """Set registered parameters: select each (CC101, CC100), its data entry (CC6, CC38), then select none."""
    out: list[mido.Message] = []
    for number, msb, lsb in values:
        for control, value in ((101, number >> 7), (100, number & 127), (6, msb), (38, lsb)):
            out.append(mido.Message("control_change", channel=channel, control=control, value=value))
    if out:
        out += [mido.Message("control_change", channel=channel, control=control, value=127) for control in (101, 100)]
    return out


def nrpn_messages(channel: int, number: int, msb: int, lsb: int | None) -> list[mido.Message]:
    """Set a non-registered parameter: select it (CC99, CC98), then its data entry MSB (CC6) and, when given, LSB (CC38)."""
    pairs = [(99, number >> 7), (98, number & 127), (6, msb)] + ([(38, lsb)] if lsb is not None else [])
    return [mido.Message("control_change", channel=channel, control=control, value=value) for control, value in pairs]


# Channel mode messages by name: their controller number and value.
MODE_CONTROLLERS = {
    "all_sound_off": 120, "reset_all_controllers": 121, "all_notes_off": 123,
    "omni_off": 124, "omni_on": 125, "mono_on": 126, "poly_on": 127,
}  # fmt: skip


def mode_message(channel: int, entry: dict[str, Any]) -> mido.Message:
    """A channel mode message; mono_on carries how many channels."""
    return mido.Message("control_change", channel=channel, control=MODE_CONTROLLERS[entry["message"]], value=entry.get("channels", 0))


def drum_part_message(channel: int) -> mido.Message:
    """Roland GS: play this channel as a drum part (Use for Rhythm Part, map 1), for a drum track off channel 10."""
    part = 0x10 | (0 if channel == DRUM_CHANNEL else channel + 1 if channel < DRUM_CHANNEL else channel)
    address_and_data = [0x40, part, 0x15, 0x01]
    checksum = (128 - sum(address_and_data) % 128) % 128
    return mido.Message("sysex", data=[0x41, 0x10, 0x42, 0x12, *address_and_data, checksum])


def midi_instrument_name(body: dict[str, Any]) -> str:
    """The track's instrument name in the MIDI file: the sound's name, and its soundfont when that is not the default one."""
    name = instrument_name(body)
    return f"{name} ({body['soundfont']})" if body.get("soundfont") else name


def export_bytes(state: dict[str, Any], *, patch: PatchOf = own_patch) -> ExportResult:
    """The song as a standard MIDI file.

    ``patch`` gives each instrument's patch: program, bank MSB and bank LSB. The MIDI file uses the instrument's own program and bank. The
    studio, which plays several soundfonts at once, gives each soundfont its own bank LSB; an RMIDI file renumbers
    the sounds it carries so two soundfonts' sounds at the same numbers do not collide.
    """
    if state.get("song") is None:
        raise BandroomError("NO_PROJECT", "The project has not been created yet")
    midi = mido.MidiFile(type=1, ticks_per_beat=PPQ, charset="utf-8")
    layout = section_layout(state)
    song_end = sum(occurrence.ticks for occurrence in layout)
    warnings: list[str] = []

    midi.tracks.append(_conductor(state, layout, song_end))

    channels = track_channels(state)
    bars = bar_table(state)
    note_count = 0
    for track_name, track in ordered_tracks(state):
        instrument = library_body(state, track["instrument"])
        channel = channels[track_name]
        if channel is None:
            if track_is_empty(state, track_name):
                continue  # nothing to play and no channel left: not in the file
            raise BandroomError(
                "TOO_MANY_TRACKS",
                "A MIDI file carries 16 channels: the first drum track and 15 others; this song has more tracks that play",
                where=track_name,
                hint="Empty a track the song does not need (write its clips with \"notes\": [] and no automation), or move the notes of several tracks onto fewer tracks.",
            )
        events: list[tuple[int, int, int, mido.Message | mido.MetaMessage]] = [
            (0, _META, 0, mido.MetaMessage("track_name", name=track_name)),
        ]
        clips = state["clips"].get(track_name, {})
        authors = sorted({entry["author"] for entry in clips.values()})
        if authors:
            events.append((0, _META, 1, mido.MetaMessage("text", text=f"bandroom:author={','.join(authors)}")))
        if "device_name" in track:
            events.append((0, _META, 0, mido.MetaMessage("device_name", name=track["device_name"])))
        if "program_name" in track:
            events.append((0, _META, 3, program_name_message(track["program_name"])))
        events += _timed_texts(bars, track.get("texts"), "text", 4)
        if instrument.get("drums", False) and channel != DRUM_CHANNEL:
            events.append((0, _PROGRAM, -1, drum_part_message(channel)))
        events.append((0, _META, 2, mido.MetaMessage("instrument_name", name=midi_instrument_name(instrument))))
        events += [(0, _PROGRAM, n, message) for n, message in enumerate(program_messages(channel, instrument, patch))]
        for change in track.get("instrument_changes", []):  # a change whose place is no longer in the song is kept but not played
            at = played_tick(bars, change)
            if at is not None:
                body = library_body(state, change["instrument"])
                events.append((at, _META, 2, mido.MetaMessage("instrument_name", name=midi_instrument_name(body))))
                events += [(at, _PROGRAM, n, message) for n, message in enumerate(program_messages(channel, body, patch))]
        rpns = rpn_messages(channel, rpn_values(track))
        events += [(0, _SETUP, n, message) for n, message in enumerate(rpns)]
        for n, entry in enumerate(track.get("mode_messages", [])):  # one whose place is no longer in the song is kept but not sent
            at = played_tick(bars, entry)
            if at is None:
                continue
            # Before the track's setup on the same tick. After a reset of all controllers the registered parameters
            # go out again: synthesizers differ in whether the reset returns them to their defaults.
            first = -10000 + n * 100
            events.append((at, _SETUP, first, mode_message(channel, entry)))
            if entry["message"] == "reset_all_controllers" and at > 0:
                events += [(at, _SETUP, first + 1 + k, message) for k, message in enumerate(rpns)]

        compiled: dict[str, list[tuple[int, int, int, int]]] = {}
        lyrics: dict[str, list[tuple[int, int, str]]] = {}
        releases: dict[str, dict[tuple[int, int, int, int], list[int]]] = {}
        for section, entry in sorted(clips.items()):
            where = f"{track_name}@{section}"
            ticks = clip_section_ticks(layout, section)
            grid = section_grid(state, section)
            notes, compiler = compile_clip(entry["clip"], grid, ticks, room=section_room(state, section), where=where)
            if notes_hash(notes, compiler) != entry["compiled_hash"]:
                warnings.append(f"{where}: compiled notes differ from when the clip was written ({entry['compiler']} -> {compiler})")
            compiled[section] = notes
            lyrics[section] = clip_lyrics(entry["clip"], grid, where=where)
            releases[section] = clip_releases(entry["clip"], grid, where=where)

        for occurrence in layout:
            if occurrence.name not in compiled:
                continue
            at = occurrence.start_tick
            off = {note: iter(values) for note, values in releases[occurrence.name].items()}
            # Notes of one pitch may overlap. Starts and ends go out in time order (an end before a start on the
            # same tick), so a reader that pairs each end with the earliest open start gets the notes back.
            for note in compiled[occurrence.name]:
                start, duration, pitch, velocity = note
                events.append((at + start, _ON, pitch, mido.Message("note_on", channel=channel, note=pitch, velocity=velocity)))
                release = next(off[note], 0) if note in off else 0
                events.append((at + start + duration, _OFF, pitch, mido.Message("note_off", channel=channel, note=pitch, velocity=release)))
                note_count += 1
            for n, (start, _, text) in enumerate(lyrics[occurrence.name]):
                # In MIDI lyric events a carriage return ends a line.
                events.append((at + start, _LYRIC, n, mido.MetaMessage("lyrics", text=text.replace("\n", "\r"))))

        # Controller values, pitch bend and pressure: the mix, the pedal and the clips' automation.
        sent = track_automation(state, track_name, track, instrument, layout)
        for (tick, number), value in sent.controllers.items():
            events.append((tick, _AUTOMATION, number, mido.Message("control_change", channel=channel, control=number, value=value)))
        for tick, value in sent.bends.items():
            events.append((tick, _AUTOMATION, 200, mido.Message("pitchwheel", channel=channel, pitch=value)))
        for tick, value in sent.pressures.items():
            events.append((tick, _AUTOMATION, 201, mido.Message("aftertouch", channel=channel, value=value)))
        for (tick, pitch), value in sent.key_pressures.items():
            events.append((tick, _AUTOMATION, 300 + pitch, mido.Message("polytouch", channel=channel, note=pitch, value=value)))
        for (tick, number), (msb, lsb) in sent.parameters.items():
            # Each value selects its parameter again, so the four messages stay together whatever else is sent there.
            events += [(tick, _AUTOMATION, 1000 + number * 4 + n, message) for n, message in enumerate(nrpn_messages(channel, number, msb, lsb))]
        midi.tracks.append(_to_track(events, song_end))

    buf = io.BytesIO()
    midi.save(file=buf)
    return ExportResult(buf.getvalue(), len(midi.tracks), note_count, warnings)


def _conductor(state: dict[str, Any], layout: list[Any], song_end: int) -> mido.MidiTrack:
    song = state["song"]
    start = parse_time_sig(song["time_sig"])
    # At tick 0, in the order the SMF specification asks: sequence number first, then the name, copyright and the
    # SMPTE start, then time signature, key and tempo.
    events: list[tuple[int, int, int, mido.MetaMessage]] = [
        (0, _META, 1, mido.MetaMessage("track_name", name=song["title"])),
        (0, _META, 4, mido.MetaMessage("time_signature", numerator=start.numerator, denominator=start.denominator)),
        (0, _META, 5, mido.MetaMessage("key_signature", key=song["key"])),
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
    # Time signature and key changes, where the bar they belong to starts.
    bars = bar_table(state)
    for previous, bar in zip(bars, bars[1:]):
        if (bar.numerator, bar.denominator) != (previous.numerator, previous.denominator):
            events.append((bar.start, _META, 4, mido.MetaMessage("time_signature", numerator=bar.numerator, denominator=bar.denominator)))
    for change in song.get("key_changes") or []:
        if change["bar"] <= len(bars):
            events.append((tick_at(bars, change["bar"]), _META, 5, mido.MetaMessage("key_signature", key=change["key"])))
    for tick, bpm in tempo_points(state):
        events.append((tick, _META, 6, mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm))))
    for occurrence in layout:  # each section's name, then the song's own markers
        events.append((occurrence.start_tick, _META, 7, mido.MetaMessage("marker", text=occurrence.name)))
    for field, kind, rank in (("markers", "marker", 7), ("cue_points", "cue_marker", 8), ("texts", "text", 9)):
        events += _timed_texts(bars, song.get(field), kind, rank)
    # The song's reverb and chorus, in the order they must arrive.
    for n, data in enumerate(effect_messages(state.get("effects"))):
        events.append((0, _SETUP, n, mido.Message("sysex", data=data)))
    return _to_track(events, song_end)


PROGRAM_NAME = 0x08  # the Program Name meta event, which mido has no name for


def program_name_message(name: str) -> mido.UnknownMetaMessage:
    """The Program Name meta event (FF 08): the name of the program the track plays, as UTF-8 text."""
    return mido.UnknownMetaMessage(type_byte=PROGRAM_NAME, data=tuple(name.encode("utf-8")))


def _timed_texts(bars: list[Any], items: list[dict[str, Any]] | None, kind: str, rank: int) -> list[tuple[int, int, int, mido.MetaMessage]]:
    """Text meta events placed on the song's bars; one whose place is no longer in the song is kept but not played."""
    out = []
    for item in items or []:
        at = played_tick(bars, item)
        if at is not None:
            out.append((at, _META, rank, mido.MetaMessage(kind, text=item["text"])))
    return out


def _to_track(events: list[tuple[int, int, int, Any]], song_end: int) -> mido.MidiTrack:
    track = mido.MidiTrack()
    now = 0
    for tick, _, _, message in sorted(events, key=lambda e: (e[0], e[1], e[2])):
        track.append(message.copy(time=tick - now))
        now = tick
    track.append(mido.MetaMessage("end_of_track", time=max(song_end - now, 0)))
    return track
