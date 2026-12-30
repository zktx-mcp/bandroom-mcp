"""Changing, renaming, locking and deleting tracks: from the MCP tools and from the studio, through one core function each.
The studio's song is read without an engine run (``conftest.engine_not_run``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bandroom.core.events import EventStore
from bandroom.core.gm import gm_item_id
from bandroom.core.tracks import set_track
from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes
from bandroom.midi.read import read_midi
from bandroom.soundfont import request_sounds
from bandroom.studio.server import Studio

from .conftest import build_song, error, get, payload, post, tool
from .midi_view import programs

pytestmark = pytest.mark.usefixtures("engine_not_run")


def test_program_by_number_or_name(store: EventStore) -> None:
    build_song(store)
    flute, guitar = "gm.flute", "gm.acoustic_guitar_nylon"
    for given, item_id in ((73, flute), ("Acoustic Guitar (nylon)", guitar), ("flute", flute), ("acoustic guitar nylon", guitar), ("Flute", flute), (24, guitar), ("73", flute)):
        assert set_track(store, "ai.main", "Piano", instrument=given, sounds=request_sounds(store.ws))["instrument"] == f"{item_id}@1"
    assert gm_item_id(73) == flute and gm_item_id(4) == "gm.electric_piano_1"


def test_changing_the_instrument_keeps_the_notes(store: EventStore) -> None:
    build_song(store)
    before = {k: v for k, v in store.state["clips"]["Piano"].items()}
    sounds = request_sounds(store.ws)
    result = set_track(store, "ai.main", "Piano", instrument="Electric Piano 1", sounds=sounds)
    assert result["instrument"] == "gm.electric_piano_1@1" and result["instrument_name"] == "Electric Piano 1"
    assert store.state["clips"]["Piano"] == before
    assert programs(read_midi(export_bytes(store.state).data))[0] == 4
    # Picking it again reuses the library entry instead of adding a new version.
    set_track(store, "human", "Piano", instrument=0, sounds=sounds)
    set_track(store, "human", "Piano", instrument=4, sounds=sounds)
    assert list(store.state["library"]["gm.electric_piano_1"]["versions"]) == ["1"]


def test_refused_changes_leave_nothing_behind(store: EventStore) -> None:
    build_song(store)
    revision, library = store.latest_revision(), list(store.state["library"])
    for kwargs, code in (
        ({"track": "Drums", "instrument": "Flute"}, "BAD_INSTRUMENT"),  # drum tracks stay drum kits
        ({"track": "Bass", "instrument": "Flute"}, "TRACK_MISSING"),
        ({"track": "Piano", "instrument": "Theremin"}, "BAD_INSTRUMENT"),
    ):
        with pytest.raises(BandroomError) as err:
            set_track(store, "human", **kwargs)
        assert err.value.code == code
    assert store.latest_revision() == revision and list(store.state["library"]) == library
    set_track(store, "human", "Piano", style="sparse, low")
    with pytest.raises(BandroomError) as err:
        set_track(store, "human", "Piano", style="sparse, low")
    assert err.value.code == "NO_CHANGE"


def test_a_player_ai_may_not_change_a_track(store: EventStore) -> None:
    build_song(store)
    store.append("human", "library_added", {"item_id": "ai.second", "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    library = list(store.state["library"])
    with pytest.raises(BandroomError) as err:
        set_track(store, "ai.second", "Piano", instrument="Flute")
    assert err.value.code == "NOT_MAIN"
    assert list(store.state["library"]) == library


def test_ai_changes_an_instrument_through_the_tool(song) -> None:
    result = payload(tool(song, "set_track", {"track": "Piano", "instrument": "Clarinet"}))
    assert result["instrument_name"] == "Clarinet"
    assert error(tool(song, "set_track", {"track": "Drums", "instrument": "Clarinet"}))["code"] == "BAD_INSTRUMENT"


def row_id(studio: Studio, name: str) -> int:
    """The id the studio holds a track by: the one on its row in the song the page reads."""
    return next(row["id"] for row in json.loads(get(studio, "/api/song")[1])["tracks"] if row["track"] == name)


def test_studio_changes_an_instrument_as_the_person(studio: Studio, project) -> None:
    status, body = post(studio, "/api/track", {"track": row_id(studio, "Piano"), "instrument": 40})
    assert status == 200 and body["instrument_name"] == "Violin"
    last = studio.store.events()[-1]  # as the log records it
    assert (last.author, last.type) == ("human", "track_updated") and last.payload["library"][0]["item_id"] == "gm.violin"
    # The song's MIDI has the change, and the studio wrote no file for it.
    assert programs(read_midi(export_bytes(studio.store.state).data))[0] == 40
    assert not Path(str(project.workspace.exports_dir / "song.mid")).exists()
    # An instrument is a name, a number or numbers, as the tools take it.
    status, body = post(studio, "/api/track", {"track": row_id(studio, "Piano"), "instrument": ["Flute"]})
    assert status == 400 and (body["error"]["code"], body["error"]["where"]) == ("BAD_INSTRUMENT", "instrument")


def test_the_person_locks_a_track_of_any_name_length(studio: Studio) -> None:
    long_name = "Imported_" + "Strings" * 1000  # names have no length limit, so the studio takes them whole
    set_track(studio.store, "human", "Piano", new_name=long_name)
    status, body = post(studio, "/api/track", {"track": row_id(studio, long_name), "owner": "human"})
    assert status == 200 and (body["track"], body["owner"]) == (long_name, "human")


def test_ai_renames_and_deletes_tracks(song) -> None:
    renamed = payload(tool(song, "set_track", {"track": "Piano", "new_name": "Keys"}))
    assert renamed["track"] == "Keys"
    summary = payload(tool(song, "get_state"))
    assert [t["track"] for t in summary["tracks"]] == ["Keys", "Drums"]  # same place in the order
    assert payload(tool(song, "get_state", {"detail": "clip", "section": "A", "track": "Keys"}))["clip"] is not None
    assert error(tool(song, "set_track", {"track": "Keys", "new_name": "Drums"}))["code"] == "TRACK_EXISTS"
    assert error(tool(song, "set_track", {"track": "Keys", "new_name": ""}))["code"] == "BAD_TRACK"
    deleted = payload(tool(song, "delete_track", {"track": "Drums"}))
    assert deleted["deleted"] == "Drums" and deleted["tracks"] == ["Keys"]
    assert "Drums" not in song["store"].state["clips"]


def test_a_track_the_person_locked_refuses_the_ai_until_unlocked(song) -> None:
    store = song["store"]
    set_track(store, "human", "Piano", owner="human")
    for name, args in (("set_track", {"track": "Piano", "style": "soft"}), ("delete_track", {"track": "Piano"}),
                       ("write_clips", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": []}]})):
        assert error(tool(song, name, args))["code"] == "NOT_OWNER", name
    assert error(tool(song, "set_track", {"track": "Piano", "owner": "ai.main"}))["code"] == "UNKNOWN_ARGUMENT"  # the AI cannot unlock
    with pytest.raises(BandroomError) as err:
        set_track(store, "ai.main", "Piano", owner="ai.main")
    assert err.value.code == "NOT_OWNER"  # the lock comes first
    set_track(store, "human", "Piano", owner="ai.main")
    assert payload(tool(song, "set_track", {"track": "Piano", "style": "soft"}))["style"] == "soft"
    with pytest.raises(BandroomError) as err:
        set_track(store, "ai.main", "Piano", owner="human")
    assert err.value.code == "FORBIDDEN"  # only the person locks, even a track the AI owns


def test_the_studio_locks_and_unlocks_a_track(studio: Studio, project) -> None:
    piano = row_id(studio, "Piano")
    status, body = post(studio, "/api/track", {"track": piano, "owner": "human"})
    assert status == 200 and body["owner"] == "human"
    status, body = post(studio, "/api/track", {"track": piano, "owner": "ai.main"})
    assert status == 200 and body["owner"] == "ai.main"
