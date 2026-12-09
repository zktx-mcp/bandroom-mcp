"""Sounds beyond General MIDI: what the soundfont offers, variations by bank and other drum kits."""

from __future__ import annotations


import pytest

from bandroom.core.sounds import parse_presets, sound_list
from bandroom.errors import BandroomError
from bandroom.midi.read import read_midi
from bandroom.soundfont import read_presets

from .conftest import soundfont_file
from .test_server import error, payload, tool
from .test_write_tools import empty  # noqa: F401

PRESETS = [("Grand Piano", 0, 0), ("Mellow Grand Piano", 0, 8), ("Tine Electric Piano", 4, 0), ("Standard", 0, 128), ("Brush", 40, 128)]


def soundfont(presets=PRESETS) -> bytes:
    return soundfont_file(presets)


@pytest.fixture
def song(empty):  # noqa: F811
    folder = empty["ws"].root / "soundfonts"
    for old in folder.glob("*"):
        old.unlink()
    (folder / "Test.sf2").write_bytes(soundfont())
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    return empty


def test_the_preset_list_is_read_without_the_samples(tmp_path) -> None:
    path = tmp_path / "t.sf2"
    path.write_bytes(soundfont())
    sounds = parse_presets(read_presets(path))
    assert [(s.name, s.program, s.bank) for s in sounds] == [("Grand Piano", 0, 0), ("Mellow Grand Piano", 0, 8), ("Tine Electric Piano", 4, 0), ("Standard", 0, 128), ("Brush", 40, 128)]
    assert sound_list(sounds) == {"general_midi_sounds": 2, "variations": 1, "programs_with_variations": [0], "drum_kits": [{"name": "Standard", "program": 0}, {"name": "Brush", "program": 40}]}
    (tmp_path / "bad.sf2").write_bytes(b"RIFF\x04\0\0\0WAVE")
    with pytest.raises(BandroomError) as err:
        read_presets(tmp_path / "bad.sf2")
    assert err.value.code == "BAD_SOUNDFONT"


def test_get_sounds_lists_variations_and_drum_kits(song) -> None:
    listed = payload(tool(song, "get_sounds"))
    assert listed["soundfont"] == "Test.sf2" and listed["variations"] == 1 and len(listed["drum_kits"]) == 2
    assert payload(tool(song, "get_sounds", {"program": 0}))["sounds"][1] == {"name": "Mellow Grand Piano", "program": 0, "bank": 8, "general_midi": "Acoustic Grand Piano"}
    assert [s["name"] for s in payload(tool(song, "get_sounds", {"search": "brush"}))["sounds"]] == ["Brush"]


def test_a_variation_and_a_drum_kit_reach_the_midi(song) -> None:
    keys = payload(tool(song, "create_track", {"track": "Keys", "instrument": "Mellow Grand Piano"}))
    assert keys["instrument"] == "sound.mellow_grand_piano@1" and keys["instrument_name"] == "Mellow Grand Piano"
    drums = payload(tool(song, "create_track", {"track": "Drums", "instrument": "drums"}))
    assert drums["instrument_name"] == "Drum Kit"
    assert payload(tool(song, "set_track", {"track": "Drums", "instrument": "Brush"}))["instrument_name"] == "Brush"
    assert error(tool(song, "set_track", {"track": "Keys", "instrument": "Brush"}))["code"] == "BAD_INSTRUMENT"  # a kit only on a drum track
    for track, pitch in (("Keys", "C4"), ("Drums", 38)):
        payload(tool(song, "write_clips", {"track": track, "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": pitch, "duration": "4n"}]}]}))
    midi = read_midi(song["ws"].common_mid.read_bytes())
    keys_setup = [(e.kind, e.get("control"), e.get("value"), e.get("program")) for e in midi.track(1) if e.tick == 0 and e.kind in ("control_change", "program_change")][:3]
    assert keys_setup == [("control_change", 0, 8, None), ("control_change", 32, 0, None), ("program_change", None, None, 0)]
    assert [e.get("program") for e in midi.track(2) if e.kind == "program_change"] == [40]
    assert {e.channel for e in midi.track(2) if e.kind == "note_on"} == {9}  # the first drum track plays on channel 10


def test_a_general_midi_name_comes_before_a_soundfont_name(song) -> None:
    assert payload(tool(song, "create_track", {"track": "EP", "instrument": "Electric Piano 1"}))["instrument"] == "gm.electric_piano_1@1"
    assert error(tool(song, "create_track", {"track": "X", "instrument": "Nothing Like This"}))["code"] == "BAD_INSTRUMENT"


def test_a_track_changes_instrument_during_the_song(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]}))
    payload(tool(song, "create_track", {"track": "Keys", "instrument": "Electric Piano 1"}))
    changes = [{"bar": 3, "instrument": "Mellow Grand Piano"}, {"bar": 4, "beat": 3, "instrument": "String Ensemble 1"}]
    changed = payload(tool(song, "set_track", {"track": "Keys", "instrument_changes": changes}))
    assert changed["instrument_changes"] == [{"bar": 3, "instrument": "sound.mellow_grand_piano@1"}, {"bar": 4, "beat": 3, "instrument": "gm.string_ensemble_1@1"}]
    payload(tool(song, "write_clips", {"track": "Keys", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}]}]}))
    midi = read_midi(song["ws"].common_mid.read_bytes())
    picks = [(e.tick, e.kind, e.get("control"), e.get("value"), e.get("program")) for e in midi.track(1) if e.kind in ("control_change", "program_change") and e.get("control") in (None, 0, 32)]
    assert picks == [
        (0, "control_change", 0, 0, None), (0, "control_change", 32, 0, None), (0, "program_change", None, None, 4),  # every instrument selects its bank
        (3840, "control_change", 0, 8, None), (3840, "control_change", 32, 0, None), (3840, "program_change", None, None, 0),
        (5760 + 960, "control_change", 0, 0, None), (5760 + 960, "control_change", 32, 0, None), (5760 + 960, "program_change", None, None, 48),
    ]
    assert payload(tool(song, "get_state"))["tracks"][0]["instrument_changes"][0]["bar"] == 3
    # after the clip, one undo takes back the change with the instruments it added to the library
    payload(tool(song, "revert"))
    undone = payload(tool(song, "revert"))["undone"]
    assert [c["type"] for c in undone] == ["library_added", "library_added", "track_updated"]
    assert "sound.mellow_grand_piano" not in song["store"].state["library"] and "instrument_changes" not in song["store"].state["tracks"]["Keys"]


def test_instrument_changes_are_checked(song) -> None:
    payload(tool(song, "create_track", {"track": "Keys", "instrument": "Electric Piano 1"}))
    payload(tool(song, "create_track", {"track": "Drums", "instrument": "drums"}))
    def bad(track, changes):
        return error(tool(song, "set_track", {"track": track, "instrument_changes": changes}))
    assert bad("Keys", [{"bar": 2, "instrument": "Flute"}])["code"] == "BAD_INSTRUMENT_CHANGE"  # the song has one bar
    assert bad("Keys", [{"bar": 1, "instrument": "Flute"}])["code"] == "BAD_INSTRUMENT_CHANGE"  # the track's own instrument starts it
    assert bad("Keys", [{"bar": 1, "beat": 5, "instrument": "Flute"}])["where"] == "instrument_changes[0].beat"
    assert bad("Drums", [{"bar": 1, "beat": 3, "instrument": "Flute"}])["code"] == "BAD_INSTRUMENT"
    assert bad("Keys", [{"bar": 1, "beat": 3, "instrument": "Nothing"}])["where"] == "instrument_changes[0].instrument"
    assert payload(tool(song, "set_track", {"track": "Drums", "instrument_changes": [{"bar": 1, "beat": 3, "instrument": "Brush"}]}))["instrument_changes"][0]["instrument"] == "sound.brush@1"


def test_a_second_drum_track_gets_its_own_channel_as_a_drum_part(song) -> None:
    for track in ("Drums", "Perc"):
        payload(tool(song, "create_track", {"track": track, "instrument": "drums"}))
        payload(tool(song, "write_clips", {"track": track, "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 42, "duration": "8n"}]}]}))
    payload(tool(song, "set_track", {"track": "Perc", "instrument": "Brush"}))
    midi = read_midi(song["ws"].common_mid.read_bytes())
    drums, perc = midi.track(1), midi.track(2)
    assert {e.channel for e in drums if e.kind == "note_on"} == {9} and {e.channel for e in perc if e.kind == "note_on"} == {0}
    sysex = [e for e in perc if e.kind == "sysex"]
    assert len(sysex) == 1 and list(sysex[0].get("data")) == [0x41, 0x10, 0x42, 0x12, 0x40, 0x11, 0x15, 0x01, 0x19]  # part 1 is a drum part
    assert [e.get("program") for e in perc if e.kind == "program_change"] == [40]


OTHER = [("Concert Grand", 0, 0), ("Bright Grand", 0, 1), ("Studio Kit", 0, 128)]


@pytest.fixture
def fonts(song):
    folder = song["ws"].root / "soundfonts" / "piano"
    folder.mkdir()
    (folder / "Concert.sf2").write_bytes(soundfont(OTHER))
    return song


def test_get_sounds_lists_every_soundfont_with_folders(fonts) -> None:
    listed = payload(tool(fonts, "get_sounds"))
    assert [(f["soundfont"], f["folder"], f.get("default", False)) for f in listed["soundfonts"]] == [("Test.sf2", "", True), ("piano/Concert.sf2", "piano", False)]
    assert listed["soundfonts"][1]["sounds"] == 2 and listed["soundfonts"][1]["drum_kits"] == 1
    other = payload(tool(fonts, "get_sounds", {"soundfont": "piano/Concert.sf2", "program": 0}))
    assert other["soundfont"] == "piano/Concert.sf2" and [s["name"] for s in other["sounds"]] == ["Concert Grand", "Bright Grand", "Studio Kit"]
    assert error(tool(fonts, "get_sounds", {"soundfont": "piano/None.sf2"}))["code"] == "SOUNDFONT_MISSING"


def test_a_track_plays_a_sound_from_another_soundfont(fonts) -> None:
    keys = payload(tool(fonts, "create_track", {"track": "Keys", "instrument": "Bright Grand", "soundfont": "piano/Concert.sf2"}))
    assert keys["instrument"] == "sound.piano_concert.bright_grand@1" and keys["soundfont"] == "piano/Concert.sf2"
    assert fonts["store"].state["library"]["sound.piano_concert.bright_grand"]["versions"]["1"]["body"] == {"program": 0, "bank": 1, "name": "Bright Grand", "soundfont": "piano/Concert.sf2"}
    # a General MIDI name picks that soundfont's sound at the program; "drums" its drum kit
    assert payload(tool(fonts, "set_track", {"track": "Keys", "instrument": "Acoustic Grand Piano", "soundfont": "piano/Concert.sf2"}))["instrument_name"] == "Concert Grand"
    assert payload(tool(fonts, "create_track", {"track": "Drums", "instrument": "drums", "soundfont": "piano/Concert.sf2"}))["instrument_name"] == "Studio Kit"
    # the default soundfont named is the same as none
    assert payload(tool(fonts, "create_track", {"track": "EP", "instrument": "Mellow Grand Piano", "soundfont": "Test.sf2"}))["instrument"] == "sound.mellow_grand_piano@1"
    assert error(tool(fonts, "create_track", {"track": "X", "instrument": "Harp", "soundfont": "piano/Concert.sf2"}))["code"] == "BAD_INSTRUMENT"
    assert error(tool(fonts, "create_track", {"track": "X", "instrument": "Nothing", "soundfont": "piano/Concert.sf2"}))["hint"].startswith("get_sounds(soundfont=")
    assert error(tool(fonts, "create_track", {"track": "X", "instrument": "Flute", "soundfont": "gone.sf2"}))["code"] == "SOUNDFONT_MISSING"
    assert error(tool(fonts, "set_track", {"track": "Keys", "soundfont": "piano/Concert.sf2"}))["code"] == "BAD_ARGUMENT"
    changed = payload(tool(fonts, "set_track", {"track": "EP", "instrument_changes": [{"bar": 1, "beat": 3, "instrument": "Concert Grand", "soundfont": "piano/Concert.sf2"}]}))
    assert changed["instrument_changes"] == [{"bar": 1, "beat": 3, "instrument": "sound.piano_concert.concert_grand@1"}]
    bad = error(tool(fonts, "set_track", {"track": "EP", "instrument_changes": [{"bar": 1, "beat": 3, "instrument": "Flute", "soundfont": "gone.sf2"}]}))
    assert bad["where"] == "instrument_changes[0].soundfont"
    # the MIDI file names each instrument, with its soundfont when that is not the default one, and sends bank LSB 0
    for track in ("Keys", "EP"):
        payload(tool(fonts, "write_clips", {"track": track, "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}]}]}))
    midi = read_midi(fonts["ws"].common_mid.read_bytes())
    names = {i: [e.get("name") for e in midi.track(i) if e.kind == "instrument_name"] for i in (1, 3)}
    assert names == {1: ["Concert Grand (piano/Concert.sf2)"], 3: ["Mellow Grand Piano", "Concert Grand (piano/Concert.sf2)"]}
    assert {e.get("value") for i in (1, 3) for e in midi.track(i) if e.kind == "control_change" and e.get("control") == 32} == {0}


def test_a_soundfont_moves_to_its_own_bank_lsb(song, tmp_path) -> None:
    from bandroom.soundfont import soundfont_bytes

    assert soundfont_bytes(song["ws"], None) == ("Test.sf2", soundfont())
    moved = tmp_path / "moved.sf2"
    moved.write_bytes(soundfont_bytes(song["ws"], "Test.sf2", 3)[1])
    banks = [int.from_bytes(read_presets(moved)[i + 22 : i + 24], "little") for i in range(0, 38 * len(PRESETS), 38)]
    assert banks == [3 << 8 | bank for _, _, bank in PRESETS]
    assert int.from_bytes(read_presets(moved)[-16:-14], "little") == 0  # the end marker is left alone


def test_without_a_default_soundfont_the_error_names_the_others(fonts) -> None:
    (fonts["ws"].root / "soundfonts" / "Test.sf2").unlink()
    refused = error(tool(fonts, "get_sounds"))
    assert refused["code"] == "NO_SOUNDFONT" and "piano/Concert.sf2" in refused["hint"]


def test_an_unreadable_default_soundfont_names_the_others(fonts, capsys) -> None:
    from bandroom.cli import main

    (fonts["ws"].root / "soundfonts" / "A_cut.sf2").write_bytes(b"RIFF")
    refused = error(tool(fonts, "get_sounds"))
    assert refused["code"] == "BAD_SOUNDFONT" and refused["where"] == "soundfont" and "piano/Concert.sf2" in refused["hint"]
    changed = error(tool(fonts, "create_track", {"track": "Keys", "instrument": 0, "soundfont": "A_cut.sf2"}))
    assert changed["code"] == "BAD_SOUNDFONT" and "piano/Concert.sf2" in changed["hint"]
    main(["doctor", str(fonts["ws"].root)])
    assert "[warn] soundfont" in capsys.readouterr().out
