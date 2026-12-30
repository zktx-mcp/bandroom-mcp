from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from bandroom.core import views
from bandroom.core.events import EventStore
from bandroom.core.lyrics import fitted
from bandroom.core.phrases import WHOLE, line_content, phrases
from bandroom.core.state import VOCAL_SETTINGS
from bandroom.core.tracks import create_track
from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes, sending
from bandroom.export.tempo import time_map
from bandroom.mcp_tools import guide
from bandroom.midi.read import read_midi

from .conftest import OTHER, PRESETS, Session, build_song, error, fresh_log, multibyte, nothing_held, payload, record, tool, use_soundfonts
from .midi_view import named

SUNG = [
    {"position": "1:1:0", "pitch": "C4", "duration": "4n", "lyric": "春"},
    {"position": "1:2:0", "pitch": "D4", "duration": "4n", "lyric": "の "},
    {"position": "1:3:0", "pitch": "E4", "duration": "2n", "lyric": "歌\n"},
    {"position": "2:1:0", "pitch": "C4", "duration": "1n"},
]


def in_both(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same notes in A (bars 1-2) and in A2 (bars 4-5)."""
    return [{"section": section, "kind": "notes", "notes": notes} for section in ("A", "A2")]


def write_sung(store: EventStore) -> None:
    build_song(store)
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": in_both(SUNG)})


def test_lyrics_follow_their_notes_in_every_section(store: EventStore) -> None:
    write_sung(store)
    piano = views.timeline(store.state, nothing_held(store.state["revision"]))["tracks"][0]
    # Section A plays at bar 1 and A2 at bar 4 (tick 5760); the note without a lyric is left out.
    assert piano["note_lyrics"] == [[0, 480, "春"], [480, 480, "の "], [960, 960, "歌\n"], [5760, 480, "春"], [6240, 480, "の "], [6720, 960, "歌\n"]]
    assert len(piano["notes"]) == 8


def test_lyrics_do_not_change_the_notes(store: EventStore) -> None:
    write_sung(store)
    with_lyrics = views.timeline(store.state, nothing_held(store.state["revision"]))["tracks"][0]["notes"]
    plain = [{k: v for k, v in note.items() if k != "lyric"} for note in SUNG]
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": in_both(plain)})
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
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": in_both(notes)})
    shown = [text for _, _, text in views.timeline(store.state, nothing_held(store.state["revision"]))["tracks"][0]["note_lyrics"]]
    sung = [m.text for _, m in named(read_midi(export_bytes(store.state).data), "Piano") if m.type == "lyrics"]
    assert shown == sung == ["b", "a", "c"] * 2


def test_a_lyric_of_any_length_is_kept_and_written_whole(store: EventStore) -> None:
    build_song(store)
    line = "a whole line sung on one note, as some MIDI files carry it, " * 4 + "\n"  # lyrics have no length limit
    note = {"position": "1:1:0", "pitch": "C4", "duration": "4n", "lyric": line}
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": in_both([note])})
    sung = [m.text for _, m in named(read_midi(export_bytes(store.state).data), "Piano") if m.type == "lyrics"]
    assert sung == [line[:-1] + "\r"] * 2


def test_a_blank_or_empty_lyric_is_kept_as_a_lyric_event_can_carry_it(store: EventStore) -> None:
    build_song(store)
    notes = [{"position": "1:1:0", "pitch": "C4", "duration": "4n", "lyric": " "}, {"position": "1:2:0", "pitch": "D4", "duration": "4n", "lyric": ""}]
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": in_both(notes)})
    sung = [(t, m.text) for t, m in named(read_midi(export_bytes(store.state).data), "Piano") if m.type == "lyrics"]
    assert sung == [(0, " "), (480, ""), (5760, " "), (6240, "")]


def test_a_lyric_that_is_not_text_is_rejected(store: EventStore) -> None:
    build_song(store)
    note = {"position": "1:1:0", "pitch": "C4", "duration": "4n", "lyric": 7}
    with pytest.raises(BandroomError) as err:
        store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [note]}]})
    assert err.value.code == "COMPILE_ERROR" and err.value.where.endswith(".lyric")


# --- lyrics: a vocal track's words kept apart from the notes, fitted to an instrument track's melody ------------------

# A melody in A (bars 1-2) and the same one in A2 (bars 4-5): notes 1-5 in the first, 6-10 in the second.
MELODY = [{"position": f"1:{beat}:0", "pitch": pitch, "duration": "4n"} for beat, pitch in zip(range(1, 5), ["C4", "D4", "E4", "F4"])] + [
    {"position": "2:1:0", "pitch": "G4", "duration": "2n"}
]
SECOND_TIME = 5760  # where A2 starts
SUNG_BY = (*VOCAL_SETTINGS, "mix")  # what a vocal track is sung with, apart from its words


def with_melody(store: EventStore, notes: list[dict[str, Any]] = MELODY, *, track: str = "Vocal") -> None:
    if not store.state["tracks"]:
        build_song(store)
    create_track(store, "ai.main", track, "Choir Aahs")
    store.append("ai.main", "clips_written", {"track": track, "clips": in_both(notes)})


def vocal(store: EventStore, name: str, author: str = "ai.main", **settings: Any) -> None:
    """The vocal track ``name``: made when the song has none, with what sings it (``settings``) as given."""
    track = store.state["tracks"].get(name)
    if track is None:
        store.append(author, "track_created", {"track": name, "kind": "vocal", **settings})
    elif any(track.get(key) != value for key, value in settings.items()):
        store.append(author, "track_updated", {"track": name, **settings})


def fit_of(pieces: list[tuple[str, list[int]]]) -> tuple[str, list[list[Any]]]:
    """The text and the syllables of a fit, from its pieces of the text and their notes."""
    text, syllables = "", []
    for piece, notes in pieces:
        text += piece
        syllables.append([len(text), notes])
    return text, syllables


def write(store: EventStore, name: str, pieces: list[tuple[str, list[int]]] | None = None, *, text: str | None = None, track: str = "Vocal",
          author: str = "ai.main", **more: Any):
    """Write a vocal track's words as the AI does: the vocal track made first (with what sings it), the melody read,
    then the fit on it."""
    vocal(store, name, author, **{key: more.pop(key) for key in SUNG_BY if key in more})
    p: dict[str, Any] = {"track": name, **more}
    if pieces is not None:
        text, syllables = fit_of(pieces)
        p["fit"] = {"track": track, "melody": views.melody_view(store.state, track)["melody"], "syllables": syllables}
    p["text"] = text
    return store.append(author, "lyrics_written", p)


def row(state: dict[str, Any], track: str) -> dict[str, Any]:
    return next(t for t in views.timeline(state, nothing_held(state["revision"]))["tracks"] if t["track"] == track)


def sent_lyrics(state: dict[str, Any], track: str) -> list[tuple[int, str]]:
    return [(t, m.text) for t, m in named(read_midi(export_bytes(state).data), track) if m.type == "lyrics"]


def state_of(state: dict[str, Any], name: str) -> str:
    return views.lyrics_view(state, name)["state"]


VERSE_1 = [("one ", [1]), ("two ", [2]), ("three ", [3]), ("four ", [4]), ("five\n", [5])]


def test_two_verses_on_a_melody_written_twice_are_sung_and_shown_alike(store: EventStore) -> None:
    with_melody(store)
    first, second = multibyte("*"), multibyte("* ")
    write(store, "verse1", VERSE_1)
    write(store, "verse2", [(first, [6]), (second, [7]), ("sing ", [8]), ("a ", [9]), ("song\n", [10])])
    shown = row(store.state, "Vocal")["lyrics"]
    ids = {name: store.state["tracks"][name]["id"] for name in ("verse1", "verse2")}
    assert shown == [
        {"track": "verse1", "id": ids["verse1"], "syllables": [[0, 480, "one "], [480, 480, "two "], [960, 480, "three "], [1440, 480, "four "], [1920, 960, "five\n"]]},
        {"track": "verse2", "id": ids["verse2"], "syllables": [[s + SECOND_TIME, d, text] for (s, d, _), text in zip(shown[0]["syllables"], [first, second, "sing ", "a ", "song\n"])]},
    ]
    # the file sings what the studio shows, in time order, a line end as a carriage return
    syllables = sorted((s, text.replace("\n", "\r")) for lyrics in shown for s, _, text in lyrics["syllables"])
    assert sent_lyrics(store.state, "Vocal") == syllables
    schedule = [m.source for m in export_bytes(store.state).schedule if m.data[:2] == b"\xff\x05"]
    assert schedule == [("lyrics", "verse1", n) for n in range(1, 6)] + [("lyrics", "verse2", n) for n in range(1, 6)]


def test_a_recorded_log_sings_two_verses_with_a_held_syllable_and_a_note_not_sung(tmp_path: Path) -> None:
    store = fresh_log(tmp_path / "lyrics.bandroom")  # a new work, its song recorded by the log itself
    record(store, "lyrics")
    # notes at 0, 480, 960 (an eighth), 1200 (an eighth) and 1440 in each of the two bars: verse1 holds its last
    # syllable over the last two notes, verse2 sings the first, second and fourth notes of its bar (6, 7 and 9), leaving the third and fifth out
    once = [(0, "Sun "), (480, "is "), (960, "ri"), (1200, "sing\r"), (1920, "Moon "), (2400, "is "), (3120, "high\r")]
    assert sent_lyrics(store.state, "Vocal") == [*once, *((tick + 3840, text) for tick, text in once)]  # the two bars, then their copies
    syllables = row(store.state, "Vocal")["lyrics"][0]["syllables"]
    assert (syllables[3], syllables[-1]) == ([1200, 720, "sing\n"], [3840 + 1200, 720, "sing\n"])
    assert [lyrics["track"] for lyrics in views.song_view(store.state)["lyrics"]] == ["draft", "verse1", "verse2"]
    assert "text" not in store.state["tracks"]["draft"]  # draft's words were cleared: the vocal track stays
    assert store.state["tracks"]["verse1"]["lexicons"] == {"en": "lexicons/en.dict"}  # the lexicon a vocal track names
    # what sings verse2, changed after its words were fitted: its voice, a vocoder and a lexicon now
    assert {key: store.state["tracks"]["verse2"].get(key) for key in ("voice", "vocoder", "lexicons")} == {
        "voice": "choir/soprano", "vocoder": "choir/soprano/dsvocoder", "lexicons": {"en": "lexicons/en.dict"}}
    # the levels each vocal track sets: a send set to 0 is held, one taken back to the default is not
    assert {name: store.state["tracks"][name].get("mix") for name in ("draft", "verse1", "verse2")} == {
        "draft": None, "verse1": {"volume": 70, "reverb": 0}, "verse2": {"volume": 90, "pan": 40, "reverb": 70, "delay": 35}}
    # how each verse's own notes are sung: some of verse1's taken away again (note 3's whole), verse2's started over
    read = {name: {number: one for number, _, one in views.lyrics_view(store.state, name)["expression"]["notes"]} for name in ("verse1", "verse2")}
    written = {name: {number: one for number, one in notes.items() if number <= 10} for name, notes in read.items()}
    assert {name: {number: set(one) for number, one in notes.items()} for name, notes in written.items()} == {
        "verse1": {1: {"dyn", "bend", "colors"}, 2: {"dyn", "vibrato"}, 4: {"dyn", "clr", "vel", "sounds"}, 5: {"glide", "fixed_pitch"}}, "verse2": {9: {"tenc"}}}
    # the copies of the two bars (notes 11 to 20) are sung with all of it, value for value, and with nothing else
    assert read == {name: {**notes, **{number + 10: one for number, one in notes.items()}} for name, notes in written.items()}


def test_a_fit_holds_only_on_the_melody_it_was_made_on(song: Session) -> None:
    store = song["store"]
    with_melody(store)
    read = views.melody_view(store.state, "Vocal")["melody"]
    payload(tool(song, "create_track", {"track": "verse1", "kind": "vocal"}))
    payload(tool(song, "write_lyrics", {"track": "verse1", "text": fit_of(VERSE_1)[0], "fit": {"track": "Vocal", "melody": read, "syllables": fit_of(VERSE_1)[1]}}))
    # the same number of notes, one pitch changed: the melody read is not the track's any more
    changed = [dict(MELODY[0]), {**MELODY[1], "pitch": "E4"}, *MELODY[2:]]
    answer = payload(tool(song, "write_clips", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": changed}]}))
    assert answer["lyrics_stale"] == ["verse1"]
    stale = views.lyrics_view(store.state, "verse1")
    assert stale["state"] == "stale" and stale["guide"] == "Vocal" and stale["pieces"] == [piece for piece, _ in VERSE_1]
    assert "syllables" not in stale and "input" not in stale and "phrases" not in stale
    assert row(store.state, "Vocal")["lyrics"] == [] and sent_lyrics(store.state, "Vocal") == []
    refused = error(tool(song, "write_lyrics", {"track": "verse1", "text": fit_of(VERSE_1)[0], "fit": {"track": "Vocal", "melody": read, "syllables": fit_of(VERSE_1)[1]}}))
    assert refused["code"] == "BAD_LYRICS" and refused["where"] == "fit.melody"
    write(store, "verse1", VERSE_1)  # fitted again, to the melody as it is
    assert state_of(store.state, "verse1") == "current"
    # a rename keeps the melody; a transposed section changes it
    assert "lyrics_stale" not in payload(tool(song, "set_track", {"track": "Vocal", "new_name": "Lead"}))
    assert state_of(store.state, "verse1") == "current" and views.lyrics_view(store.state, "verse1")["guide"] == "Lead"
    answer = payload(tool(song, "set_structure", {"sections": [{"name": "A2", "transpose": 2}]}))
    assert answer["lyrics_stale"] == ["verse1"]


def test_a_track_made_again_under_the_same_name_is_another_melody(song: Session) -> None:
    store = song["store"]
    with_melody(store)
    write(store, "verse1", VERSE_1)
    answer = payload(tool(song, "delete_track", {"track": "Vocal"}))
    assert answer["lyrics_stale"] == ["verse1"]
    assert views.lyrics_view(store.state, "verse1")["guide"] is None  # gone, unlike any track's name
    with_melody(store)  # the same notes on a new track called Vocal
    assert state_of(store.state, "verse1") == "stale"


def test_a_track_whose_name_could_be_read_as_gone_is_still_there(store: EventStore) -> None:
    with_melody(store, track="missing")
    write(store, "verse1", VERSE_1, track="missing")
    store.append("ai.main", "clips_written", {"track": "missing", "clips": [{"section": "A", "kind": "notes", "notes": MELODY[:4]}]})
    studio = next(v for v in views.timeline(store.state, nothing_held(store.state["revision"]))["vocals"] if v["track"] == "verse1")
    assert (studio["fit"], studio["guide"], studio["guide_id"]) == ("stale", "missing", store.state["tracks"]["missing"]["id"])
    store.append("ai.main", "track_deleted", {"track": "missing"})
    assert views.lyrics_view(store.state, "verse1")["guide"] is None


def test_a_syllable_holds_over_the_notes_it_lists_and_notes_not_listed_are_not_sung(store: EventStore) -> None:
    with_melody(store)
    write(store, "hum", [("Ah ", [1, 2]), ("(breath) ", []), ("oh\n", [4])])
    assert row(store.state, "Vocal")["lyrics"][0]["syllables"] == [[0, 960, "Ah "], [1440, 480, "oh\n"]]
    assert sent_lyrics(store.state, "Vocal") == [(0, "Ah "), (1440, "oh\r")]
    read = views.lyrics_view(store.state, "hum")
    assert read["syllables"] == [["Ah ", [1, 2], "1:1:0", "1:3:0"], ["(breath) ", []], ["oh\n", [4], "1:4:0", "2:1:0"]]
    assert views.melody_view(store.state, "Vocal")["sung"] == {"hum": [["Ah ", [1, 2]], ["(breath) ", []], ["oh\n", [4]]]}


def test_a_line_ending_as_pasted_is_one_line_ending_in_the_file_and_the_studio(store: EventStore) -> None:
    with_melody(store, [*MELODY[:2], {**MELODY[2], "lyric": "x\r\n"}, *MELODY[3:]])
    write(store, "verse1", [("la\r\n", [1]), ("na\r", [2])])
    assert views.lyrics_view(store.state, "verse1")["text"] == "la\r\nna\r"  # the words as written
    assert sent_lyrics(store.state, "Vocal") == [(0, "la\r"), (480, "na\r"), (960, "x\r"), (SECOND_TIME + 960, "x\r")]
    studio = row(store.state, "Vocal")
    assert studio["lyrics"][0]["syllables"] == [[0, 480, "la\n"], [480, 480, "na\n"]] and studio["note_lyrics"][0] == [960, 480, "x\n"]


@pytest.mark.parametrize(
    ("given", "where"),
    [
        ({"pieces": [("a", [1]), ("b", [2])], "notes": [*MELODY, {"position": "1:1:0", "pitch": "E4", "duration": "4n"}]}, "fit.syllables[1][1][0]"),  # start together
        ({"pieces": [("a", [3]), ("b", [2])]}, "fit.syllables[1][1][0]"),  # out of order
        ({"pieces": [("a", [1]), ("b", [11])]}, "fit.syllables[1][1][0]"),  # no such note
        ({"pieces": [("e", [1]), ("́ la", [2])]}, "fit.syllables[0][0]"),  # between a letter and its combining mark
        ({"pieces": [(chr(0x1100), [1]), (chr(0x1161), [2])]}, "fit.syllables[0][0]"),  # between conjoining letters that join
        ({"pieces": [("la\r", [1]), ("\nna", [2])], "says": ("carriage return and newline",)}, "fit.syllables[0][0]"),  # inside one line ending
        ({"syllables": [[2, [1]]], "text": "abc"}, "fit.syllables"),  # short of the end of the text
        ({"pieces": [("a", [1])], "language": "e n"}, "language"),
        ({"pieces": [("a", [1])], "language": "en-x"}, "language"),  # a singleton with nothing after it
        ({"pieces": [("a", [1])], "language": "ko-1"}, "language"),  # neither a region nor a variant
        ({"pieces": [("a", [1])], "language": "ko\n"}, "language"),
        ({"pieces": [("abc", [1])], "marks": [{"from": 0, "to": 2, "language": "en-x"}]}, "marks[0].language"),
        ({"pieces": [("abc", [1])], "marks": [{"from": 0, "to": 2, "hint": "x"}, {"from": 1, "to": 3, "language": "en"}]}, "marks[1].from"),  # overlap
        ({"pieces": [("abc", [1])], "marks": [{"from": 0, "to": 2}]}, "marks[0]"),  # neither language nor hint
        # what sings a vocal track is its own setting, written apart from its words
        ({"pieces": [("a", [1])], "voice": "../banks", "code": "BAD_VOCAL_SETTING"}, "voice"),
        ({"pieces": [("a", [1])], "vocoder": "shared//hifigan", "code": "BAD_VOCAL_SETTING"}, "vocoder"),
        ({"pieces": [("a", [1])], "pronunciation": {"en": {}}, "code": "BAD_VOCAL_SETTING"}, "pronunciation.en"),  # neither a method nor data
        ({"pieces": [("a", [1])], "pronunciation": {"en": {"data": "../g2p.zip"}}, "code": "BAD_VOCAL_SETTING"}, "pronunciation.en.data"),
        ({"pieces": [("a", [1])], "pronunciation": {"en-x": {"method": "m"}}, "code": "BAD_VOCAL_SETTING"}, "pronunciation.en-x"),
    ],
)
def test_a_fit_or_record_that_cannot_be_sung_as_written_is_refused(store: EventStore, given: dict[str, Any], where: str) -> None:
    with_melody(store, given.pop("notes", MELODY))
    says = given.pop("says", ())  # what the refusal tells, where a case checks it
    code = given.pop("code", "BAD_LYRICS")
    vocal(store, "x")
    before = store.state["revision"]
    with pytest.raises(BandroomError) as err:
        if "syllables" in given:
            store.append("ai.main", "lyrics_written", {"track": "x", "text": given["text"],
                                                       "fit": {"track": "Vocal", "melody": views.melody_view(store.state, "Vocal")["melody"], "syllables": given["syllables"]}})
        else:
            write(store, "x", given.pop("pieces"), **given)
    assert (err.value.code, err.value.where) == (code, where)
    assert all(part in f"{err.value.message} {err.value.hint}" for part in says)
    assert store.state["revision"] == before  # nothing was recorded


def test_words_and_a_voice_are_a_vocal_tracks_and_a_melody_an_instrument_tracks(store: EventStore) -> None:
    """Each kind of track does only its own: words, a voice and a melody to fit to are refused on the other kind, made
    or changed, each where it is given, and a name is taken across both kinds."""
    with_melody(store)
    vocal(store, "verse1")
    before = store.state["revision"]
    text, syllables = fit_of(VERSE_1)
    melody = views.melody_view(store.state, "Vocal")["melody"]  # a melody as read: only the track the fit names is another kind
    for append, code, where in (
        (lambda: store.append("ai.main", "lyrics_written", {"track": "Vocal", "text": "la"}), "NOT_VOCAL", "track"),
        (lambda: store.append("ai.main", "track_updated", {"track": "Vocal", "voice": "tenor"}), "NOT_VOCAL", "voice"),
        (lambda: store.append("ai.main", "track_updated", {"track": "verse1", "instrument": "Cello"}), "NOT_INSTRUMENT", "instrument"),
        # refused on a track's creation as on its change, not left out
        (lambda: store.append("ai.main", "track_created", {"track": "verse2", "kind": "vocal", "bend_range": 2}), "NOT_INSTRUMENT", "bend_range"),
        (lambda: store.append("ai.main", "track_created", {"track": "Cello", "instrument": store.state["tracks"]["Vocal"]["instrument"], "voice": "tenor"}),
         "NOT_VOCAL", "voice"),
        (lambda: store.append("ai.main", "clips_written", {"track": "verse1", "clips": [{"section": "A", "kind": "notes", "notes": MELODY}]}), "NOT_INSTRUMENT", "track"),
        (lambda: views.melody_view(store.state, "verse1"), "NOT_INSTRUMENT", "track"),
        (lambda: store.append("ai.main", "lyrics_written", {"track": "verse1", "text": text,  # a fit follows an instrument track only
                                                            "fit": {"track": "verse1", "melody": melody, "syllables": syllables}}), "NOT_INSTRUMENT", "fit.track"),
        (lambda: store.append("ai.main", "track_created", {"track": "verse1", "instrument": store.state["tracks"]["Vocal"]["instrument"]}), "TRACK_EXISTS", "track"),
        (lambda: store.append("ai.main", "track_created", {"track": "Vocal", "kind": "vocal"}), "TRACK_EXISTS", "track"),
    ):
        with pytest.raises(BandroomError) as err:
            append()
        assert (err.value.code, err.value.where) == (code, where)
    assert store.state["revision"] == before


def test_note_lyrics_and_lyrics_stay_apart_in_the_file_the_studio_and_what_is_sung(store: EventStore) -> None:
    with_melody(store, [{**MELODY[0], "lyric": "la"}, *MELODY[1:]])
    with_melody(store, track="Choir")  # a choir sings on a guide of its own
    write(store, "lead", [("Hey ", [1]), ("you\n", [2, 3])], voice="lead")
    write(store, "harmony", [("ooh\n", [1, 2, 3, 4, 5])], voice="alto")
    write(store, "choir", [("ah\n", [6])], track="Choir")
    guide = row(store.state, "Vocal")
    assert guide["note_lyrics"] == [[0, 480, "la"], [SECOND_TIME, 480, "la"]]
    assert [(lyrics["track"], lyrics["voice"]) for lyrics in guide["lyrics"]] == [("lead", "lead"), ("harmony", "alto")]  # in track order
    assert [lyrics["track"] for lyrics in row(store.state, "Choir")["lyrics"]] == ["choir"]
    built = export_bytes(store.state)
    vocal_id = store.state["tracks"]["Vocal"]["id"]
    sources = {m.source[:2] if m.source[0] == "lyrics" else m.source[0] for m in built.schedule if m.data[:2] == b"\xff\x05" and m.origin == vocal_id}
    assert sources == {("lyrics", "harmony"), ("lyrics", "lead"), "note lyric"}
    assert sorted(sent_lyrics(store.state, "Vocal")) == sorted([(0, "la"), (0, "Hey "), (0, "ooh\r"), (480, "you\r"), (SECOND_TIME, "la")])
    # what a singing synthesizer is given for a vocal track is its own alone: no note lyric, no other vocal track's words
    decided = sending(store.state)
    lead = next(lyrics for lyrics in fitted(store.state, decided) if lyrics.name == "lead")
    times = time_map(store.state, decided.layout)
    [given] = phrases(lead, times)  # notes that follow one another: one phrase
    assert [(s.syllable, s.role, [said.word.text for said in s.said]) for s in given.segments] == [(1, WHOLE, ["Hey"]), (2, WHOLE, ["you"])]
    assert line_content(lead.record, [given], times)["voice"] == "lead"
    assert [list(n) for n in given.segments[1].notes] == [[480, 960, 62, 0.625, 1.25], [960, 1440, 64, 1.25, 1.875]]  # 96 bpm: 0.625 seconds a beat


def test_two_voices_take_turns_then_sing_together_on_instruments_from_two_soundfonts(song: Session) -> None:
    """A duet: the soprano sings A alone, the alto answers in B, and both sing A2 together, each
    vocal track on a guide of its own with its own voice, one guide's instrument from the default soundfont and the
    other's from a second one. Each vocal track sings only the notes its fit lists, and the vocal tracks change nothing
    the song sends besides its lyric events: the instruments still come from their soundfonts."""
    store = song["store"]
    use_soundfonts(song["ws"], {"Test.sf2": PRESETS, "choir/Other.sf2": OTHER})
    payload(tool(song, "create_track", {"track": "Soprano", "instrument": "Choir Aahs"}))
    payload(tool(song, "create_track", {"track": "Alto", "instrument": "Bright Grand", "soundfont": "choir/Other.sf2"}))
    payload(tool(song, "write_clips", {"track": "Soprano", "clips": in_both(MELODY)}))
    low = [{"position": "1:1:0", "pitch": "A3", "duration": "2n"}, {"position": "1:3:0", "pitch": "G3", "duration": "2n"}]
    alto = {"A": low, "B": [{"position": "1:1:0", "pitch": "E4", "duration": "4n"}, {"position": "1:2:0", "pitch": "D4", "duration": "2n."}], "A2": low}
    payload(tool(song, "write_clips", {"track": "Alto", "clips": [{"section": section, "kind": "notes", "notes": notes} for section, notes in alto.items()]}))
    before = [m for m in export_bytes(store.state).schedule]
    # the soprano: notes 1-5 (A) alone, 6-10 (A2) with the alto; the alto plays its A notes 1-2 unsung, answers
    # on 3-4 (B), and sings 5-6 (A2)
    write(store, "call", [("Where ", [1]), ("do ", [2]), ("you ", [3]), ("go ", [4]), ("now\n", [5]),
                          ("Home ", [6]), ("we ", [7]), ("go ", [8]), ("to", [9]), ("gether\n", [10])], track="Soprano", voice="soprano")
    write(store, "answer", [("Far ", [3]), ("away\n", [4]), ("Home ", [5]), ("we go\n", [6])], track="Alto", voice="choir/alto")
    bar = 4 * 480
    onsets = {track: [s for lyrics in row(store.state, track)["lyrics"] for s, _, _ in lyrics["syllables"]] for track in ("Soprano", "Alto")}
    assert onsets["Soprano"] == [0, 480, 960, 1440, 1920, *(SECOND_TIME + s for s in (0, 480, 960, 1440, 1920))]
    assert onsets["Alto"] == [2 * bar, 2 * bar + 480, SECOND_TIME, SECOND_TIME + 960]
    assert not [s for s in onsets["Soprano"] if 2 * bar <= s < SECOND_TIME] and not [s for s in onsets["Alto"] if s < 2 * bar]  # turns
    assert sent_lyrics(store.state, "Alto") == [(2 * bar, "Far "), (2 * bar + 480, "away\r"), (SECOND_TIME, "Home "), (SECOND_TIME + 960, "we go\r")]
    # together: each voice is given its own words on its own notes at the same time
    decided = sending(store.state)
    parts = {lyrics.name: lyrics for lyrics in fitted(store.state, decided)}
    times = time_map(store.state, decided.layout)
    given = {name: phrases(lyrics, times) for name, lyrics in parts.items()}
    assert tuple(line_content(parts[name].record, given[name], times)["voice"] for name in ("call", "answer")) == ("soprano", "choir/alto")
    together = {name: [(said.word.text, s.notes[0][2]) for phrase in found for s in phrase.segments if s.notes[0][0] == SECOND_TIME for said in s.said]
                for name, found in given.items()}
    assert together == {"call": [("Home", 60)], "answer": [("Home", 57)]}
    # the instruments, and everything else the song sends, as before the vocal tracks
    built = export_bytes(store.state)
    assert [m for m in built.schedule if m.data[:2] != b"\xff\x05"] == [m for m in before if m.data[:2] != b"\xff\x05"]
    uses = {m.origin: m.use.soundfont for m in built.schedule if m.use is not None}
    assert (uses[store.state["tracks"]["Soprano"]["id"]], uses[store.state["tracks"]["Alto"]["id"]]) == ("", "choir/Other.sf2")
    # each track names the soundfont its sound was chosen from: the project's default one (Test.sf2) and the second
    assert (row(store.state, "Soprano")["soundfonts"], row(store.state, "Alto")["soundfonts"]) == (["Test.sf2"], ["choir/Other.sf2"])


def test_language_marks_and_voice_stay_with_the_track_and_what_is_sung_follows_them(song: Session) -> None:
    store = song["store"]
    with_melody(store)
    marks = [{"from": 4, "to": 7, "hint": "too"}]
    write(store, "verse1", VERSE_1, language="en", marks=marks, voice="banks/tenor")
    first = views.lyrics_view(store.state, "verse1")["input"]
    payload(tool(song, "set_song_info", {"bpm": 140}))  # the same ticks, other seconds
    tempo = views.lyrics_view(store.state, "verse1")
    assert tempo["state"] == "current" and tempo["input"] != first
    payload(tool(song, "set_track", {"track": "verse1", "voice": "banks/alto"}))  # the voice alone: the words stay
    voice = views.lyrics_view(store.state, "verse1")["input"]
    write(store, "verse1", [("One ", [1]), *VERSE_1[1:]], language="en", marks=marks)
    words = views.lyrics_view(store.state, "verse1")["input"]
    assert len({first, tempo["input"], voice, words}) == 4
    payload(tool(song, "write_clips", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": MELODY[:4]}]}))
    stale = views.lyrics_view(store.state, "verse1")
    assert stale["state"] == "stale" and (stale["language"], stale["marks"], stale["voice"]) == ("en", marks, "banks/alto")
    # a language tag by its syntax (RFC 5646 §2.1): script, region, variant, extension, private use, grandfathered
    for tag in ("zh-Hant-TW", "de-CH-1996", "en-a-bbb-x-a", "x-vocal", "i-default", "en-GB-oed"):
        write(store, "verse1", text="la\n", language=tag)
        assert views.lyrics_view(store.state, "verse1")["language"] == tag


def test_a_vocoder_is_chosen_with_the_track_and_kept_through_a_refit(song: Session) -> None:
    """Vocal tracks name their vocoders, a shared one and then one of their own. A change of vocoder alone changes
    what is sung, and the choice stays with the track through a stale fit and a refit."""
    store = song["store"]
    with_melody(store)
    write(store, "lead", VERSE_1, voice="choir/soprano")
    write(store, "harmony", [("ooh\n", [1, 2, 3, 4, 5])], voice="choir/alto", vocoder="shared/hifigan")
    assert "vocoder" not in store.state["tracks"]["lead"]  # none chosen: none kept, none taken for one
    before = views.lyrics_view(store.state, "lead")["input"]
    chosen = {"track": "lead", "vocoder": "shared/hifigan"}
    answer = payload(tool(song, "set_track", chosen))
    assert (answer["voice"], answer["vocoder"]) == ("choir/soprano", "shared/hifigan")
    assert views.lyrics_view(store.state, "lead")["input"] != before
    assert error(tool(song, "set_track", chosen))["code"] == "NO_CHANGE"
    payload(tool(song, "set_track", {**chosen, "vocoder": "choir/soprano/dsvocoder"}))
    assert [(lyrics["track"], lyrics["vocoder"]) for lyrics in row(store.state, "Vocal")["lyrics"]] == [("lead", "choir/soprano/dsvocoder"), ("harmony", "shared/hifigan")]
    assert [lyrics["vocoder"] for lyrics in views.song_view(store.state)["lyrics"]] == ["choir/soprano/dsvocoder", "shared/hifigan"]
    payload(tool(song, "write_clips", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": MELODY[:4]}]}))
    stale = views.lyrics_view(store.state, "lead")
    assert stale["state"] == "stale" and stale["vocoder"] == "choir/soprano/dsvocoder"
    write(store, "lead", VERSE_1)  # fitted again: the voice and vocoder stay as chosen
    assert views.lyrics_view(store.state, "lead")["state"] == "current" and views.lyrics_view(store.state, "lead")["vocoder"] == "choir/soprano/dsvocoder"


def test_following_the_guide_keeps_the_voice_and_vocoder_it_chose(song: Session) -> None:
    """The lyrics guide makes a vocal track with a voice and a vocoder, then fits its words with one whole call. Sent
    as the guide writes them (the fit with the melody read), the answer carries the track's choices."""
    text = guide("lyrics")["text"]
    made = json.loads(re.search(r"^```json create_track\n(.*?)\n```$", text, re.MULTILINE | re.DOTALL).group(1))
    fitting = json.loads(re.search(r'^`(\{"track": .*"fit": .*\})`$', text, re.MULTILINE).group(1))
    assert made["kind"] == "vocal" and fitting["track"] == made["track"]
    with_melody(song["store"], track=fitting["fit"]["track"])
    payload(tool(song, "create_track", made))
    fitting["fit"]["melody"] = payload(tool(song, "get_state", {"detail": "melody", "track": fitting["fit"]["track"]}))["melody"]
    fitted = payload(tool(song, "write_lyrics", fitting))
    assert (fitted["voice"], fitted["vocoder"], fitted["state"]) == (made["voice"], made["vocoder"], "current")


def test_lyrics_stay_with_a_guide_that_moves_to_another_port(store: EventStore) -> None:
    with_melody(store)
    write(store, "verse1", VERSE_1)
    store.append("ai.main", "track_updated", {"track": "Vocal", "port": 2, "channel": 7})
    assert state_of(store.state, "verse1") == "current"  # where the melody goes is no part of it
    assert row(store.state, "Vocal")["lyrics"][0]["syllables"][0] == [0, 480, "one "]
    sung = [m for _, m in named(read_midi(export_bytes(store.state).data), "Vocal") if m.type in ("midi_port", "lyrics", "note_on")]
    assert [m.type for m in sung[:3]] == ["midi_port", "lyrics", "note_on"] and (sung[0].port, sung[2].channel) == (1, 6)


def test_a_vocal_tracks_owner_writes_its_words_and_its_guide_is_only_read(store: EventStore) -> None:
    with_melody(store)
    with_melody(store, track="Choir")
    store.append("human", "track_updated", {"track": "Choir", "owner": "human"})
    write(store, "verse1", VERSE_1, track="Choir")  # fitted to a locked guide: it is only read
    assert state_of(store.state, "verse1") == "current"
    store.append("human", "track_updated", {"track": "verse1", "owner": "human"})
    # a locked vocal track's words are not rewritten, cleared or fitted to another guide
    for change in ({"text": "other words\n"}, {}, {"pieces": VERSE_1, "track": "Vocal"}):
        with pytest.raises(BandroomError) as err:
            write(store, "verse1", change.pop("pieces", None), **change)
        assert err.value.code == "NOT_OWNER"
    store.append("human", "track_updated", {"track": "verse1", "owner": "ai.main"})
    store.append("human", "track_updated", {"track": "Choir", "owner": "ai.main"})
    store.append("ai.main", "track_deleted", {"track": "Choir"})
    write(store, "verse1", text="the words alone\n")  # a vocal track whose guide is gone keeps its words, and is written without one
    assert state_of(store.state, "verse1") == "none"


def test_a_vocal_tracks_words_are_written_and_read_before_there_is_any_instrument_track(empty: Session) -> None:
    words = multibyte("** *\n") + "and more\n"
    payload(tool(empty, "create_track", {"track": "verse1", "kind": "vocal"}))
    answer = payload(tool(empty, "write_lyrics", {"track": "verse1", "text": words, "language": "ko", "marks": [{"from": 5, "to": 13, "language": "en"}]}))
    assert answer["track"] == "verse1" and answer["state"] == "none"
    assert payload(tool(empty, "get_state", {}))["tracks"] == [{"track": "verse1", "kind": "vocal"}]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["lyrics"] == [{"track": "verse1", "state": "none"}]
    read = payload(tool(empty, "get_state", {"detail": "lyrics", "track": " verse1"}))
    assert read == {"track": "verse1", "kind": "vocal", "owner": "ai.main", "text": words, "language": "ko", "marks": [{"from": 5, "to": 13, "language": "en"}],
                    "state": "none", "mix": {"volume": 100, "pan": 64, "reverb": 40, "chorus": 0, "delay": 0}, "own_mix": [], "line": "none", "needs": ["fit", "voice"]}
    studio = views.timeline(empty["store"].state, nothing_held(empty["store"].state["revision"]))
    assert studio["tracks"] == [] and [(v["track"], v["fit"], v["text"]) for v in studio["vocals"]] == [("verse1", "none", words)]
    assert error(tool(empty, "get_state", {"detail": "lyrics"}))["code"] == "BAD_ARGUMENT"
    assert error(tool(empty, "get_state", {"detail": "lyrics", "track": "chorus"}))["code"] == "TRACK_MISSING"
    # cleared: the words go, the vocal track stays
    assert payload(tool(empty, "write_lyrics", {"track": "verse1"})) == {"revision": empty["store"].state["revision"], "track": "verse1", "state": "none"}
    assert "text" not in payload(tool(empty, "get_state", {"detail": "lyrics", "track": "verse1"}))
    assert payload(tool(empty, "get_state", {}))["tracks"] == [{"track": "verse1", "kind": "vocal"}]


def test_the_ai_reads_the_melody_and_fits_lyrics_to_it_through_the_tools(song: Session) -> None:
    with_melody(song["store"])
    melody = payload(tool(song, "get_state", {"detail": "melody", "track": "Vocal"}))
    assert melody["notes"][:2] == [[1, "1:1:0", "A", "C4", 480, 90], [2, "1:2:0", "A", "D4", 480, 90]]
    assert melody["notes"][5] == [6, "4:1:0", "A2", "C4", 480, 90] and len(melody["notes"]) == 10
    text, syllables = fit_of(VERSE_1)
    payload(tool(song, "create_track", {"track": "verse1", "kind": "vocal", "voice": "tenor"}))
    answer = payload(tool(song, "write_lyrics", {"track": "verse1", "text": text, "fit": {"track": "Vocal", "melody": melody["melody"], "syllables": syllables}}))
    assert answer == {"revision": song["store"].state["revision"], "track": "verse1", "state": "current", "guide": "Vocal", "voice": "tenor",
                      "syllable_count": 5, "sung_count": 5}
    assert payload(tool(song, "get_state", {"detail": "melody", "track": "Vocal"}))["sung"]["verse1"][0] == ["one ", [1]]
    assert payload(tool(song, "get_state", {"detail": "song"}))["lyrics"] == [{"track": "verse1", "state": "current", "guide": "Vocal", "voice": "tenor"}]
    # A2's first bar, which verse1 does not sing, played once more as a section of its own: notes the fit was not made on
    answer = payload(tool(song, "set_structure", {"sections": [{"name": "Tag", "copy_of": "A2", "copy_bars": [1, 1]}], "order": ["A", "B", "A2", "Tag"]}))
    assert answer["lyrics_stale"] == ["verse1"]
    melody = payload(tool(song, "get_state", {"detail": "melody", "track": "Vocal"}))
    assert melody["notes"][9:11] == [[10, "5:1:0", "A2", "G4", 960, 90], [11, "6:1:0", "Tag", "C4", 480, 90]] and len(melody["notes"]) == 14
    text, syllables = fit_of([("a", [10]), ("gain\n", [11])])
    payload(tool(song, "create_track", {"track": "verse2", "kind": "vocal"}))
    payload(tool(song, "write_lyrics", {"track": "verse2", "text": text, "fit": {"track": "Vocal", "melody": melody["melody"], "syllables": syllables}}))
    assert sent_lyrics(song["store"].state, "Vocal") == [(SECOND_TIME + 1920, "a"), (SECOND_TIME + 3840, "gain\r")]


def test_words_that_read_as_json_are_kept_as_written_through_the_tools(song: Session) -> None:
    store = song["store"]
    payload(tool(song, "create_track", {"track": "draft", "kind": "vocal", "voice": "null"}))
    payload(tool(song, "write_lyrics", {"track": "draft", "text": "seed"}))
    for text in ("null", "[1]", "{}", "true"):
        answer = payload(tool(song, "write_lyrics", {"track": "draft", "text": text}))
        assert (answer["track"], answer["voice"]) == ("draft", "null") and (store.state["tracks"]["draft"]["text"], store.state["tracks"]["draft"]["voice"]) == (text, "null")
    payload(tool(song, "create_track", {"track": "null", "kind": "vocal"}))
    payload(tool(song, "write_lyrics", {"track": "null", "text": "la"}))
    assert payload(tool(song, "get_state", {"detail": "lyrics", "track": "null"}))["text"] == "la"
    with_melody(store, track="[1]")
    assert payload(tool(song, "get_state", {"detail": "melody", "track": "[1]"}))["track"] == "[1]"
    # a list sent as JSON text, as some clients send one, is still read as the list
    payload(tool(song, "write_lyrics", {"track": "draft", "text": "abc", "marks": '[{"from": 0, "to": 2, "hint": "x"}]'}))
    assert {key: store.state["tracks"]["draft"].get(key) for key in ("text", "marks", "language")} == {"text": "abc", "marks": [{"from": 0, "to": 2, "hint": "x"}], "language": None}
