"""Tracks and sections are called by name as a person or an agent types it: a name is kept as given, and a call finds
it by comparing names in Unicode NFC without white space at either end."""

from __future__ import annotations

from .conftest import error, payload, tool

COMPOSED = "Café"  # the accented letter as one character
DECOMPOSED = "Café"  # a letter and a combining accent, as some systems and programs give it
NOTE = {"position": "1:1:0", "pitch": "C5", "duration": "4n"}


def test_a_track_is_called_by_its_name_typed_another_way(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    payload(tool(empty, "create_track", {"track": DECOMPOSED, "instrument": "Flute"}))
    assert list(empty["store"].state["tracks"]) == [DECOMPOSED]  # kept as given
    written = payload(tool(empty, "write_clips", {"track": f" {COMPOSED} ", "clips": [{"section": " A", "kind": "notes", "notes": [NOTE]}]}))
    assert (written["track"], written["written"][0]["section"]) == (DECOMPOSED, "A")  # answered by the names the song keeps
    assert empty["store"].state["clips"][DECOMPOSED]["A"]["clip"]["section"] == "A"  # and recorded by them
    clip = payload(tool(empty, "get_state", {"detail": "clip", "track": COMPOSED, "section": "A "}))
    assert (clip["track"], clip["section"], clip["clip"]["notes"]) == (DECOMPOSED, "A", [NOTE])
    assert payload(tool(empty, "set_track", {"track": COMPOSED, "style": "airy"}))["track"] == DECOMPOSED
    tagged = payload(tool(empty, "create_tag", {"tracks": [COMPOSED], "from_bar": 1, "to_bar": 1, "text": "lighter here"}))
    assert tagged["location"]["labels"] == [f"{DECOMPOSED}@1"]
    assert [t["tag"] for t in payload(tool(empty, "get_tags", {"track": f"{COMPOSED} "}))["tags"]] == [tagged["tag"]]

    # No second track may be called by that name; the track itself may take it in another form, kept as given.
    refused = error(tool(empty, "create_track", {"track": f"{COMPOSED} ", "instrument": "Oboe"}))
    assert refused["code"] == "TRACK_EXISTS" and repr(DECOMPOSED) in refused["message"] and "white space at either end" in refused["hint"]
    payload(tool(empty, "create_track", {"track": "Oboe", "instrument": "Oboe"}))
    assert error(tool(empty, "set_track", {"track": "Oboe", "new_name": COMPOSED}))["code"] == "TRACK_EXISTS"
    assert payload(tool(empty, "set_track", {"track": DECOMPOSED, "new_name": COMPOSED}))["track"] == COMPOSED
    assert sorted(empty["store"].state["tracks"]) == sorted([COMPOSED, "Oboe"])
    # White space is what Unicode calls white space: an ideographic space is, an information separator is not.
    assert error(tool(empty, "create_track", {"track": "Oboe\u3000", "instrument": "Oboe"}))["code"] == "TRACK_EXISTS"
    assert payload(tool(empty, "create_track", {"track": "Oboe\x1f", "instrument": "Oboe"}))["track"] == "Oboe\x1f"
    assert payload(tool(empty, "delete_track", {"track": " Oboe"}))["deleted"] == "Oboe"


def test_a_section_is_called_by_its_name_typed_another_way(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": DECOMPOSED, "bars": 2}, {"name": "B", "bars": 1}], "chords": {f"{COMPOSED} ": "C | G"}}))
    payload(tool(empty, "create_track", {"track": "Flute", "instrument": "Flute"}))
    payload(tool(empty, "write_clips", {"track": "Flute", "clips": [{"section": COMPOSED, "kind": "notes", "notes": [NOTE]}]}))

    # The list of sections calls a section the song has: it keeps its name, its clips and its chords. A new name
    # typed two ways in one list is one section, by the name it is first given. copy_of finds its source the same way.
    sections = [
        {"name": f"{COMPOSED} ", "bars": 2},
        {"name": "Bridge ", "bars": 1},
        {"name": "Bridge", "bars": 1},
        {"name": COMPOSED, "bars": 2},
        {"name": "Coda", "bars": 2, "copy_of": f" {COMPOSED}"},
    ]
    made = payload(tool(empty, "set_structure", {"sections": sections}))
    assert [s["name"] for s in made["sections"]] == [DECOMPOSED, "Bridge ", "Bridge ", DECOMPOSED, "Coda"]
    kept = payload(tool(empty, "get_state", {"detail": "section", "section": COMPOSED}))
    assert (kept["section"], kept["start_bars"], kept["chords"], kept["clips"]["Flute"]["notes"]) == (DECOMPOSED, [1, 5], "C | G", 1)
    copied = payload(tool(empty, "get_state", {"detail": "section", "section": "Coda"}))
    assert (copied["chords"], copied["clips"]["Flute"]["notes"]) == ("C | G", 1)

    now = [*sections[:4], {"name": "Coda", "bars": 2}]
    twice = error(tool(empty, "set_structure", {"sections": now, "chords": {"Bridge": "F", "Bridge ": "G"}}))
    assert (twice["code"], twice["where"]) == ("BAD_SECTION", "chords.Bridge ") and "twice" in twice["message"]
    for taken in ("Bridge ", "Bridge"):  # a copy of another section may not take a name the song has, in any spelling
        exists = error(tool(empty, "set_structure", {"sections": [{"name": taken, "bars": 1, "copy_of": "Coda"}, *now[2:]]}))
        assert exists["code"] == "BAD_SECTION" and "'Bridge ' already exists" in exists["message"]

    # A copy spelled another way takes the place of the section it matches: so a section's name is respelled.
    respelled = [{"name": COMPOSED, "bars": 2, "copy_of": DECOMPOSED} if s["name"].strip() == COMPOSED else s for s in now]
    made = payload(tool(empty, "set_structure", {"sections": respelled}))
    assert [s["name"] for s in made["sections"]] == [COMPOSED, "Bridge ", "Bridge ", COMPOSED, "Coda"]
    moved = payload(tool(empty, "get_state", {"detail": "section", "section": DECOMPOSED}))
    assert (moved["section"], moved["chords"], moved["clips"]["Flute"]["notes"]) == (COMPOSED, "C | G", 1)
