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


def write_sung(store: EventStore) -> None:
    build_song(store)
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": SUNG}]})


def test_lyrics_follow_their_notes_in_every_repeat(store: EventStore) -> None:
    write_sung(store)
    piano = views.timeline(store.state, nothing_held(store.state["revision"]))["tracks"][0]
    # Section A plays at bar 1 and again at bar 4 (tick 5760); the note without a lyric is left out.
    assert piano["note_lyrics"] == [[0, 480, "春"], [480, 480, "の "], [960, 960, "歌\n"], [5760, 480, "春"], [6240, 480, "の "], [6720, 960, "歌\n"]]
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
    shown = [text for _, _, text in views.timeline(store.state, nothing_held(store.state["revision"]))["tracks"][0]["note_lyrics"]]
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


# --- lyrics: words kept apart from the notes, fitted to a track's melody -------------------------------------------

# A melody in section A, which the song plays twice (bars 1-2 and 4-5): notes 1-5 on its first time, 6-10 on its second.
MELODY = [{"position": f"1:{beat}:0", "pitch": pitch, "duration": "4n"} for beat, pitch in zip(range(1, 5), ["C4", "D4", "E4", "F4"])] + [
    {"position": "2:1:0", "pitch": "G4", "duration": "2n"}
]
SECOND_TIME = 5760  # where A starts again


def with_melody(store: EventStore, notes: list[dict[str, Any]] = MELODY, *, track: str = "Vocal") -> None:
    if not store.state["tracks"]:
        build_song(store)
    create_track(store, "ai.main", track, "Choir Aahs")
    store.append("ai.main", "clips_written", {"track": track, "clips": [{"section": "A", "kind": "notes", "notes": notes}]})


def fit_of(pieces: list[tuple[str, list[int]]]) -> tuple[str, list[list[Any]]]:
    """The text and the syllables of a fit, from its pieces of the text and their notes."""
    text, syllables = "", []
    for piece, notes in pieces:
        text += piece
        syllables.append([len(text), notes])
    return text, syllables


def write(store: EventStore, name: str, pieces: list[tuple[str, list[int]]] | None = None, *, text: str | None = None, track: str = "Vocal",
          author: str = "ai.main", **more: Any):
    """Write lyrics as the AI does: the melody read first, then the fit on it."""
    p: dict[str, Any] = {"lyrics": name, **more}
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


def test_two_verses_on_one_repeated_melody_are_sung_and_shown_alike(store: EventStore) -> None:
    with_melody(store)
    first, second = multibyte("*"), multibyte("* ")
    write(store, "verse1", VERSE_1)
    write(store, "verse2", [(first, [6]), (second, [7]), ("sing ", [8]), ("a ", [9]), ("song\n", [10])])
    shown = row(store.state, "Vocal")["lyrics"]
    assert shown == [
        {"lyrics": "verse1", "syllables": [[0, 480, "one "], [480, 480, "two "], [960, 480, "three "], [1440, 480, "four "], [1920, 960, "five\n"]]},
        {"lyrics": "verse2", "syllables": [[s + SECOND_TIME, d, text] for (s, d, _), text in zip(shown[0]["syllables"], [first, second, "sing ", "a ", "song\n"])]},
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
    assert sent_lyrics(store.state, "Vocal") == [(0, "Sun "), (480, "is "), (960, "ri"), (1200, "sing\r"), (1920, "Moon "), (2400, "is "), (3120, "high\r")]
    assert row(store.state, "Vocal")["lyrics"][0]["syllables"][-1] == [1200, 720, "sing\n"]
    assert [lyrics["lyrics"] for lyrics in views.song_view(store.state)["lyrics"]] == ["verse1", "verse2"]  # draft was taken away
    assert store.state["lyrics"]["verse1"]["lexicons"] == {"en": "lexicons/en.dict"}  # the lexicon a part names, kept with its words


def test_a_fit_holds_only_on_the_melody_it_was_made_on(song: Session) -> None:
    store = song["store"]
    with_melody(store)
    read = views.melody_view(store.state, "Vocal")["melody"]
    payload(tool(song, "write_lyrics", {"lyrics": "verse1", "text": fit_of(VERSE_1)[0], "fit": {"track": "Vocal", "melody": read, "syllables": fit_of(VERSE_1)[1]}}))
    # the same number of notes, one pitch changed: the melody read is not the track's any more
    changed = [dict(MELODY[0]), {**MELODY[1], "pitch": "E4"}, *MELODY[2:]]
    answer = payload(tool(song, "write_clips", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": changed}]}))
    assert answer["lyrics_stale"] == ["verse1"]
    stale = views.lyrics_view(store.state, "verse1")
    assert stale["state"] == "stale" and stale["track"] == "Vocal" and stale["pieces"] == [piece for piece, _ in VERSE_1]
    assert "syllables" not in stale and "input" not in stale and "phrases" not in stale
    assert row(store.state, "Vocal")["lyrics"] == [] and sent_lyrics(store.state, "Vocal") == []
    refused = error(tool(song, "write_lyrics", {"lyrics": "verse1", "text": fit_of(VERSE_1)[0], "fit": {"track": "Vocal", "melody": read, "syllables": fit_of(VERSE_1)[1]}}))
    assert refused["code"] == "BAD_LYRICS" and refused["where"] == "fit.melody"
    write(store, "verse1", VERSE_1)  # fitted again, to the melody as it is
    assert state_of(store.state, "verse1") == "current"
    # a rename keeps the melody; a transposed occurrence changes it
    assert "lyrics_stale" not in payload(tool(song, "set_track", {"track": "Vocal", "new_name": "Lead"}))
    assert state_of(store.state, "verse1") == "current" and views.lyrics_view(store.state, "verse1")["track"] == "Lead"
    answer = payload(tool(song, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "A"}, "transpose": 2}]}))
    assert answer["lyrics_stale"] == ["verse1"]


def test_a_track_made_again_under_the_same_name_is_another_melody(song: Session) -> None:
    store = song["store"]
    with_melody(store)
    write(store, "verse1", VERSE_1)
    answer = payload(tool(song, "delete_track", {"track": "Vocal"}))
    assert answer["lyrics_stale"] == ["verse1"]
    assert views.lyrics_view(store.state, "verse1")["track"] is None  # gone, unlike any track's name
    with_melody(store)  # the same notes on a new track called Vocal
    assert state_of(store.state, "verse1") == "stale"


def test_a_track_whose_name_could_be_read_as_gone_is_still_there(store: EventStore) -> None:
    with_melody(store, track="missing")
    write(store, "verse1", VERSE_1, track="missing")
    store.append("ai.main", "clips_written", {"track": "missing", "clips": [{"section": "A", "kind": "notes", "notes": MELODY[:4]}]})
    studio = next(lyrics for lyrics in views.timeline(store.state, nothing_held(store.state["revision"]))["lyrics"] if lyrics["lyrics"] == "verse1")
    assert (studio["state"], studio["track"], studio["track_id"]) == ("stale", "missing", store.state["tracks"]["missing"]["id"])
    store.append("ai.main", "track_deleted", {"track": "missing"})
    assert views.lyrics_view(store.state, "verse1")["track"] is None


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
        ({"pieces": [("a", [1])], "voice": "../banks"}, "voice"),
        ({"pieces": [("a", [1])], "vocoder": "shared//hifigan"}, "vocoder"),
    ],
)
def test_a_fit_or_record_that_cannot_be_sung_as_written_is_refused(store: EventStore, given: dict[str, Any], where: str) -> None:
    with_melody(store, given.pop("notes", MELODY))
    says = given.pop("says", ())  # what the refusal tells, where a case checks it
    before = store.state["revision"]
    with pytest.raises(BandroomError) as err:
        if "syllables" in given:
            store.append("ai.main", "lyrics_written", {"lyrics": "x", "text": given["text"],
                                                       "fit": {"track": "Vocal", "melody": views.melody_view(store.state, "Vocal")["melody"], "syllables": given["syllables"]}})
        else:
            write(store, "x", given.pop("pieces"), **given)
    assert (err.value.code, err.value.where) == ("BAD_LYRICS", where)
    assert all(part in f"{err.value.message} {err.value.hint}" for part in says)
    assert store.state["revision"] == before  # nothing was recorded


def test_note_lyrics_and_lyrics_stay_apart_in_the_file_the_studio_and_what_is_sung(store: EventStore) -> None:
    with_melody(store, [{**MELODY[0], "lyric": "la"}, *MELODY[1:]])
    with_melody(store, track="Choir")  # a choir sings on a track of its own
    write(store, "lead", [("Hey ", [1]), ("you\n", [2, 3])], voice="lead")
    write(store, "harmony", [("ooh\n", [1, 2, 3, 4, 5])], voice="alto")
    write(store, "choir", [("ah\n", [6])], track="Choir")
    vocal = row(store.state, "Vocal")
    assert vocal["note_lyrics"] == [[0, 480, "la"], [SECOND_TIME, 480, "la"]]
    assert [(lyrics["lyrics"], lyrics["voice"]) for lyrics in vocal["lyrics"]] == [("harmony", "alto"), ("lead", "lead")]
    assert [lyrics["lyrics"] for lyrics in row(store.state, "Choir")["lyrics"]] == ["choir"]
    built = export_bytes(store.state)
    vocal_id = store.state["tracks"]["Vocal"]["id"]
    sources = {m.source[:2] if m.source[0] == "lyrics" else m.source[0] for m in built.schedule if m.data[:2] == b"\xff\x05" and m.origin == vocal_id}
    assert sources == {("lyrics", "harmony"), ("lyrics", "lead"), "note lyric"}
    assert sorted(sent_lyrics(store.state, "Vocal")) == sorted([(0, "la"), (0, "Hey "), (0, "ooh\r"), (480, "you\r"), (SECOND_TIME, "la")])
    # what a singing synthesizer is given for lyrics is theirs alone: no note lyric, no other lyrics
    decided = sending(store.state)
    lead = next(lyrics for lyrics in fitted(store.state, decided) if lyrics.name == "lead")
    [given] = phrases(lead, time_map(store.state, decided.layout))  # notes that follow one another: one phrase
    assert [(s.syllable, s.role, [said.word.text for said in s.said]) for s in given.segments] == [(1, WHOLE, ["Hey"]), (2, WHOLE, ["you"])]
    assert line_content(lead.record, [given])["voice"] == "lead"
    assert [list(n) for n in given.segments[1].notes] == [[480, 960, 62, 0.625, 1.25], [960, 1440, 64, 1.25, 1.875]]  # 96 bpm: 0.625 seconds a beat


def test_two_voices_take_turns_then_sing_together_on_instruments_from_two_soundfonts(song: Session) -> None:
    """A duet: the soprano sings the first A alone, the alto answers in B, and both sing the last A together, each part
    on a track of its own with its own voice, one track's instrument from the default soundfont and the other's from a
    second one. Each part sings only the notes its fit lists, and the lyrics change nothing the song sends besides its
    lyric events: the instruments still come from their soundfonts."""
    store = song["store"]
    use_soundfonts(song["ws"], {"Test.sf2": PRESETS, "choir/Other.sf2": OTHER})
    payload(tool(song, "create_track", {"track": "Soprano", "instrument": "Choir Aahs"}))
    payload(tool(song, "create_track", {"track": "Alto", "instrument": "Bright Grand", "soundfont": "choir/Other.sf2"}))
    payload(tool(song, "write_clips", {"track": "Soprano", "clips": [{"section": "A", "kind": "notes", "notes": MELODY}]}))
    alto = {"A": [{"position": "1:1:0", "pitch": "A3", "duration": "2n"}, {"position": "1:3:0", "pitch": "G3", "duration": "2n"}],
            "B": [{"position": "1:1:0", "pitch": "E4", "duration": "4n"}, {"position": "1:2:0", "pitch": "D4", "duration": "2n."}]}
    payload(tool(song, "write_clips", {"track": "Alto", "clips": [{"section": section, "kind": "notes", "notes": notes} for section, notes in alto.items()]}))
    before = [m for m in export_bytes(store.state).schedule]
    # the soprano: notes 1-5 (first A) alone, 6-10 (last A) with the alto; the alto plays its A notes 1-2 unsung, answers
    # on 3-4 (B), and sings 5-6 (last A)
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
    given = {name: phrases(lyrics, time_map(store.state, decided.layout)) for name, lyrics in parts.items()}
    assert tuple(line_content(parts[name].record, given[name])["voice"] for name in ("call", "answer")) == ("soprano", "choir/alto")
    together = {name: [(said.word.text, s.notes[0][2]) for phrase in found for s in phrase.segments if s.notes[0][0] == SECOND_TIME for said in s.said]
                for name, found in given.items()}
    assert together == {"call": [("Home", 60)], "answer": [("Home", 57)]}
    # the instruments, and everything else the song sends, as before the lyrics
    built = export_bytes(store.state)
    assert [m for m in built.schedule if m.data[:2] != b"\xff\x05"] == [m for m in before if m.data[:2] != b"\xff\x05"]
    uses = {m.origin: m.use.soundfont for m in built.schedule if m.use is not None}
    assert (uses[store.state["tracks"]["Soprano"]["id"]], uses[store.state["tracks"]["Alto"]["id"]]) == ("", "choir/Other.sf2")
    # each track names the soundfont its sound was chosen from: the project's default one (Test.sf2) and the second
    assert (row(store.state, "Soprano")["soundfonts"], row(store.state, "Alto")["soundfonts"]) == (["Test.sf2"], ["choir/Other.sf2"])


def test_language_marks_and_voice_stay_with_the_words_and_what_is_sung_follows_them(song: Session) -> None:
    store = song["store"]
    with_melody(store)
    marks = [{"from": 4, "to": 7, "hint": "too"}]
    write(store, "verse1", VERSE_1, language="en", marks=marks, voice="banks/tenor")
    first = views.lyrics_view(store.state, "verse1")["input"]
    payload(tool(song, "set_song_info", {"bpm": 140}))  # the same ticks, other seconds
    tempo = views.lyrics_view(store.state, "verse1")
    assert tempo["state"] == "current" and tempo["input"] != first
    write(store, "verse1", VERSE_1, language="en", marks=marks, voice="banks/alto")
    voice = views.lyrics_view(store.state, "verse1")["input"]
    write(store, "verse1", [("One ", [1]), *VERSE_1[1:]], language="en", marks=marks, voice="banks/alto")
    words = views.lyrics_view(store.state, "verse1")["input"]
    assert len({first, tempo["input"], voice, words}) == 4
    payload(tool(song, "write_clips", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": MELODY[:4]}]}))
    stale = views.lyrics_view(store.state, "verse1")
    assert stale["state"] == "stale" and (stale["language"], stale["marks"], stale["voice"]) == ("en", marks, "banks/alto")
    # a language tag by its syntax (RFC 5646 §2.1): script, region, variant, extension, private use, grandfathered
    for tag in ("zh-Hant-TW", "de-CH-1996", "en-a-bbb-x-a", "x-vocal", "i-default", "en-GB-oed"):
        write(store, "verse1", text="la\n", language=tag)
        assert views.lyrics_view(store.state, "verse1")["language"] == tag


def test_a_vocoder_is_chosen_with_the_words_and_kept_through_a_refit_and_an_undo(song: Session) -> None:
    """Parts name their vocoders, a shared one and then one of their own. A change of vocoder alone changes what is
    sung, and the choice stays with the words through a stale fit, a refit and an undo."""
    store = song["store"]
    with_melody(store)
    write(store, "lead", VERSE_1, voice="choir/soprano")
    write(store, "harmony", [("ooh\n", [1, 2, 3, 4, 5])], voice="choir/alto", vocoder="shared/hifigan")
    assert "vocoder" not in store.state["lyrics"]["lead"]  # none chosen: none kept, none taken for one
    before = views.lyrics_view(store.state, "lead")["input"]
    text, syllables = fit_of(VERSE_1)
    chosen = {"lyrics": "lead", "text": text, "voice": "choir/soprano", "vocoder": "shared/hifigan",
              "fit": {"track": "Vocal", "melody": views.melody_view(store.state, "Vocal")["melody"], "syllables": syllables}}
    answer = payload(tool(song, "write_lyrics", chosen))
    assert (answer["voice"], answer["vocoder"]) == ("choir/soprano", "shared/hifigan")
    shared = store.state["revision"]
    assert views.lyrics_view(store.state, "lead")["input"] != before
    assert error(tool(song, "write_lyrics", chosen))["code"] == "NO_CHANGE"
    payload(tool(song, "write_lyrics", {**chosen, "vocoder": "choir/soprano/dsvocoder"}))
    assert [(lyrics["lyrics"], lyrics["vocoder"]) for lyrics in row(store.state, "Vocal")["lyrics"]] == [("harmony", "shared/hifigan"), ("lead", "choir/soprano/dsvocoder")]
    assert [lyrics["vocoder"] for lyrics in views.song_view(store.state)["lyrics"]] == ["shared/hifigan", "choir/soprano/dsvocoder"]
    payload(tool(song, "write_clips", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": MELODY[:4]}]}))
    stale = views.lyrics_view(store.state, "lead")
    assert stale["state"] == "stale" and stale["vocoder"] == "choir/soprano/dsvocoder"
    write(store, "lead", VERSE_1, voice="choir/soprano", vocoder="choir/soprano/dsvocoder")  # fitted again
    assert views.lyrics_view(store.state, "lead")["state"] == "current"
    payload(tool(song, "revert", {"to_revision": shared}))
    back = views.lyrics_view(store.state, "lead")
    assert (back["state"], back["vocoder"]) == ("current", "shared/hifigan")


def test_following_the_guide_keeps_the_voice_and_vocoder_it_chose(song: Session) -> None:
    """The lyrics guide writes verse1 with a voice and a vocoder, then fits it with one whole call. Sent as the guide
    writes them (the fit with the melody read), both answers carry the same choices."""
    text = guide("lyrics")["text"]
    first = json.loads(re.search(r"^```json write_lyrics\n(.*?)\n```$", text, re.MULTILINE | re.DOTALL).group(1))
    fitting = json.loads(re.search(r'^`(\{"lyrics": .*"fit": .*\})`$', text, re.MULTILINE).group(1))
    assert {key: value for key, value in fitting.items() if key != "fit"} == first
    with_melody(song["store"], track=fitting["fit"]["track"])
    written = payload(tool(song, "write_lyrics", first))
    fitting["fit"]["melody"] = payload(tool(song, "get_state", {"detail": "melody", "track": fitting["fit"]["track"]}))["melody"]
    fitted = payload(tool(song, "write_lyrics", fitting))
    assert (fitted["voice"], fitted["vocoder"], fitted["state"]) == (written["voice"], written["vocoder"], "current")


def test_lyrics_are_fitted_and_read_while_the_song_cannot_be_sent(store: EventStore) -> None:
    with_melody(store)
    for n in range(15):  # with the piano, 16 pitched tracks that play: one more than a MIDI file has channels for
        with_melody(store, track=f"Extra{n}")
    assert sending(store.state).refused is not None
    write(store, "verse1", VERSE_1)
    assert state_of(store.state, "verse1") == "current"
    assert row(store.state, "Vocal")["lyrics"][0]["syllables"][0] == [0, 480, "one "]
    with pytest.raises(BandroomError) as err:
        export_bytes(store.state)
    assert err.value.code == "TOO_MANY_TRACKS"


def test_a_tracks_owner_writes_what_it_sings(store: EventStore) -> None:
    with_melody(store)
    with_melody(store, track="Choir")
    store.append("human", "track_updated", {"track": "Choir", "owner": "human"})
    with pytest.raises(BandroomError) as err:
        write(store, "verse1", VERSE_1, track="Choir")  # fitted to a locked track
    assert err.value.code == "NOT_OWNER"
    store.append("human", "track_updated", {"track": "Choir", "owner": "ai.main"})  # from here only Vocal is locked
    write(store, "verse1", VERSE_1)
    store.append("human", "track_updated", {"track": "Vocal", "owner": "human"})
    # what a locked track sings is not rewritten, taken away or moved to another track (Choir, which is not locked)
    for change in ({"text": "other words\n"}, {}, {"pieces": VERSE_1, "track": "Choir"}):
        with pytest.raises(BandroomError) as err:
            write(store, "verse1", change.pop("pieces", None), **change)
        assert err.value.code == "NOT_OWNER"
    store.append("human", "track_updated", {"track": "Vocal", "owner": "ai.main"})
    store.append("ai.main", "track_deleted", {"track": "Vocal"})
    write(store, "verse1", text="the words alone\n")  # lyrics no track sings are the main agent's
    assert state_of(store.state, "verse1") == "none"
    revision = store.state["revision"]
    store.append("ai.main", "reverted", {"to_revision": revision - 2})  # before the deletion and the rewrite
    assert state_of(store.state, "verse1") == "current"


def test_lyrics_are_written_and_read_before_there_is_any_track(empty: Session) -> None:
    words = multibyte("** *\n") + "and more\n"
    answer = payload(tool(empty, "write_lyrics", {"lyrics": "verse1", "text": words, "language": "ko", "marks": [{"from": 5, "to": 13, "language": "en"}]}))
    assert answer["lyrics"] == "verse1" and answer["state"] == "none"
    assert payload(tool(empty, "get_state", {}))["lyrics_count"] == 1
    assert payload(tool(empty, "get_state", {"detail": "song"}))["lyrics"] == [{"lyrics": "verse1", "state": "none"}]
    read = payload(tool(empty, "get_state", {"detail": "lyrics", "lyrics": " verse1"}))
    assert read == {"lyrics": "verse1", "text": words, "language": "ko", "marks": [{"from": 5, "to": 13, "language": "en"}], "state": "none",
                    "mix": {"volume": 100, "pan": 64}, "own_mix": [], "line": "none", "needs": ["fit", "voice", "vocoder"]}
    studio = views.timeline(empty["store"].state, nothing_held(empty["store"].state["revision"]))
    assert studio["tracks"] == [] and studio["lyrics"] == [{"lyrics": "verse1", "state": "none", "text": words}]
    assert error(tool(empty, "get_state", {"detail": "lyrics"}))["code"] == "BAD_ARGUMENT"
    assert error(tool(empty, "get_state", {"detail": "lyrics", "lyrics": "chorus"}))["code"] == "LYRICS_MISSING"
    assert payload(tool(empty, "write_lyrics", {"lyrics": "verse1"})) == {"revision": empty["store"].state["revision"], "deleted": "verse1"}
    assert "lyrics_count" not in payload(tool(empty, "get_state", {}))
    assert payload(tool(empty, "revert", {}))["undone"][0]["target"] == "verse1"
    assert state_of(empty["store"].state, "verse1") == "none"


def test_the_ai_reads_the_melody_and_fits_lyrics_to_it_through_the_tools(song: Session) -> None:
    with_melody(song["store"])
    melody = payload(tool(song, "get_state", {"detail": "melody", "track": "Vocal"}))
    assert melody["notes"][:2] == [[1, "1:1:0", "A", 1, 1, "C4", 480], [2, "1:2:0", "A", 1, 1, "D4", 480]]
    assert melody["notes"][5] == [6, "4:1:0", "A", 2, 1, "C4", 480] and len(melody["notes"]) == 10
    text, syllables = fit_of(VERSE_1)
    answer = payload(tool(song, "write_lyrics", {"lyrics": "verse1", "text": text, "voice": "tenor", "fit": {"track": "Vocal", "melody": melody["melody"], "syllables": syllables}}))
    assert answer == {"revision": song["store"].state["revision"], "lyrics": "verse1", "state": "current", "track": "Vocal", "voice": "tenor",
                      "syllable_count": 5, "sung_count": 5}
    assert payload(tool(song, "get_state", {"detail": "melody", "track": "Vocal"}))["sung"]["verse1"][0] == ["one ", [1]]
    assert payload(tool(song, "get_state", {"detail": "song"}))["lyrics"] == [{"lyrics": "verse1", "state": "current", "track": "Vocal", "voice": "tenor"}]
    # the first bar of A's second occurrence played twice: two passes of one occurrence, each with notes of its own
    answer = payload(tool(song, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "A"}, "repeat_bars": {"from_bar": 1, "to_bar": 1, "count": 2}}]}))
    assert answer["lyrics_stale"] == ["verse1"]
    melody = payload(tool(song, "get_state", {"detail": "melody", "track": "Vocal"}))
    assert melody["notes"][8:10] == [[9, "4:4:0", "A", 2, 1, "F4", 480], [10, "5:1:0", "A", 2, 2, "C4", 480]] and len(melody["notes"]) == 14
    text, syllables = fit_of([("a", [10]), ("gain\n", [11])])
    payload(tool(song, "write_lyrics", {"lyrics": "verse2", "text": text, "fit": {"track": "Vocal", "melody": melody["melody"], "syllables": syllables}}))
    assert sent_lyrics(song["store"].state, "Vocal") == [(SECOND_TIME + 1920, "a"), (SECOND_TIME + 2400, "gain\r")]


def test_words_that_read_as_json_are_kept_as_written_through_the_tools(song: Session) -> None:
    store = song["store"]
    payload(tool(song, "write_lyrics", {"lyrics": "draft", "text": "seed"}))
    for text in ("null", "[1]", "{}", "true"):
        answer = payload(tool(song, "write_lyrics", {"lyrics": "draft", "text": text, "voice": "null"}))
        assert (answer["lyrics"], answer["voice"]) == ("draft", "null") and store.state["lyrics"]["draft"] == {"text": text, "voice": "null"}
    payload(tool(song, "write_lyrics", {"lyrics": "null", "text": "la"}))
    assert payload(tool(song, "get_state", {"detail": "lyrics", "lyrics": "null"}))["text"] == "la"
    with_melody(store, track="[1]")
    assert payload(tool(song, "get_state", {"detail": "melody", "track": "[1]"}))["track"] == "[1]"
    # a list sent as JSON text, as some clients send one, is still read as the list
    payload(tool(song, "write_lyrics", {"lyrics": "draft", "text": "abc", "marks": '[{"from": 0, "to": 2, "hint": "x"}]'}))
    assert store.state["lyrics"]["draft"] == {"text": "abc", "marks": [{"from": 0, "to": 2, "hint": "x"}]}
