"""Tracks, sections and tags are called by name as a person or an agent types it: a name is kept as given, and a call
finds it by comparing names in Unicode NFC without white space at either end."""

from __future__ import annotations

import unicodedata

from .conftest import error, multibyte, payload, tool

COMPOSED = "Caf\u00e9"  # the accented letter as one character
DECOMPOSED = "Cafe\u0301"  # a letter and a combining accent, as some systems and programs give it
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


def test_a_tag_is_called_by_its_name_typed_another_way(empty) -> None:
    whole = multibyte("**")
    apart = unicodedata.normalize("NFD", whole)  # the syllables as their letters, as names may come from macOS
    assert apart != whole
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    made = payload(tool(empty, "create_tag", {"tag": apart, "text": "a lasting direction"}))
    assert made["tag"] == apart  # kept as given
    assert [t["tag"] for t in payload(tool(empty, "get_tags", {"tag": f" {whole} "}))["tags"]] == [apart]
    written = payload(tool(empty, "write_memo", {"tag": whole, "text": f"see #{whole} and #{apart}"}))
    assert written["tag"] == apart and empty["store"].events()[-1].payload["tag"] == apart  # answered and recorded by its name
    # A memo may name the tag either way: the mention says which tag, and how the memo spelled it when otherwise.
    assert written["memos"][1]["mentions"] == [{"tag": apart, "at": [4], "written_as": whole}, {"tag": apart, "at": [12]}]
    for change in ("delete_memo", "restore_memo"):  # every call on the tag answers by its name
        assert payload(tool(empty, change, {"tag": f"{whole}\u3000", "memo": 1}))["tag"] == apart
    moved = payload(tool(empty, "set_tag", {"tag": whole, "from_bar": 2}))
    assert (moved["tag"], moved["location"]["bars"]) == (apart, "2")

    # No second tag may be called by that name, deleted or not; the tag itself may take it in another form.
    refused = error(tool(empty, "create_tag", {"tag": whole, "text": "another"}))
    assert refused["code"] == "TAG_EXISTS" and "white space at either end" in refused["hint"]
    payload(tool(empty, "create_tag", {"tag": "other", "text": f"after #{apart}"}))
    assert error(tool(empty, "set_tag", {"tag": "other", "new_name": whole}))["code"] == "TAG_EXISTS"
    assert payload(tool(empty, "set_tag", {"tag": f"{whole} ", "new_name": whole}))["tag"] == whole
    payload(tool(empty, "delete_tag", {"tag": apart}))
    assert error(tool(empty, "create_tag", {"tag": whole, "text": "again"}))["code"] == "TAG_EXISTS"
    again = error(tool(empty, "create_tag", {"tag": apart, "text": "again"}))
    assert again["code"] == "TAG_EXISTS" and "white space at either end" in again["hint"] and "restore_tag" in again["hint"]
    other = payload(tool(empty, "get_tags", {"tag": "other"}))["tags"][0]
    assert other["memos"][0]["mentions"] == [{"tag": whole, "at": [6], "written_as": apart, "deleted": True}]  # by the name it has now
    assert payload(tool(empty, "restore_tag", {"tag": apart}))["tag"] == whole


def test_a_tag_name_keeps_letters_written_with_combining_marks(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    payload(tool(empty, "create_track", {"track": f"{DECOMPOSED} Bar", "instrument": "Flute"}))
    named = payload(tool(empty, "create_tag", {"tag": DECOMPOSED, "text": "a tag name may hold the accent as it came"}))
    assert named["tag"] == DECOMPOSED
    assert error(tool(empty, "create_tag", {"tag": "\u0301e", "text": "a mark goes after a letter"}))["code"] == "BAD_TAG"
    # A name made from a track holds the same: a mark with no letter before it, like a variation selector after a
    # symbol, is no part of it.
    for track, made in (("\u0301e", "_e_A"), ("\u2b50\ufe0f Pad", "_Pad_A")):
        payload(tool(empty, "create_track", {"track": track, "instrument": "Flute"}))
        assert payload(tool(empty, "create_tag", {"tracks": [track], "from_bar": 1, "text": "here"}))["tag"] == made
    # A name made from the track keeps its letters whole, and is numbered past a tag of that name in any spelling.
    payload(tool(empty, "create_tag", {"tag": f"{COMPOSED}_Bar_A", "text": "spelled with the accent as one letter"}))
    auto = payload(tool(empty, "create_tag", {"tracks": [f"{COMPOSED} Bar"], "from_bar": 1, "text": "lighter here"}))
    assert auto["tag"] == f"{DECOMPOSED}_Bar_A_2"
    memo = payload(tool(empty, "write_memo", {"tag": auto["tag"], "text": f"as #{DECOMPOSED} says"}))
    assert memo["memos"][1]["mentions"] == [{"tag": DECOMPOSED, "at": [3]}]
