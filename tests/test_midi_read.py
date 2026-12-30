"""Reading MIDI files and comparing them by meaning (bandroom.midi)."""

from __future__ import annotations

import io
from itertools import accumulate

import mido
import pytest

from bandroom.errors import BandroomError
from bandroom.export.effects import SETTINGS
from bandroom.export.system_exclusive import PART_SETTINGS, RESET_MESSAGES, RHYTHM_PART, drum_part_data, gs_data, gs_part
from bandroom.midi.compare import compare
from bandroom.midi.read import paired_notes, read_midi, text_of

from .conftest import GOLDEN


END = bytes.fromhex("00FF2F00")


def smf(*tracks: str, fmt: int = 1, ppq: int = 480) -> bytes:
    """A Standard MIDI File from tracks written as hex, each without its end-of-track event."""
    out = b"MThd" + (6).to_bytes(4, "big") + fmt.to_bytes(2, "big") + len(tracks).to_bytes(2, "big") + ppq.to_bytes(2, "big")
    for text in tracks:
        data = bytes.fromhex(text.replace(" ", "")) + END
        out += b"MTrk" + len(data).to_bytes(4, "big") + data
    return out


def same(a: bytes, b: bytes) -> bool:
    return compare(read_midi(a), read_midi(b)) == []


NOTE = "00 90 3C 64  8360 80 3C 40"  # C4 on at 0 (velocity 100), off at 480 (release 64)


def test_spellings_without_meaning_are_the_same() -> None:
    running_status_and_zero_velocity = "00 90 3C 64  8360 3C 00"  # the off written as a Note On, velocity 0, running status
    assert same(smf(NOTE), smf(running_status_and_zero_velocity))
    # Two channels' messages, or two kinds of meta event, at one tick: their order means nothing.
    assert same(smf("00 B0 07 64  00 C1 05"), smf("00 C1 05  00 B0 07 64"))
    assert same(smf("00 FF03 02 4142  00 FF01 01 58"), smf("00 FF01 01 58  00 FF03 02 4142"))


def test_one_changed_event_is_found_where_it_is() -> None:
    differences = compare(read_midi(smf(NOTE)), read_midi(smf("00 90 3C 65  8360 80 3C 40")))
    assert len(differences) == 1
    d = differences[0]
    assert (d.track, d.tick, d.group) == (0, 0, "channel 1") and "velocity=101" in str(d)


@pytest.mark.parametrize(
    ("left", "right", "group"),
    [
        ("00 B0 65 00  00 B0 64 00  00 B0 06 0C", "00 B0 06 0C  00 B0 65 00  00 B0 64 00", "channel 1"),  # select, then set
        ("00 90 3C 64  8360 80 3C 40  00 90 3C 64  8360 80 3C 40", "00 90 3C 64  8360 90 3C 64  00 80 3C 40  8360 80 3C 40", "channel 1"),  # off then on
        ("00 F0 03 7E 7F F7  00 F0 03 41 10 F7", "00 F0 03 41 10 F7  00 F0 03 7E 7F F7", "system exclusive"),
    ],
)
def test_order_that_matters_is_compared(left: str, right: str, group: str) -> None:
    differences = compare(read_midi(smf(left)), read_midi(smf(right)))
    assert differences and {d.group for d in differences} == {group}


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("00 B0 00 01  00 C0 05", "00 C0 05  00 B0 00 01"),  # bank select, then the program it picks
        ("00 C0 05  00 90 3C 64  8360 80 3C 40", "00 90 3C 64  00 C0 05  8360 80 3C 40"),  # the sound a note starts with
        ("00 B0 79 00  00 B0 0B 50", "00 B0 0B 50  00 B0 79 00"),  # a reset of all controllers, then a new expression
        ("00 90 3C 64  8360 B0 40 7F  00 80 3C 40", "00 90 3C 64  8360 80 3C 40  00 B0 40 7F"),  # the pedal holds the note, or comes too late
    ],
)
def test_order_of_one_channels_messages_at_one_tick_is_compared(left: str, right: str) -> None:
    assert {d.group for d in compare(read_midi(smf(left)), read_midi(smf(right)))} == {"channel 1"}


def sysex(data: list[int], delta: int = 0) -> str:
    """A system exclusive event, written as hex (a delta below 128 ticks)."""
    return f"{delta:02X} F0 {len(data) + 1:02X} {bytes(data).hex(' ')} F7"


PREFIX_2 = "00 FF20 01 01"  # a channel prefix: channel 2
BASS = "00 FF04 04 42617373"  # the instrument name "Bass"
BASS_PROGRAM = "00 FF08 04 42617373"  # the program name "Bass"
PIANO_PROGRAM = "00 FF08 05 5069616E6F"  # the program name "Piano"
SELECTIONS = ("00 B0 00 00  00 B0 20 00  00 C0 00  00 90 3C 64", "00 B0 00 00  00 B0 20 01  00 C0 00  78 80 3C 40")  # bank 0/0 program 0 and a note, then bank 0/1 program 0


@pytest.mark.parametrize(
    ("fmt", "left", "right", "shown"),
    [
        (1, f"{PREFIX_2}  {BASS}", f"{BASS}  {PREFIX_2}",  # the name is channel 2's, or no channel's
         ("instrument_name(name='Bass') under prefix channel 2", "instrument_name(name='Bass')")),
        (0, f"{PREFIX_2}  {BASS}  00 C0 05", f"{PREFIX_2}  00 C0 05  {BASS}",  # a channel message ends the prefix first
         ("instrument_name(name='Bass') under prefix channel 2", "instrument_name(name='Bass')")),
        (0, f"{BASS_PROGRAM}  00 C0 20  00 C1 21", f"00 C0 20  {BASS_PROGRAM}  00 C1 21",  # the program change it names
         ("program_name(name='Bass') naming program change 1 of channel 1 at tick 0: program 32",
          "program_name(name='Bass') naming program change 1 of channel 2 at tick 0: program 33")),
        (0, f"{PIANO_PROGRAM}  {SELECTIONS[0]}  {SELECTIONS[1]}", f"{SELECTIONS[0]}  {PIANO_PROGRAM}  {SELECTIONS[1]}",  # the same program, another bank
         ("program_name(name='Piano') naming program change 1 of channel 1 at tick 0: bank select 0, bank select LSB 0, program 0",
          "program_name(name='Piano') naming program change 2 of channel 1 at tick 0: bank select 0, bank select LSB 1, program 0")),
        # A selection immediately after the name, or something else first: then it names none.
        (0, f"{BASS_PROGRAM}  00 B0 07 64  00 C0 20", f"00 B0 07 64  {BASS_PROGRAM}  00 C0 20",  # a controller in between
         ("program_name(name='Bass')", "program_name(name='Bass') naming program change 1 of channel 1 at tick 0: program 32")),
        (0, f"{BASS_PROGRAM}  00 FF7F 01 7D  00 C0 20", f"00 FF7F 01 7D  {BASS_PROGRAM}  00 C0 20",  # a meta event in between
         ("program_name(name='Bass')", "program_name(name='Bass') naming program change 1 of channel 1 at tick 0: program 32")),
        (0, f"{BASS_PROGRAM}  00 B1 00 01  00 C0 20", f"00 B1 00 01  {BASS_PROGRAM}  00 C0 20",  # another channel's bank select
         ("program_name(name='Bass')", "program_name(name='Bass') naming program change 1 of channel 1 at tick 0: program 32")),
    ],
)
def test_what_the_file_attaches_an_event_to_is_compared_with_it(fmt: int, left: str, right: str, shown: tuple[str, str]) -> None:
    differences = compare(read_midi(smf(left, fmt=fmt)), read_midi(smf(right, fmt=fmt)))
    assert [(d.left, d.right) for d in differences] == [((shown[0],), (shown[1],))]


def test_an_attachment_kept_is_the_same() -> None:
    # The name stays channel 2's, and the end of the track no channel's; the two programs act apart.
    assert same(smf(f"{PREFIX_2}  {BASS}  00 C0 05  00 C1 06", fmt=0), smf(f"00 C1 06  {PREFIX_2}  {BASS}  00 C0 05", fmt=0))


PORT_1, PORT_2 = "00 FF21 01 00", "00 FF21 01 01"  # the port event of the first port, and of the second


def test_a_message_is_of_the_port_its_track_named_last() -> None:
    moved = compare(read_midi(smf(f"{PORT_2}  00 C0 05")), read_midi(smf(f"00 C0 05  {PORT_2}")))
    assert {(d.group, d.left, d.right) for d in moved} == {
        ("port 2 channel 1", ("program_change(program=5) on port 2 channel 1",), ()), ("channel 1", (), ("program_change(program=5) on channel 1",))}
    # A file that names no port leaves it to its reader: that is not the first port.
    assert {d.group for d in compare(read_midi(smf(NOTE)), read_midi(smf(f"{PORT_1}  {NOTE}")))} == {"midi_port", "channel 1", "port 1 channel 1"}
    # The same channel and key on two ports are two notes, each ended on its own.
    notes, left = paired_notes(read_midi(smf(f"{PORT_1}  00 90 3C 64  {PORT_2}  00 90 3C 50  78 80 3C 40  {PORT_1}  78 80 3C 40")).events)
    assert left == [] and [(n.port, n.velocity, n.duration) for n in notes] == [(1, 100, 240), (2, 80, 120)]


def test_a_long_value_is_compared_whole() -> None:
    long = list(range(1, 17))
    differences = compare(read_midi(smf(sysex(long))), read_midi(smf(sysex([*long[:-1], 0x7F]))))
    assert [d.group for d in differences] == ["system exclusive"] and differences[0].left != differences[0].right


RHYTHM_1 = sysex(drum_part_data(0))  # part 1 (channel 1) plays as drums
EFX = PART_SETTINGS["efx"]


def drum_map(channel: int, value: int) -> str:
    """The rhythm part setting of a channel's part (0-15): 0 off, 1 or 2 a drum map."""
    return sysex(RHYTHM_PART.message(value, gs_part(channel)))


@pytest.mark.parametrize(
    ("before", "first", "second"),
    [
        ("", RHYTHM_1, "00 C1 05"),  # a part setting and another channel's program
        (sysex(SETTINGS["reverb"]["level"].message(64)), RHYTHM_1, "00 C1 05"),  # after a song effect setting
        (sysex(gs_data((0x40, 0x11, 0x02), 1)) + sysex(RESET_MESSAGES["gs_reset"]), RHYTHM_1, "00 C1 05"),  # after a reset
        ("", "00 C9 05", "00 C1 05"),  # channel 10 plays drum map 1 and channel 2 none
        (drum_map(0, 2), "00 C0 05", "00 C9 05"),  # channel 1 plays drum map 2, channel 10 map 1
        (drum_map(9, 0) + RHYTHM_1, "00 C0 05", "00 C9 05"),  # channel 10 taken out of drum map 1
    ],
)
def test_order_the_file_shows_independent_is_not_compared(before: str, first: str, second: str) -> None:
    head = (before or "00 FF01 01 58",)  # a conductor track holding what is sent before
    assert same(smf(*head, f"{first}  {second}"), smf(*head, f"{second}  {first}"))


@pytest.mark.parametrize(
    ("before", "first", "second"),
    [
        ("", RHYTHM_1, "00 C0 05"),  # a part setting and its own channel's program
        ("", sysex(gs_data((0x40, 0x11, 0x02), 1)), "00 C1 05"),  # part 1 set to receive channel 2, and channel 2's program
        (sysex(gs_data((0x40, 0x11, 0x02), 1)), RHYTHM_1, "00 C1 05"),  # after it, which part plays channel 2 is not shown
        ("", sysex(RESET_MESSAGES["gm_on"]), "00 C1 05"),  # a reset and what it would undo
        (sysex(EFX.message(True, 1)) + sysex(EFX.message(True, 2)), "00 B0 01 00", "00 B1 01 7F"),  # one shared effect's control
        (RHYTHM_1, "00 C0 05", "00 C9 05"),  # channels 1 and 10 play drum map 1: either program selects its drum set
        (drum_map(0, 2) + drum_map(9, 2), "00 C0 05", "00 C9 05"),  # both moved to drum map 2
        (drum_map(0, 3), "00 C0 05", "00 C1 05"),  # a value the setting does not take shows nothing
    ],
)
def test_order_that_may_act_between_groups_is_compared(before: str, first: str, second: str) -> None:
    head = (before or "00 FF01 01 58",)
    differences = compare(read_midi(smf(*head, f"{first}  {second}")), read_midi(smf(*head, f"{second}  {first}")))
    assert [d.group.startswith("order of ") for d in differences] == [True]


RECEIVE_2 = sysex(gs_data((0x40, 0x11, 0x02), 1))  # part 1 set to receive channel 2: after it, which part plays channel 2 is not shown
GS_RESET = RESET_MESSAGES["gs_reset"]
PAIR_AT_2 = (f"{sysex(drum_part_data(0), 2)}  00 C1 05", f"02 C1 05  {RHYTHM_1}")  # a part setting and channel 2's program at tick 2, swapped
PATTERN_PAIR = tuple(f"{RECEIVE_2}  {pair}" for pair in PAIR_AT_2)
DEVICE_A, DEVICE_B = "00 FF09 01 41", "00 FF09 01 42"  # device names "A" and "B"


def on_devices(reset_device: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """A receive channel sent to device A, a reset at tick 1 to ``reset_device``, then the pair to device A, swapped."""
    head = (f"{DEVICE_A}  {RECEIVE_2}", f"{reset_device}  {sysex(GS_RESET, 1)}")
    left, right = ((*head, f"{DEVICE_A}  {pair}") for pair in PAIR_AT_2)
    return left, right


OMNI_ON, OMNI_OFF, POLY_ON = "B0 7D 00", "B0 7C 00", "B0 7F 00"  # channel mode messages on channel 1


def crossing(modes: tuple[str, ...], message: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Channel mode messages at tick 0, then a channel 1 message and a channel 2 note at tick 24, swapped (the note ends
    at tick 144)."""
    head = "  ".join(f"00 {mode}" for mode in modes)
    return (f"{head}  18 {message}  00 91 3C 64  78 81 3C 40",), (f"{head}  18 91 3C 64  00 {message}  78 81 3C 40",)


def pedal_crossing(basic: int, last: str, pedal: int, voice: int) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Omni Off then ``last`` (a mode message's controller and value) on channel ``basic`` at tick 0, a note on channel
    ``voice`` from tick 24, then at tick 144 a sustain pedal down on channel ``pedal`` and the note's end, swapped (the
    pedal is let go at tick 264). Channels count from 0."""
    head = f"00 B{basic:X} 7C 00  00 B{basic:X} {last}  18 9{voice:X} 3C 64"
    down, off, up = f"B{pedal:X} 40 7F", f"8{voice:X} 3C 40", f"B{pedal:X} 40 00"
    return (f"{head}  78 {down}  00 {off}  78 {up}",), (f"{head}  78 {off}  00 {down}  78 {up}",)


@pytest.mark.parametrize(
    ("fmt", "left", "right", "compared"),
    [
        (1, (RECEIVE_2, f"{sysex(GS_RESET)}  {RHYTHM_1}  00 C1 05"), (RECEIVE_2, f"{sysex(GS_RESET)}  00 C1 05  {RHYTHM_1}"), False),  # a reset before them at the tick
        (1, (RECEIVE_2, f"{RHYTHM_1}  00 C1 05  {sysex(GS_RESET)}"), (RECEIVE_2, f"00 C1 05  {RHYTHM_1}  {sysex(GS_RESET)}"), True),  # a reset after them
        (1, ("00 FF01 01 58", f"00 B0 07 64  00 C1 05  {RECEIVE_2}"), ("00 FF01 01 58", f"00 C1 05  00 B0 07 64  {RECEIVE_2}"), False),  # a receive channel after them
        (1, (PATTERN_PAIR[0], sysex(GS_RESET, 1)), (PATTERN_PAIR[1], sysex(GS_RESET, 1)), False),  # another track's reset at tick 1 is sent before them
        (2, (PATTERN_PAIR[0], sysex(GS_RESET, 1)), (PATTERN_PAIR[1], sysex(GS_RESET, 1)), True),  # another pattern's is not
        (1, *on_devices(DEVICE_B), True),  # a reset to another device
        (1, *on_devices(DEVICE_A), False),  # a reset to the same device
        (0, *crossing((OMNI_ON,), "C0 05"), True),  # Omni On: the receiver of channel 1 takes channel 2 too
        (0, *crossing((OMNI_OFF,), "C0 05"), False),  # Omni Off
        (0, *crossing((OMNI_OFF, POLY_ON), "B0 7E 02"), True),  # Mono On for two channels takes channel 2 from there on
        (0, *crossing((OMNI_OFF, "B0 7E 02"), POLY_ON), True),  # Poly On gives it back from there on
        (0, *crossing((OMNI_OFF, POLY_ON), "B0 7E 00"), True),  # Mono On for every channel from channel 1
        (0, *crossing((OMNI_OFF, POLY_ON), "B0 7E 01"), False),  # Mono On for channel 1 alone
        # Poly On on channel 1 is a mode message of channel 1's receiver only, not a controller on the global controller
        # channel of channel 2's receiver
        (0, *crossing((OMNI_OFF, "B0 7E 01", "B1 7C 00", "B1 7E 02"), POLY_ON), False),
        (0, *pedal_crossing(5, "7E 02", 4, 6), True),  # Mono on channel 6: a controller on channel 5, its global controller channel
        (0, *pedal_crossing(0, "7E 02", 15, 1), True),  # Mono on channel 1: channel 16
        (0, *pedal_crossing(5, "7E 02", 3, 6), False),  # a controller on channel 4
        (0, *pedal_crossing(5, "7F 00", 4, 6), False),  # Poly mode: no global controller channel
    ],
)
def test_what_the_file_shows_is_read_where_each_message_is_sent(fmt: int, left: tuple[str, ...], right: tuple[str, ...], compared: bool) -> None:
    differences = compare(read_midi(smf(*left, fmt=fmt)), read_midi(smf(*right, fmt=fmt)))
    assert [d.group.startswith("order of ") for d in differences] == ([True] if compared else [])


def test_order_is_compared_beside_a_changed_group_and_shows_each_channel() -> None:
    gm_on = sysex(RESET_MESSAGES["gm_on"])
    differences = compare(read_midi(smf(f"00 FF03 01 41  {gm_on}  00 C1 05")), read_midi(smf(f"00 FF03 01 42  00 C1 05  {gm_on}")))
    assert [d.group for d in differences] == ["order of system exclusive, channel 2", "track_name"]
    shared = sysex(EFX.message(True, 1)) + sysex(EFX.message(True, 2))
    (d,) = compare(read_midi(smf(shared, "00 B0 01 40  00 B1 01 40")), read_midi(smf(shared, "00 B1 01 40  00 B0 01 40")))
    assert d.left == ("control_change(control=1, value=64) on channel 1", "control_change(control=1, value=64) on channel 2") and d.right == d.left[::-1]


def test_header_differences() -> None:
    assert [d.group for d in compare(read_midi(smf(NOTE)), read_midi(smf(NOTE, ppq=960)))] == ["header"]
    assert [d.group for d in compare(read_midi(smf(NOTE)), read_midi(smf(NOTE, NOTE)))][0] == "header"


def test_text_is_read_as_utf8_when_it_is() -> None:
    text = "ゴールデン".encode()
    midi = read_midi(smf(f"00 FF03 {len(text):02X} {text.hex()}  00 FF01 02 E9FF"))
    name, other = midi.track(0)[0], midi.track(0)[1]
    assert text_of(name) == "ゴールデン" and text_of(other) == "éÿ"  # not UTF-8: one byte per character


def test_not_a_midi_file() -> None:
    with pytest.raises(BandroomError) as exc:
        read_midi(b"RIFF....sfbk")
    assert exc.value.code == "BAD_MIDI" and exc.value.hint


@pytest.mark.parametrize(
    "data",
    [
        smf("00 FF59 02 08 00"),  # a key signature of 8 sharps
        smf("00 FF59 02 00 02"),  # a key signature neither major nor minor
        smf(NOTE)[:12] + bytes([0xE7, 0x28]) + smf(NOTE)[14:],  # SMPTE time: 25 frames a second, 40 ticks a frame
        smf("00 FF01 0A 41", NOTE),  # a text longer than what is left of its track's chunk
        smf(f"{sysex([0x7D])}  00 3C 64"),  # a data byte after system exclusive: no running status to take
        smf("00 90 3C 50  78 FF05 02 6C61  78 3C 00"),  # nor after a meta event (a lyric); across a delta time alone it is kept (test_spellings_...)
    ],
)
def test_a_file_that_cannot_be_read_as_it_is_is_refused(data: bytes) -> None:
    with pytest.raises(BandroomError) as exc:
        read_midi(data)
    assert exc.value.code == "BAD_MIDI" and exc.value.hint


def test_every_delta_counts_an_unknown_meta_events_too() -> None:
    unknown_late = "8360 FF60 01 00  00 90 3C 64  8360 80 3C 40"  # a meta event of a type with no name, at tick 480
    midi = read_midi(smf(unknown_late))
    assert [(e.kind, e.tick) for e in midi.track(0)] == [("unknown_meta", 480), ("note_on", 480), ("note_off", 960), ("end_of_track", 960)]
    assert [d.group for d in compare(midi, read_midi(smf("00 FF60 01 00  8360 90 3C 64  8360 80 3C 40")))] == ["unknown_meta", "unknown_meta"]


def vlq(number: int) -> str:
    """A variable-length quantity, as hex."""
    out = [number & 0x7F]
    while number := number >> 7:
        out.insert(0, number & 0x7F | 0x80)
    return bytes(out).hex()


@pytest.mark.parametrize("length", [127, 128, 129])  # 128 is the first length written in two bytes (81 00)
def test_a_meta_events_data_is_read_as_its_length_gives_it(length: int) -> None:
    data = bytes([0x7D, *range(length - 1)])  # sequencer-specific data, manufacturer ID first
    (event, _) = read_midi(smf(f"00 FF7F {vlq(length)} {data.hex()}")).track(0)
    assert (event.kind, bytes(event.get("data"))) == ("sequencer_specific", data)


def test_unknown_meta_events_of_other_data_differ() -> None:
    data = bytes(range(128))
    left, right = (read_midi(smf(f"00 FF60 {vlq(len(body))} {body.hex()}")) for body in (data, b"\0" + data))
    assert [d.group for d in compare(left, right)] == ["unknown_meta"]


def test_a_long_text_is_read_whole() -> None:
    text = b"a" * 1_000_001  # past the most the MIDI library reads of one message
    (event, _) = read_midi(smf(f"00 FF01 {vlq(len(text))} {text.hex()}")).track(0)
    assert (event.kind, len(text_of(event))) == ("text", len(text))


def test_bandroom_files_read_back_whole() -> None:
    """Every message of every track becomes one event at its own tick: nothing in a file Bandroom wrote is dropped."""
    for name in sorted(path.name for path in GOLDEN.glob("*.mid")):
        data = (GOLDEN / name).read_bytes()
        midi = read_midi(data)
        ticks = [tick for track in mido.MidiFile(file=io.BytesIO(data)).tracks for tick in accumulate(message.time for message in track)]
        assert [event.tick for event in midi.events] == ticks, name  # every event of every track, in file order
        assert midi.format == 1 and midi.ticks_per_beat == 480 and midi.events[-1].kind == "end_of_track"
