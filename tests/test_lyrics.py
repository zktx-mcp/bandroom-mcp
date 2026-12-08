from __future__ import annotations

import io

import mido
import pytest

from bandroom.core import views
from bandroom.core.events import EventStore
from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes
from tests.conftest import build_song

SUNG = [
    {"position": "1:1:0", "pitch": "C4", "duration": "4n", "lyric": "春"},
    {"position": "1:2:0", "pitch": "D4", "duration": "4n", "lyric": "の "},
    {"position": "1:3:0", "pitch": "E4", "duration": "2n", "lyric": "歌\n"},
    {"position": "2:1:0", "pitch": "C4", "duration": "1n"},
]


def write_sung(store: EventStore) -> None:
    build_song(store)
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": SUNG}]})


def test_lyrics_follow_their_notes_in_every_repeat(store: EventStore) -> None:
    write_sung(store)
    piano = views.timeline(store.state)["tracks"][0]
    # Section A plays at bar 1 and again at bar 4 (tick 5760); the note without a lyric is left out.
    assert piano["lyrics"] == [[0, 480, "春"], [480, 480, "の "], [960, 960, "歌\n"], [5760, 480, "春"], [6240, 480, "の "], [6720, 960, "歌\n"]]
    assert len(piano["notes"]) == 8


def test_lyrics_do_not_change_the_notes(store: EventStore) -> None:
    write_sung(store)
    with_lyrics = views.timeline(store.state)["tracks"][0]["notes"]
    plain = [{k: v for k, v in note.items() if k != "lyric"} for note in SUNG]
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": plain}]})
    assert views.timeline(store.state)["tracks"][0]["notes"] == with_lyrics


def test_export_writes_lyric_events_on_the_notes(store: EventStore) -> None:
    write_sung(store)
    midi = mido.MidiFile(file=io.BytesIO(export_bytes(store.state).data), charset="utf-8")
    piano = next(t for t in midi.tracks if t.name == "Piano")
    tick, sung = 0, []
    for message in piano:
        tick += message.time
        if message.type == "lyrics":
            sung.append((tick, message.text))
    # A line end is a carriage return in MIDI lyric events.
    assert sung == [(0, "春"), (480, "の "), (960, "歌\r"), (5760, "春"), (6240, "の "), (6720, "歌\r")]


@pytest.mark.parametrize("bad", ["", "   ", 7, "x" * 33])
def test_bad_lyric_is_rejected(store: EventStore, bad: object) -> None:
    build_song(store)
    note = {"position": "1:1:0", "pitch": "C4", "duration": "4n", "lyric": bad}
    with pytest.raises(BandroomError) as err:
        store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [note]}]})
    assert err.value.code == "COMPILE_ERROR" and err.value.where.endswith(".lyric")
