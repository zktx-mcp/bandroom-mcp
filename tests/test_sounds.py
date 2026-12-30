"""Sounds beyond General MIDI: what the soundfont offers, variations by bank and other drum kits."""

from __future__ import annotations

import hashlib

import pytest

from bandroom.core.sounds import PRESET_RECORD, sound_list
from bandroom.errors import BandroomError
from bandroom.soundfont import soundfont_list, soundfont_sounds

from .conftest import OTHER, PRESETS, error, finished, payload, resources, soundfont_file, tool, use_soundfonts
from .midi_view import exported, track


def picks(midi, index: int) -> list[tuple[int, str, int]]:
    """How a track picks its sounds: (tick, "bank" | "bank_lsb" | "program", value)."""
    chosen = {0: "bank", 32: "bank_lsb"}
    return [
        (t, "program", m.program) if m.type == "program_change" else (t, chosen[m.control], m.value)
        for t, m in track(midi, index)
        if m.type == "program_change" or (m.type == "control_change" and m.control in chosen)
    ]


@pytest.fixture
def on_test_font(empty):
    """A one-bar song on Test.sf2 (PRESETS)."""
    use_soundfonts(empty["ws"])
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    return empty


def test_the_preset_list_is_read_without_the_samples(on_test_font) -> None:
    ws = on_test_font["ws"]
    path, sounds = soundfont_sounds(ws)
    assert path == "Test.sf2"
    assert [(s.name, s.program, s.bank) for s in sounds] == [("Grand Piano", 0, 0), ("Mellow Grand Piano", 0, 8), ("Tine Electric Piano", 4, 0), ("Standard", 0, 128), ("Brush", 40, 128)]
    # the soundfont's own names always, with General MIDI's beside them in a General MIDI one
    assert sound_list(sounds, general_midi=True) == {
        "sounds": [{"name": "Grand Piano", "program": 0, "bank": 0, "general_midi": "Acoustic Grand Piano"}, {"name": "Tine Electric Piano", "program": 4, "bank": 0, "general_midi": "Electric Piano 1"}],
        "variations": 1, "programs_with_variations": [0], "drum_kits": [{"name": "Standard", "program": 0}, {"name": "Brush", "program": 40}]}
    # the sound each number picks: one at another bank where the number has none at bank 0
    told = sound_list(sounds[1:], general_midi=False)
    assert told["sounds"] == [{"name": "Mellow Grand Piano", "program": 0, "bank": 8}, {"name": "Tine Electric Piano", "program": 4, "bank": 0}]
    (resources(ws) / "bad.sf2").write_bytes(b"RIFF\x04\0\0\0WAVE")
    with pytest.raises(BandroomError) as err:
        soundfont_sounds(ws, "bad.sf2")
    assert err.value.code == "BAD_SOUNDFONT" and "is not a soundfont" in err.value.message


def test_a_soundfont_cut_short_or_reading_past_its_list_is_refused(on_test_font) -> None:
    ws, folder = on_test_font["ws"], resources(on_test_font["ws"])
    whole = soundfont_file(PRESETS)
    phdr = whole.index(b"phdr")
    past = bytearray(whole + bytes(600))  # the preset list's size reaching past its list into bytes after it
    past[phdr + 4:phdr + 8] = (int.from_bytes(whole[phdr + 4:phdr + 8], "little") + 400).to_bytes(4, "little")
    cuts = (whole[:whole.index(b"pdta") - 5], whole[:whole.index(b"sdta") + 6], whole[:phdr + 8 + 2 * PRESET_RECORD.size], bytes(past))
    for data in cuts:  # in a list's header, in the samples, at the end of a preset record, past the list
        (folder / "cut.sf2").write_bytes(data)  # after Test.sf2 by name: not the default
        with pytest.raises(BandroomError) as err:
            soundfont_sounds(ws, "cut.sf2")
        assert err.value.code == "BAD_SOUNDFONT" and "cut short" in err.value.message
    (folder / "none.sf2").write_bytes(soundfont_file([]))  # only the record that ends the list
    with pytest.raises(BandroomError) as err:
        soundfont_sounds(ws, "none.sf2")
    assert err.value.code == "BAD_SOUNDFONT"
    # in the folder, the list says so of that file, and the other soundfonts are read as before
    (folder / "cut.sf2").write_bytes(cuts[1])
    listed = payload(tool(on_test_font, "get_sounds"))
    rows = {row["soundfont"]: row for row in listed["soundfonts"]}
    assert "cut short" in rows["cut.sf2"]["error"] and "error" not in rows["Test.sf2"] and listed["soundfont"] == "Test.sf2"


def test_the_first_header_is_active_before_sorting_offers(empty):
    use_soundfonts(empty["ws"], {"Test.sf2": [("Zulu", 40, 0), ("Alpha", 40, 0), ("Zulu", 40, 8)]})
    listed = payload(tool(empty, "get_sounds", {"program": 40}))
    assert [(s["name"], s["bank"]) for s in listed["sounds"]] == [("Zulu", 0), ("Zulu", 8)]
    assert error(tool(empty, "create_track", {"track": "Solo", "instrument": "Alpha"}))["code"] == "BAD_INSTRUMENT"
    chosen = payload(tool(empty, "create_track", {"track": "Solo", "instrument": {"program": 40, "bank": 8}}))
    assert chosen["instrument_name"] == "Zulu" and chosen["bank"] == 8


def test_get_sounds_lists_variations_and_drum_kits(on_test_font) -> None:
    listed = payload(tool(on_test_font, "get_sounds"))
    assert listed["soundfont"] == "Test.sf2" and listed["variations"] == 1 and len(listed["drum_kits"]) == 2
    assert payload(tool(on_test_font, "get_sounds", {"program": 0}))["sounds"][1] == {"name": "Mellow Grand Piano", "program": 0, "bank": 8, "general_midi": "Acoustic Grand Piano"}
    assert [s["name"] for s in payload(tool(on_test_font, "get_sounds", {"search": "brush"}))["sounds"]] == ["Brush"]


def test_the_soundfont_list_shows_each_files_own_name_and_copyright(on_test_font) -> None:
    folder = resources(on_test_font["ws"])
    (folder / "Named.sf2").write_bytes(soundfont_file(OTHER, name="Concert Set", copyright="(c) 2026 Someone"))
    (folder / "Unreadable.sf2").write_bytes(b"RIFF\0\0\0\0sfbk")
    listed = {f["soundfont"]: f for f in payload(tool(on_test_font, "get_sounds"))["soundfonts"]}
    assert (listed["Named.sf2"]["name"], listed["Named.sf2"]["copyright"]) == ("Concert Set", "(c) 2026 Someone")
    assert listed["Test.sf2"]["name"] == "Test" and "copyright" not in listed["Test.sf2"]  # without its own name, the file's
    assert listed["Unreadable.sf2"]["name"] == "Unreadable" and "preset list" in listed["Unreadable.sf2"]["error"]


def test_a_variation_and_a_drum_kit_reach_the_midi(on_test_font) -> None:
    keys = payload(tool(on_test_font, "create_track", {"track": "Keys", "instrument": "Mellow Grand Piano"}))
    assert keys["instrument"] == "sound.mellow_grand_piano@1" and keys["instrument_name"] == "Mellow Grand Piano"
    drums = payload(tool(on_test_font, "create_track", {"track": "Drums", "instrument": "drums"}))
    assert drums["instrument_name"] == "Drum Kit"
    assert payload(tool(on_test_font, "set_track", {"track": "Drums", "instrument": "Brush"}))["instrument_name"] == "Brush"
    assert error(tool(on_test_font, "set_track", {"track": "Keys", "instrument": "Brush"}))["code"] == "BAD_INSTRUMENT"  # a kit only on a drum track
    for name, pitch in (("Keys", "C4"), ("Drums", 38)):
        payload(tool(on_test_font, "write_clips", {"track": name, "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": pitch, "duration": "4n"}]}]}))
    midi = exported(on_test_font)
    assert picks(midi, 1)[:3] == [(0, "bank", 8), (0, "bank_lsb", 0), (0, "program", 0)]
    assert [m.program for _, m in track(midi, 2) if m.type == "program_change"] == [40]
    assert {m.channel for _, m in track(midi, 2) if m.type == "note_on"} == {9}  # the first drum track plays on channel 10


def test_a_general_midi_name_comes_before_a_soundfont_name(on_test_font) -> None:
    # The default soundfont has a sound of exactly that name at other numbers: the name still means General MIDI's.
    use_soundfonts(on_test_font["ws"], {"Test.sf2": [*PRESETS, ("Electric Piano 1", 73, 8)]})
    assert payload(tool(on_test_font, "create_track", {"track": "EP", "instrument": "Electric Piano 1"}))["instrument"] == "gm.electric_piano_1@1"
    chosen = payload(tool(on_test_font, "get_state", {"detail": "track", "track": "EP"}))["instruments"]["gm.electric_piano_1@1"]
    assert (chosen["program"], chosen["bank"], chosen["soundfont"]) == (4, 0, None)
    assert (chosen["instrument_name"], chosen["preset"]) == ("Electric Piano 1", "Tine Electric Piano")  # and what the file calls it
    assert error(tool(on_test_font, "create_track", {"track": "X", "instrument": "Nothing Like This"}))["code"] == "BAD_INSTRUMENT"


def test_a_sound_spelled_exactly_comes_before_one_differing_in_case(on_test_font) -> None:
    # presets apart by their numbers: two pitched sounds a case apart, and a kit a case apart from a pitched sound
    presets = [("Air", 1, 1), ("AIR", 2, 1), ("ROOM", 3, 1), ("Room", 8, 128)]
    use_soundfonts(on_test_font["ws"], {"Test.sf2": presets, "other/Alt.sf2": presets})
    named = lambda track, name, **kw: payload(tool(on_test_font, "create_track", {"track": track, "instrument": name, **kw}))["instrument_name"]  # noqa: E731
    assert named("Pad", "AIR") == "AIR" and named("Pad2", "Air") == "Air"  # in one role
    assert named("Pad3", "air") == "Air"  # spelled otherwise: the first listed, as before
    assert named("Low", "ROOM") == "ROOM" and named("Low2", "room") == "ROOM"  # the pitched sound, exact or else first
    payload(tool(on_test_font, "create_track", {"track": "Kit", "instrument": "drums"}))
    assert payload(tool(on_test_font, "set_track", {"track": "Kit", "instrument": "Room"}))["instrument_name"] == "Room"  # the kit spelled so
    assert named("Alt", "AIR", soundfont="other/Alt.sf2") == "AIR"  # another soundfont reads names alike


def test_a_track_changes_instrument_during_the_song(on_test_font) -> None:
    payload(tool(on_test_font, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    payload(tool(on_test_font, "create_track", {"track": "Keys", "instrument": "Electric Piano 1"}))
    changes = [{"section": "B", "bar": 1, "instrument": "Mellow Grand Piano"}, {"section": "B", "bar": 2, "beat": 3, "instrument": "String Ensemble 1"}]
    changed = payload(tool(on_test_font, "set_track", {"track": "Keys", "instrument_changes": changes}))
    assert changed["instrument_changes"] == [{"section": "B", "bar": 1, "instrument": "sound.mellow_grand_piano@1"}, {"section": "B", "bar": 2, "beat": 3, "instrument": "gm.string_ensemble_1@1"}]
    payload(tool(on_test_font, "write_clips", {"track": "Keys", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}]}]}))
    assert picks(exported(on_test_font), 1) == [
        (0, "bank", 0), (0, "bank_lsb", 0), (0, "program", 4),  # every instrument selects its bank
        (3840, "bank", 8), (3840, "bank_lsb", 0), (3840, "program", 0),
        (5760 + 960, "bank", 0), (5760 + 960, "bank_lsb", 0), (5760 + 960, "program", 48),
    ]
    keys = payload(tool(on_test_font, "get_state", {"detail": "track", "track": "Keys"}))
    assert (keys["instrument_changes"][0]["section"], keys["instrument_changes"][0]["bar"]) == ("B", 1)
    # each instrument the track names, by the reference that pins its version, as the file writes it (the numbers above)
    written = {ref: (i["instrument_name"], i["program"], i["bank"], i["bank_lsb"], i["drums"], i["soundfont"]) for ref, i in keys["instruments"].items()}
    assert written == {
        keys["instrument"]: ("Electric Piano 1", 4, 0, 0, False, None),
        "sound.mellow_grand_piano@1": ("Mellow Grand Piano", 0, 8, 0, False, None),
        "gm.string_ensemble_1@1": ("String Ensemble 1", 48, 0, 0, False, None),
    }


def test_instrument_changes_are_checked(on_test_font) -> None:
    payload(tool(on_test_font, "create_track", {"track": "Keys", "instrument": "Electric Piano 1"}))
    payload(tool(on_test_font, "create_track", {"track": "Drums", "instrument": "drums"}))
    def bad(name, changes):
        return error(tool(on_test_font, "set_track", {"track": name, "instrument_changes": changes}))
    assert bad("Keys", [{"section": "A", "bar": 2, "instrument": "Flute"}])["code"] == "BAD_INSTRUMENT_CHANGE"  # the song has one bar
    assert bad("Keys", [{"section": "A", "bar": 1, "beat": 5, "instrument": "Flute"}])["where"] == "instrument_changes[0].beat"
    assert bad("Drums", [{"section": "A", "bar": 1, "beat": 3, "instrument": "Flute"}])["code"] == "BAD_INSTRUMENT"
    assert bad("Keys", [{"section": "A", "bar": 1, "beat": 3, "instrument": "Nothing"}])["where"] == "instrument_changes[0].instrument"
    assert payload(tool(on_test_font, "set_track", {"track": "Drums", "instrument_changes": [{"section": "A", "bar": 1, "beat": 3, "instrument": "Brush"}]}))["instrument_changes"][0]["instrument"] == "sound.brush@1"


def test_an_instrument_or_soundfont_of_the_wrong_shape_is_refused_where_it_is_given(on_test_font) -> None:
    payload(tool(on_test_font, "create_track", {"track": "Keys", "instrument": "Electric Piano 1"}))
    revision = on_test_font["store"].latest_revision()
    for font in (5, ["Test.sf2"], {"path": "Test.sf2"}):  # a soundfont is a path
        bad = error(tool(on_test_font, "set_track", {"track": "Keys", "instrument_changes": [{"section": "A", "bar": 1, "beat": 3, "instrument": "Flute", "soundfont": font}]}))
        assert (bad["code"], bad["where"]) == ("BAD_ARGUMENT", "instrument_changes[0].soundfont"), font
    # digits int cannot read (a superscript, more than it reads at once) are a name no instrument has, in a reference too
    for name in ("²", "7" * 5000, "gm.electric_piano_1@²", "gm.electric_piano_1@" + "1" * 5000):
        bad = error(tool(on_test_font, "create_track", {"track": "X", "instrument": name}))
        assert (bad["code"], bad["where"]) == ("BAD_INSTRUMENT", "instrument"), name[:30]
    assert on_test_font["store"].latest_revision() == revision
    # digits as they are read today: a program number, also in another script's digits, and a pinned version
    assert payload(tool(on_test_font, "create_track", {"track": "Flute", "instrument": " 73 "}))["instrument"] == "gm.flute@1"
    assert payload(tool(on_test_font, "create_track", {"track": "Flute2", "instrument": "٧٣"}))["instrument"] == "gm.flute@1"
    assert payload(tool(on_test_font, "create_track", {"track": "EP", "instrument": "gm.electric_piano_1@1"}))["instrument"] == "gm.electric_piano_1@1"


def test_each_use_of_a_sound_is_pinned_to_the_version_with_its_body(on_test_font) -> None:
    # two presets of one name in different banks make one library id with two bodies
    use_soundfonts(on_test_font["ws"], {"Test.sf2": [("Twin", 1, 1), ("Twin", 1, 2)]})
    payload(tool(on_test_font, "create_track", {"track": "Keys", "instrument": 4}))
    changes = [{"section": "A", "bar": 1, "beat": 2, "instrument": {"program": 1, "bank": 1}}, {"section": "A", "bar": 1, "beat": 3, "instrument": {"program": 1, "bank": 2}},
               {"section": "A", "bar": 1, "beat": 4, "instrument": {"program": 1, "bank": 1}}]
    changed = payload(tool(on_test_font, "set_track", {"track": "Keys", "instrument_changes": changes}))
    assert [c["instrument"] for c in changed["instrument_changes"]] == ["sound.twin@1", "sound.twin@2", "sound.twin@1"]
    versions = on_test_font["store"].state["library"]["sound.twin"]["versions"]
    assert {v: body["body"]["bank"] for v, body in versions.items()} == {"1": 1, "2": 2}
    # the track's detail names each by its version, kept ones the song no longer plays too: the two versions placed by
    # their references at bars 2 and 3
    payload(tool(on_test_font, "set_structure", {"sections": [{"name": "A", "bars": 3}]}))
    later = [{"section": "A", "bar": 2, "instrument": "sound.twin@1"}, {"section": "A", "bar": 3, "instrument": "sound.twin@2"}]
    assert [c["instrument"] for c in payload(tool(on_test_font, "set_track", {"track": "Keys", "instrument_changes": later}))["instrument_changes"]] == ["sound.twin@1", "sound.twin@2"]
    for bars in (3, 1):
        if bars == 1:
            payload(tool(on_test_font, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
        written = payload(tool(on_test_font, "get_state", {"detail": "track", "track": "Keys"}))["instruments"]
        assert {ref: (written[ref]["program"], written[ref]["bank"]) for ref in ("sound.twin@1", "sound.twin@2")} == {"sound.twin@1": (1, 1), "sound.twin@2": (1, 2)}, bars


def test_a_sound_from_an_accented_path_with_a_punctuation_name_gets_an_id_the_library_takes(on_test_font) -> None:
    path = "piano/Axéb.sf2"  # a path's letters beyond ASCII; a preset name with no letter or digit at all
    use_soundfonts(on_test_font["ws"], {"Test.sf2": PRESETS, path: [("!!!", 48, 1)]})
    made = payload(tool(on_test_font, "create_track", {"track": "Keys", "instrument": {"program": 48, "bank": 1}, "soundfont": path}))
    assert (made["instrument"], made["soundfont"], made["instrument_name"]) == ("sound.piano_axeb.program_48_bank_1@1", path, "!!!")


def test_a_second_drum_track_gets_its_own_channel_as_a_drum_part(on_test_font) -> None:
    for name in ("Drums", "Perc"):
        payload(tool(on_test_font, "create_track", {"track": name, "instrument": "drums"}))
        payload(tool(on_test_font, "write_clips", {"track": name, "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 42, "duration": "8n"}]}]}))
    payload(tool(on_test_font, "set_track", {"track": "Perc", "instrument": "Brush"}))
    midi = exported(on_test_font)
    drums, perc = track(midi, 1), track(midi, 2)
    assert {m.channel for _, m in drums if m.type == "note_on"} == {9} and {m.channel for _, m in perc if m.type == "note_on"} == {0}
    assert [list(m.data) for _, m in perc if m.type == "sysex"] == [[0x41, 0x10, 0x42, 0x12, 0x40, 0x11, 0x15, 0x01, 0x19]]  # part 1 is a drum part
    assert [m.program for _, m in perc if m.type == "program_change"] == [40]


@pytest.fixture
def fonts(on_test_font):
    use_soundfonts(on_test_font["ws"], {"Test.sf2": PRESETS, "piano/Concert.sf2": OTHER})
    return on_test_font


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
    # kept with the soundfont it is played from: its path and the content it was chosen from
    played = {"soundfont": "piano/Concert.sf2", "sha256": hashlib.sha256(soundfont_file(OTHER)).hexdigest()}
    assert fonts["store"].state["library"]["sound.piano_concert.bright_grand"]["versions"]["1"]["body"] == {"program": 0, "bank": 1, "name": "Bright Grand", "soundfont": "piano/Concert.sf2", "general_midi": True, "resource": played}
    # a General MIDI name picks that soundfont's sound at the program; "drums" its drum kit
    assert payload(tool(fonts, "set_track", {"track": "Keys", "instrument": "Acoustic Grand Piano", "soundfont": "piano/Concert.sf2"}))["instrument_name"] == "Concert Grand"
    assert payload(tool(fonts, "create_track", {"track": "Drums", "instrument": "drums", "soundfont": "piano/Concert.sf2"}))["instrument_name"] == "Studio Kit"
    # the default soundfont named is the same as none
    assert payload(tool(fonts, "create_track", {"track": "EP", "instrument": "Mellow Grand Piano", "soundfont": "Test.sf2"}))["instrument"] == "sound.mellow_grand_piano@1"
    assert error(tool(fonts, "create_track", {"track": "X", "instrument": "Harp", "soundfont": "piano/Concert.sf2"}))["code"] == "BAD_INSTRUMENT"
    assert error(tool(fonts, "create_track", {"track": "X", "instrument": "Nothing", "soundfont": "piano/Concert.sf2"}))["hint"].startswith("get_sounds(soundfont=")
    assert error(tool(fonts, "create_track", {"track": "X", "instrument": "Flute", "soundfont": "gone.sf2"}))["code"] == "SOUNDFONT_MISSING"
    # a soundfont that is not there is what the call is told first, whatever the instrument
    assert error(tool(fonts, "create_track", {"track": "X", "instrument": "\u00b2", "soundfont": "gone.sf2"}))["code"] == "SOUNDFONT_MISSING"
    assert error(tool(fonts, "set_track", {"track": "Keys", "soundfont": "piano/Concert.sf2"}))["code"] == "BAD_ARGUMENT"
    changed = payload(tool(fonts, "set_track", {"track": "EP", "instrument_changes": [{"section": "A", "bar": 1, "beat": 3, "instrument": "Concert Grand", "soundfont": "piano/Concert.sf2"}]}))
    assert changed["instrument_changes"] == [{"section": "A", "bar": 1, "beat": 3, "instrument": "sound.piano_concert.concert_grand@1"}]
    bad = error(tool(fonts, "set_track", {"track": "EP", "instrument_changes": [{"section": "A", "bar": 1, "beat": 3, "instrument": "Flute", "soundfont": "gone.sf2"}]}))
    assert bad["where"] == "instrument_changes[0].soundfont"
    # the MIDI file names each instrument, with its soundfont when that is not the default one, and sends bank LSB 0
    for name in ("Keys", "EP"):
        payload(tool(fonts, "write_clips", {"track": name, "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}]}]}))
    midi = exported(fonts)
    names = {i: [m.name for _, m in track(midi, i) if m.type == "instrument_name"] for i in (1, 3)}
    assert names == {1: ["Concert Grand (piano/Concert.sf2)"], 3: ["Mellow Grand Piano", "Concert Grand (piano/Concert.sf2)"]}
    assert {value for i in (1, 3) for _, kind, value in picks(midi, i) if kind == "bank_lsb"} == {0}


def test_a_soundfont_is_served_as_it_is(on_test_font) -> None:
    from bandroom.soundfont import soundfont_bytes

    # the file's bytes, unchanged, with the hash of those bytes: every synthesizer reads the soundfont's own numbers
    assert soundfont_bytes(on_test_font["ws"], None) == ("Test.sf2", soundfont_file(PRESETS), hashlib.sha256(soundfont_file(PRESETS)).hexdigest())
    assert soundfont_bytes(on_test_font["ws"], "Test.sf2")[1] == (resources(on_test_font["ws"]) / "Test.sf2").read_bytes()


def test_without_a_default_soundfont_the_error_names_the_others(fonts, monkeypatch) -> None:
    from bandroom import host

    looks, read = [], host.engine_read
    monkeypatch.setattr(host, "engine_read", lambda reader, job: looks.append(reader) or read(reader, job))
    (resources(fonts["ws"]) / "Test.sf2").unlink()
    refused = error(tool(fonts, "get_sounds"))
    assert refused["code"] == "NO_SOUNDFONT" and "piano/Concert.sf2" in refused["hint"]
    refused = error(tool(fonts, "get_sounds", {"soundfont": "Test.sf2"}))
    assert refused["code"] == "SOUNDFONT_MISSING" and "piano/Concert.sf2" in refused["hint"]
    assert looks == ["soundfonts", "soundfonts"]  # one look at Resources/ for each request, its hint included


def test_an_unreadable_default_soundfont_names_the_others(fonts, capsys, monkeypatch) -> None:
    from bandroom import host
    from bandroom.cli import main

    (resources(fonts["ws"]) / "A_cut.sf2").write_bytes(b"RIFF")
    refused = error(tool(fonts, "get_sounds"))
    assert refused["code"] == "BAD_SOUNDFONT" and refused["where"] == "soundfont" and "piano/Concert.sf2" in refused["hint"]
    changed = error(tool(fonts, "create_track", {"track": "Keys", "instrument": 0, "soundfont": "A_cut.sf2"}))
    assert changed["code"] == "BAD_SOUNDFONT" and "piano/Concert.sf2" in changed["hint"]
    # a name only the default could give is refused for why the default cannot be read, not as a wrong name; what needs
    # nothing of it is decided as before, a General MIDI name by the number it stands for: no soundfont there says it is one
    assert error(tool(fonts, "create_track", {"track": "Keys", "instrument": "Mellow Grand Piano"}))["code"] == "BAD_SOUNDFONT"
    assert payload(tool(fonts, "create_track", {"track": "Keys", "instrument": "Flute"}))["instrument"] == "sound.program_73@1"
    monkeypatch.setattr(host, "cwd", lambda: str(fonts["ws"].root))  # run in the project folder
    finished(main(["doctor"]))
    told = capsys.readouterr().out
    assert "[warn] soundfont" in told and "whether the song plays is not checked here" in told  # only the default was looked at


def test_a_soundfont_that_is_a_link_is_not_read(fonts, tmp_path) -> None:
    """Soundfonts are read only from the project's Resources/ itself, following no link: a link at a soundfont's name,
    to a file outside the project or inside it, or at Resources/ itself, is listed or refused for that, the next
    soundfont is not taken as the default in its place, and nothing is downloaded through it."""
    from bandroom import soundfont

    ws, folder = fonts["ws"], resources(fonts["ws"])
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "Big.sf2").write_bytes(soundfont_file(OTHER))
    linked = folder / "A_linked.sf2"  # first by name: the default
    for target in (elsewhere / "Big.sf2", folder / "piano" / "Concert.sf2"):  # out of the project, then inside it
        linked.symlink_to(target)
        rows = {row["soundfont"]: row for row in soundfont_list(ws)}
        assert "is a link to another place" in rows["A_linked.sf2"]["error"] and rows["A_linked.sf2"]["default"]
        assert "error" not in rows["Test.sf2"]
        for asked in ({}, {"soundfont": "A_linked.sf2"}):
            refused = error(tool(fonts, "get_sounds", asked))
            assert refused["code"] == "BAD_SOUNDFONT" and "is a link to another place" in refused["message"]
        linked.unlink()
    moved = tmp_path / "moved"
    folder.rename(moved)
    folder.symlink_to(moved)
    held = sorted(p.name for p in moved.iterdir())
    assert error(tool(fonts, "get_sounds"))["code"] == "BAD_SOUNDFONT"
    assert finished(soundfont.install_default(ws)).failed.code == "SOUNDFONT_NOT_SAVED"
    assert finished(soundfont.download_if_missing(ws)).failed.code == "BAD_SOUNDFONT"
    assert sorted(p.name for p in moved.iterdir()) == held


def test_a_soundfont_bandroom_may_not_read_stops_only_what_needs_it(fonts) -> None:
    """A soundfont this computer does not let Bandroom look at (in a folder it may not search) or read is listed as one
    that cannot be read (BAD_SOUNDFONT), without the computer's own words; the song is played without it while nothing
    in it names it, and once a track plays from it, that track cannot be played (playing is refused until it is
    switched off) while what the song writes is still read and exported."""
    from bandroom.engine import performance

    ws, store = fonts["ws"], fonts["store"]
    concert = resources(fonts["ws"]) / "piano" / "Concert.sf2"
    payload(tool(fonts, "create_track", {"track": "Keys", "instrument": "Mellow Grand Piano"}))
    payload(tool(fonts, "write_clips", {"track": "Keys", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "1n"}]}]}))
    for named, locked, mode, kept in ((False, concert.parent, 0o400, 0o755), (True, concert, 0, 0o644)):
        if named:
            payload(tool(fonts, "set_track", {"track": "Keys", "instrument_changes": [{"section": "A", "bar": 1, "beat": 3, "instrument": "Concert Grand", "soundfont": "piano/Concert.sf2"}]}))
        locked.chmod(mode)  # the folder: its names are read, its entries cannot be looked at; the file: not opened
        try:
            rows = {row["soundfont"]: row for row in payload(tool(fonts, "get_sounds"))["soundfonts"]}
            assert "cannot be read" in rows["piano/Concert.sf2"]["error"] and "denied" not in rows["piano/Concert.sf2"]["error"].lower()
            assert "error" not in rows["Test.sf2"]
            if not named:
                assert [bank.soundfont for bank in performance(ws, store.state).banks] == ["Test.sf2"]
                continue
            played = performance(ws, store.state)
            lacking, = played.lacking
            assert (lacking["track"], lacking["code"]) == ("Keys", "BAD_SOUNDFONT") and "piano/Concert.sf2" in lacking["message"]
            assert [bank.soundfont for bank in played.banks] == ["Test.sf2"]
            # refused while a track with notes that need the sound is on; which notes do is the engine's to tell
            # (tests/waiting/engine.py), and until it has, any track that is on may have some
            keys_id = lacking["track_id"]
            needs = {(0, keys_id)}
            assert played.withheld((), frozenset()) is None and played.withheld((), needs).code == "BAD_SOUNDFONT" and played.withheld({keys_id}, needs) is None
            assert played.withheld(()).affected == [{**lacking, "needed_by": None}] and played.withheld({keys_id}) is None
            keys = payload(tool(fonts, "get_state", {"detail": "track", "track": "Keys"}))
            assert {i["soundfont"] for i in keys["instruments"].values()} == {None, "piano/Concert.sf2"}
            assert payload(tool(fonts, "export_midi"))["revision"] == store.latest_revision()
        finally:
            locked.chmod(kept)
    # a folder it may not even list is a row that says so, the others listed as ever; Resources/ itself not listed
    # refuses the list (never an empty one)
    for locked in (concert.parent, resources(fonts["ws"])):
        locked.chmod(0)
        try:
            if locked == resources(fonts["ws"]):
                with pytest.raises(BandroomError) as err:
                    soundfont_list(ws)
                assert err.value.code == "BAD_SOUNDFONT"
                continue
            rows = {row["soundfont"]: row for row in soundfont_list(ws)}
            assert "cannot be read" in rows["piano"]["error"] and "error" not in rows["Test.sf2"]
            assert error(tool(fonts, "get_sounds", {"soundfont": "piano/Concert.sf2"}))["code"] == "BAD_SOUNDFONT"
        finally:
            locked.chmod(0o755)


def test_a_default_soundfont_gone_during_a_write_refuses_what_needs_its_sounds(fonts, monkeypatch) -> None:
    import bandroom.soundfont as soundfont_module

    found, moved = resources(fonts["ws"]) / "Test.sf2", resources(fonts["ws"]).parent / "Test.sf2"
    looked = soundfont_module.soundfont_folder

    def seen_then_moved(ws):
        seen = looked(ws)
        if found.exists():
            found.rename(moved)  # the person moves the default away once the folder has been looked at
        return seen

    monkeypatch.setattr(soundfont_module, "soundfont_folder", seen_then_moved)
    refused = error(tool(fonts, "create_track", {"track": "Keys", "instrument": "Mellow Grand Piano"}))
    assert (refused["code"], refused["where"]) == ("SOUNDFONT_MISSING", "soundfont") and "'Test.sf2'" in refused["message"]
    assert "piano/Concert.sf2" in refused["hint"] and "Test.sf2" not in refused["hint"]  # not offered again: this request found it gone
    moved.rename(found)
    # what needs nothing of the default is decided without it: a General MIDI name, numbers as they are given
    assert payload(tool(fonts, "create_track", {"track": "Flute", "instrument": "Flute"}))["instrument"] == "sound.program_73@1"
    moved.rename(found)
    assert payload(tool(fonts, "create_track", {"track": "Pad", "instrument": {"program": 0, "bank": 8}}))["instrument"] == "sound.program_0_bank_8@1"
    moved.rename(found)
    assert payload(tool(fonts, "create_track", {"track": "Keys", "instrument": "Bright Grand", "soundfont": "piano/Concert.sf2"}))["soundfont"] == "piano/Concert.sf2"
    moved.rename(found)
    refused = error(tool(fonts, "set_track", {"track": "Flute", "instrument": "Mellow Grand Piano", "soundfont": "Test.sf2"}))
    assert (refused["code"], refused["where"]) == ("SOUNDFONT_MISSING", "soundfont")


def test_a_default_soundfont_found_changed_is_not_read_again_by_its_path(fonts, monkeypatch) -> None:
    import bandroom.soundfont as soundfont_module

    found = resources(fonts["ws"]) / "Test.sf2"
    replacement = soundfont_file([("Mellow Grand Piano", 0, 9)])  # the same name, at another bank
    read = soundfont_module._read_lists

    def read_then_replaced(path):
        lists = read(path)
        if str(path) == str(found) and found.read_bytes() != replacement:
            found.write_bytes(replacement)  # the person replaces the default once its list has been read
        return lists

    monkeypatch.setattr(soundfont_module, "_read_lists", read_then_replaced)
    before = fonts["store"].state
    revision, tracks, library = before["revision"], set(before["tracks"]), dict(before["library"])
    # the default named by its path is the file this request found changed: refused as found, not read again
    refused = error(tool(fonts, "create_track", {"track": "EP", "instrument": "Mellow Grand Piano", "soundfont": "Test.sf2"}))
    assert (refused["code"], refused["where"]) == ("SOUNDFONT_CHANGED", "soundfont") and "Test.sf2" in refused["message"]
    after = fonts["store"].state
    assert (after["revision"], set(after["tracks"]), after["library"]) == (revision, tracks, library)


def test_what_is_listed_can_be_chosen_and_a_track_whose_soundfont_is_gone_can_be_changed(fonts) -> None:
    folder = resources(fonts["ws"])
    (folder / "a\\b.sf2").write_bytes(soundfont_file(OTHER))  # a backslash is a character of a file name on macOS and Linux
    (folder / ".cache").mkdir()
    (folder / ".cache" / "Hidden.sf2").write_bytes(soundfont_file(OTHER))
    listed = [f["soundfont"] for f in payload(tool(fonts, "get_sounds"))["soundfonts"]]
    assert "a\\b.sf2" in listed and ".cache/Hidden.sf2" not in listed
    # a hidden folder is not looked into, at the top or further in, even one Bandroom may not list: nothing of it is
    # listed, not even as a failure
    (folder / "pack" / ".metadata").mkdir(parents=True)
    hidden_folders = (folder / ".cache", folder / "pack" / ".metadata")
    for hidden_folder in hidden_folders:
        hidden_folder.chmod(0)
    try:
        rows = payload(tool(fonts, "get_sounds"))["soundfonts"]
        assert [row["soundfont"] for row in rows if "error" in row or any(part.startswith(".") for part in row["soundfont"].split("/"))] == []
        assert "a\\b.sf2" in [row["soundfont"] for row in rows]
    finally:
        for hidden_folder in hidden_folders:
            hidden_folder.chmod(0o755)
    assert payload(tool(fonts, "create_track", {"track": "Odd", "instrument": "Bright Grand", "soundfont": "a\\b.sf2"}))["soundfont"] == "a\\b.sf2"
    # a hidden path is not a soundfont's: it is not listed, and a written instrument may not name it
    hidden = {"item_id": "sound.hidden", "kind": "instrument", "body": {"program": 0, "soundfont": ".cache/Hidden.sf2"}}
    from bandroom.core.rules import prepare

    with pytest.raises(BandroomError) as refused:
        prepare(fonts["store"].state, "human", "track_created", {"track": "H", "instrument": "sound.hidden@1", "style": "", "library": [hidden]})
    assert refused.value.where == "body.soundfont"
    # the file a track plays from goes away: the track can still be changed, through the same tools
    payload(tool(fonts, "create_track", {"track": "Keys", "instrument": "Bright Grand", "soundfont": "piano/Concert.sf2"}))
    (folder / "piano" / "Concert.sf2").unlink()
    payload(tool(fonts, "set_track", {"track": "Keys", "mix": {"volume": 90}}))
    assert payload(tool(fonts, "set_track", {"track": "Keys", "instrument": "Flute"}))["instrument"] == "gm.flute@1"
