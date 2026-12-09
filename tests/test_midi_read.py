"""Reading MIDI files and comparing them by meaning (bandroom.midi)."""

from __future__ import annotations

import io

import mido
import pytest

from bandroom.errors import BandroomError
from bandroom.midi.compare import compare
from bandroom.midi.read import read_midi, text_of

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
    ],
)
def test_a_file_that_cannot_be_read_as_it_is_is_refused(data: bytes) -> None:
    with pytest.raises(BandroomError) as exc:
        read_midi(data)
    assert exc.value.code == "BAD_MIDI" and exc.value.hint


def test_bandroom_files_read_back_whole() -> None:
    """Every message of every track becomes one event: nothing in a file Bandroom wrote is dropped."""
    for name in sorted(path.name for path in GOLDEN.glob("*.mid")):
        data = (GOLDEN / name).read_bytes()
        midi = read_midi(data)
        assert len(midi.events) == sum(len(track) for track in mido.MidiFile(file=io.BytesIO(data)).tracks), name
        assert midi.format == 1 and midi.ticks_per_beat == 480 and midi.events[-1].kind == "end_of_track"
