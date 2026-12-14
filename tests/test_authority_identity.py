"""Studio pointers held by the stored id."""

from __future__ import annotations

import json

from .authority_support import ask, install, request, start, studio, studio_midi, tag_request, track_ref, track_row, write


def select(session, row, bar=1):
    body = {"selection": {"tracks": [track_ref(row)], "from_bar": bar, "to_bar": bar}}
    return studio(session, "selection", body)["selection"]


def test_selection_follows_the_renamed_track_when_its_name_is_reused(song):
    install(song)
    original = track_row(studio(song), "Piano")
    select(song, original)
    ask(song, "set_track", track="Piano", new_name="Keys")
    ask(song, "create_track", track="Piano", instrument="Flute")
    for view in (ask(song, "get_selection"), studio(song, "selection")):
        assert view["selection"]["tracks"] == ["Keys"]
        assert view["selection"]["labels"] == ["Keys@1"]
    now = studio(song)
    assert original["id"] == track_row(now, "Keys")["id"] != track_row(now, "Piano")["id"]


def test_identical_playback_bytes_do_not_transfer_selection_or_a_pending_lock(empty):
    install(empty)
    start(empty)

    def make_lead():
        ask(empty, "create_track", track="Lead", instrument=73)
        write(empty)
        return studio_midi(empty)

    before = make_lead()
    row = track_row(studio(empty))
    select(empty, row)
    lock = {"track": track_ref(row), "owner": "human"}
    ask(empty, "delete_track", track="Lead")
    assert make_lead() == before
    current = ask(empty, "get_selection")["selection"]
    status, data, _ = request(empty, "track", lock)
    assert current is None or not current.get("tracks"), current
    assert status == 400 and json.loads(data)["error"]["code"] == "TRACK_MISSING"
    assert track_row(studio(empty))["owner"] == "ai.main"


def test_a_pending_memo_edit_stays_on_the_original_tag(song):
    install(song)
    ask(song, "create_tag", tag="hook", text="old")
    original, = studio(song)["tags"]
    pending = tag_request(original, text="edited", memo=1)
    ask(song, "set_tag", tag="hook", new_name="chorus")
    ask(song, "create_tag", tag="hook", text="other")
    studio(song, "memos/write", pending)
    tags = {row["tag"]: row for row in ask(song, "get_tags")["tags"]}
    assert tags["hook"]["memos"][0]["text"] == "other"
    assert tags["chorus"]["memos"][0]["text"] == "edited"
    assert tags["chorus"]["created_at_revision"] == original["created_at_revision"]


def test_the_studio_gets_the_authors_that_match_visible_memos(song):
    install(song)
    tag = ask(song, "create_tag", tag="solo", text="lift here")
    studio(song, "memos/write", tag_request(tag, text="softer"))
    first, = studio(song)["tags"]
    assert [t["tag"] for t in ask(song, "get_tags", author="human")["tags"]] == ["solo"]
    studio(song, "memos/delete", tag_request(tag, memo=2))
    later, = studio(song)["tags"]
    assert not ask(song, "get_tags", author="human")["tags"]
    assert set(first.get("authors", [])) == {"ai.main", "human"}
    assert set(later.get("authors", [])) == {"ai.main"}


def test_written_overlap_is_not_reported_as_sounding_notes(song):
    install(song)
    write(song, "Piano", notes=[{"position": "2:3:0", "pitch": 60, "duration": "1n"}])
    ask(song, "set_track", track="Piano", mode_messages=[{"bar": 2, "beat": 4, "message": "all_sound_off"}])
    select(song, track_row(studio(song), "Piano"), bar=3)
    selection = ask(song, "get_selection")["selection"]
    assert selection["tracks"] == ["Piano"]
    assert not selection.get("ringing_in"), selection
