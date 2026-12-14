from __future__ import annotations


import pytest

from bandroom.core import views
from bandroom.core.events import EventStore
from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes
from bandroom.midi.read import read_midi

from .conftest import nothing_held
from .conftest import build_song
from .midi_view import named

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
    piano = views.timeline(store.state, nothing_held(store.state["revision"]))["tracks"][0]
    # Section A plays at bar 1 and again at bar 4 (tick 5760); the note without a lyric is left out.
    assert piano["lyrics"] == [[0, 480, "春"], [480, 480, "の "], [960, 960, "歌\n"], [5760, 480, "春"], [6240, 480, "の "], [6720, 960, "歌\n"]]
    assert len(piano["notes"]) == 8


def test_lyrics_do_not_change_the_notes(store: EventStore) -> None:
    write_sung(store)
    with_lyrics = views.timeline(store.state, nothing_held(store.state["revision"]))["tracks"][0]["notes"]
    plain = [{k: v for k, v in note.items() if k != "lyric"} for note in SUNG]
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": plain}]})
    assert views.timeline(store.state, nothing_held(store.state["revision"]))["tracks"][0]["notes"] == with_lyrics


def test_export_writes_lyric_events_on_the_notes(store: EventStore) -> None:
    write_sung(store)
    sung = [(t, m.text) for t, m in named(read_midi(export_bytes(store.state).data), "Piano") if m.type == "lyrics"]
    # A line end is a carriage return in MIDI lyric events.
    assert sung == [(0, "春"), (480, "の "), (960, "歌\r"), (5760, "春"), (6240, "の "), (6720, "歌\r")]


def test_the_studio_shows_lyrics_in_the_order_the_file_sings_them(store: EventStore) -> None:
    build_song(store)
    # two syllables start together and last as long; their pitch order is the opposite of their text order, so an
    # order of the studio's own (by text) would show them the other way round
    notes = [{"position": "1:1:0", "pitch": "E4", "duration": "4n", "lyric": "a"}, {"position": "1:1:0", "pitch": "C4", "duration": "4n", "lyric": "b"},
             {"position": "1:2:0", "pitch": "D4", "duration": "4n", "lyric": "c"}]
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": notes}]})
    shown = [text for _, _, text in views.timeline(store.state, nothing_held(store.state["revision"]))["tracks"][0]["lyrics"]]
    sung = [m.text for _, m in named(read_midi(export_bytes(store.state).data), "Piano") if m.type == "lyrics"]
    assert shown == sung == ["b", "a", "c"] * 2


def test_a_lyric_of_any_length_is_kept_and_written_whole(store: EventStore) -> None:
    build_song(store)
    line = "a whole line sung on one note, as some MIDI files carry it, " * 4 + "\n"  # lyrics have no length limit
    note = {"position": "1:1:0", "pitch": "C4", "duration": "4n", "lyric": line}
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [note]}]})
    sung = [m.text for _, m in named(read_midi(export_bytes(store.state).data), "Piano") if m.type == "lyrics"]
    assert sung == [line[:-1] + "\r"] * 2  # section A plays twice


def test_a_blank_or_empty_lyric_is_kept_as_a_lyric_event_can_carry_it(store: EventStore) -> None:
    build_song(store)
    notes = [{"position": "1:1:0", "pitch": "C4", "duration": "4n", "lyric": " "}, {"position": "1:2:0", "pitch": "D4", "duration": "4n", "lyric": ""}]
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": notes}]})
    sung = [(t, m.text) for t, m in named(read_midi(export_bytes(store.state).data), "Piano") if m.type == "lyrics"]
    assert sung == [(0, " "), (480, ""), (5760, " "), (6240, "")]


def test_a_lyric_that_is_not_text_is_rejected(store: EventStore) -> None:
    build_song(store)
    note = {"position": "1:1:0", "pitch": "C4", "duration": "4n", "lyric": 7}
    with pytest.raises(BandroomError) as err:
        store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [note]}]})
    assert err.value.code == "COMPILE_ERROR" and err.value.where.endswith(".lyric")
