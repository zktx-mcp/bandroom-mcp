"""Which soundfonts are General MIDI ones is the person's to say, for a file's content; names, starting mix and what the
studio's picker shows follow it, and a sound chosen before keeps what it was chosen as."""

from __future__ import annotations

import json
from typing import Any

import pytest

from bandroom.core.state import library_body

from .conftest import error, get, payload, resources, serving, soundfont_file, tool, use_soundfonts

ODD = [("Dusty Keys", 0, 0), ("Flute", 5, 0), ("Odd Reed", 73, 0), ("Room Kit", 0, 128)]  # its numbers are no General MIDI instruments
OWN_LEVELS = {"volume": 100, "pan": 64, "reverb": 40, "chorus": 0, "delay": 0}  # what the synthesizer starts a channel with


@pytest.fixture
def undecided(empty):
    """A project whose default soundfont is one nobody said anything of."""
    use_soundfonts(empty["ws"], {"Odd.sf2": ODD}, general_midi=False)
    return empty


def created(session, track: str, instrument: Any, **more: Any) -> dict[str, Any]:
    return payload(tool(session, "create_track", {"track": track, "instrument": instrument, **more}))


def listed(session) -> dict[str, Any]:
    return {row["soundfont"]: row["general_midi"] for row in payload(tool(session, "get_sounds"))["soundfonts"]}


def test_bandrooms_own_default_is_general_midi_by_its_content_and_no_other_is_until_the_person_says(empty) -> None:
    folder = resources(empty["ws"])
    (folder / "Another.sf2").write_bytes(soundfont_file(ODD))  # first by name: the default now
    (folder / "Default.sf3").rename(folder / "Zed.sf3")
    assert listed(empty) == {"Another.sf2": None, "Zed.sf3": True}
    assert payload(tool(empty, "set_soundfont", {"general_midi": True, "soundfont": "Another.sf2"}))["general_midi"] is True
    (folder / "Another.sf2").rename(folder / "Moved.sf2")
    assert listed(empty) == {"Moved.sf2": True, "Zed.sf3": True}  # wherever the file is put
    (folder / "Moved.sf2").write_bytes(soundfont_file(ODD[1:]))
    assert listed(empty)["Moved.sf2"] is None  # another content is another soundfont
    assert payload(tool(empty, "set_soundfont", {"general_midi": False, "soundfont": "Zed.sf3"}))["soundfont"] == "Zed.sf3"
    assert listed(empty)["Zed.sf3"] is False
    revision = empty["store"].latest_revision()
    assert error(tool(empty, "set_soundfont", {"general_midi": True, "soundfont": "None.sf2"}))["code"] == "SOUNDFONT_MISSING"
    assert error(tool(empty, "set_soundfont", {"general_midi": "yes"}))["code"] == "BAD_ARGUMENT"
    assert empty["store"].latest_revision() == revision  # it is the project's, no change of the song


def test_in_an_undecided_soundfont_numbers_and_names_are_its_own_sounds(undecided) -> None:
    told = payload(tool(undecided, "get_sounds"))
    # what it has is found without knowing a name or a number of it, and each one told is chosen by its own name
    assert told["sounds"] == [{"name": name, "program": program, "bank": 0} for name, program, _ in ODD[:3]]
    assert told["drum_kits"] == [{"name": "Room Kit", "program": 0}]
    for sound in told["sounds"]:
        assert created(undecided, f"Own {sound['program']}", sound["name"])["instrument_name"] == sound["name"]
    assert payload(tool(undecided, "get_sounds", {"program": 73}))["sounds"] == [{"name": "Odd Reed", "program": 73, "bank": 0}]
    reed = created(undecided, "Reed", 73)
    assert (reed["instrument"], reed["instrument_name"], reed["mix"]) == ("sound.odd_reed@1", "Odd Reed", OWN_LEVELS)
    flute = created(undecided, "Flute", "Flute")  # a preset of that name, at a number that is none of General MIDI's flutes
    assert flute["instrument"] == "sound.flute@1" and library_body(undecided["store"].state, "sound.flute@1")["program"] == 5
    assert created(undecided, "Kit", "drums")["instrument_name"] == "Room Kit"
    refused = error(tool(undecided, "create_track", {"track": "Bow", "instrument": "Violin"}))
    assert refused["code"] == "BAD_INSTRUMENT" and "set_soundfont" in refused["hint"]
    # a number it has no sound at stands as given, for a synthesizer that has one there, and says no more than the number
    assert created(undecided, "Bow", 40)["instrument"] == "sound.program_40@1"


def test_what_the_person_says_is_for_the_choices_after_it(undecided) -> None:
    before = created(undecided, "Reed", 73)
    payload(tool(undecided, "set_soundfont", {"general_midi": True}))
    assert payload(tool(undecided, "get_state", {"detail": "track", "track": "Reed"}))["mix"] == before["mix"] == OWN_LEVELS
    chosen = created(undecided, "Air", "Flute")  # General MIDI's name now, before the preset's
    assert (chosen["instrument"], chosen["mix"]["volume"], chosen["mix"]["reverb"]) == ("gm.flute@1", 96, 55)
    again = payload(tool(undecided, "set_track", {"track": "Reed", "instrument": 73}))  # the same sound, chosen again
    assert (again["instrument"], again["mix"]) == ("gm.flute@1", chosen["mix"])
    payload(tool(undecided, "set_soundfont", {"general_midi": False}))
    held = payload(tool(undecided, "get_state", {"detail": "track", "track": "Air"}))
    assert (held["instrument_name"], held["preset"], held["mix"]) == ("Flute", "Odd Reed", chosen["mix"])  # the file's own name stays with General MIDI's
    assert library_body(undecided["store"].state, held["instrument"])["general_midi"] is True
    assert created(undecided, "Late", 73)["instrument"] == "sound.odd_reed@1"


def test_a_tracks_own_levels_stand_over_either_start(undecided) -> None:
    assert created(undecided, "Reed", 73, mix={"pan": 20, "chorus": 9})["mix"] == {**OWN_LEVELS, "pan": 20, "chorus": 9}


def test_the_picker_groups_by_family_only_in_a_general_midi_soundfont(undecided) -> None:
    with serving(undecided["ws"], undecided["store"]) as studio:
        def offered() -> dict[str, Any]:
            return json.loads(get(studio, "/api/sounds?soundfont=Odd.sf2")[1])

        told = offered()
        assert told["general_midi"] is None
        assert [(sound["name"], sound["group"]) for sound in told["sounds"]] == [("Dusty Keys", "Sounds"), ("Flute", "Sounds"), ("Odd Reed", "Sounds"), ("Room Kit", "Drum kits")]
        payload(tool(undecided, "set_soundfont", {"general_midi": True}))
        said = offered()
        assert said["general_midi"] is True and [sound["name"] for sound in said["sounds"]] == [sound["name"] for sound in told["sounds"]]  # its own names still
        groups = {sound["name"]: sound["group"] for sound in said["sounds"]}
        assert groups["Room Kit"] == "Drum kits" and "Sounds" not in groups.values() and groups["Dusty Keys"] == groups["Flute"] != groups["Odd Reed"]


def test_keys_are_asked_for_with_the_sounds_they_are_of(undecided) -> None:
    refused = error(tool(undecided, "get_sounds", {"keys": True}))
    assert (refused["code"], refused["where"]) == ("BAD_ARGUMENT", "keys")
