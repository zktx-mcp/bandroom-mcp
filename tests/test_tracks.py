"""Changing, renaming, locking and deleting tracks: from the MCP tools and from the studio, through one core function each."""

from __future__ import annotations

import http.client
import json
import os

import mido
import pytest

from bandroom.core.events import EventStore
from bandroom.core.gm import gm_item_id
from bandroom.core.tracks import resolve_program, set_track
from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes
from bandroom.studio.server import StudioServer
from tests.conftest import build_song

from .test_server import error, payload, song, tool  # noqa: F401
from .test_studio import studio  # noqa: F401


def test_program_by_number_or_name() -> None:
    assert resolve_program(73) == resolve_program("flute") == resolve_program("Flute") == resolve_program("73") == 73
    assert resolve_program("Acoustic Guitar (nylon)") == resolve_program("acoustic guitar nylon") == 24
    with pytest.raises(BandroomError) as err:
        resolve_program("Theremin")
    assert err.value.code == "BAD_INSTRUMENT"
    assert gm_item_id(73) == "gm.flute" and gm_item_id(4) == "gm.electric_piano_1"


def test_changing_the_instrument_keeps_the_notes(store: EventStore) -> None:
    build_song(store)
    before = {k: v for k, v in store.state["clips"]["Piano"].items()}
    result = set_track(store, "ai.main", "Piano", instrument="Electric Piano 1")
    assert result["instrument"] == "gm.electric_piano_1@1" and result["instrument_name"] == "Electric Piano 1"
    assert store.state["clips"]["Piano"] == before
    programs = [m.program for t in mido.MidiFile(file=__import__("io").BytesIO(export_bytes(store.state).data)).tracks for m in t if m.type == "program_change"]
    assert programs[0] == 4
    # Picking it again reuses the library entry instead of adding a new version.
    set_track(store, "human", "Piano", instrument=0)
    set_track(store, "human", "Piano", instrument=4)
    assert list(store.state["library"]["gm.electric_piano_1"]["versions"]) == ["1"]


def test_refused_changes_leave_nothing_behind(store: EventStore) -> None:
    build_song(store)
    revision = store.latest_revision()
    for kwargs, code in (
        ({"track": "Drums", "instrument": "Flute"}, "BAD_INSTRUMENT"),  # drum tracks stay drum kits
        ({"track": "Bass", "instrument": "Flute"}, "TRACK_MISSING"),
        ({"track": "Piano", "instrument": "Theremin"}, "BAD_INSTRUMENT"),
    ):
        with pytest.raises(BandroomError) as err:
            set_track(store, "human", **kwargs)
        assert err.value.code == code
    assert store.latest_revision() == revision and "gm.flute" not in store.state["library"]
    set_track(store, "human", "Piano", style="sparse, low")
    with pytest.raises(BandroomError) as err:
        set_track(store, "human", "Piano", style="sparse, low")
    assert err.value.code == "NO_CHANGE"


def test_a_player_ai_may_not_change_a_track(store: EventStore) -> None:
    build_song(store)
    store.append("human", "library_added", {"item_id": "ai.second", "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    with pytest.raises(BandroomError) as err:
        set_track(store, "ai.second", "Piano", instrument="Flute")
    assert err.value.code == "NOT_MAIN"
    assert "gm.flute" not in store.state["library"]


def test_ai_changes_an_instrument_through_the_tool(song) -> None:  # noqa: F811
    result = payload(tool(song, "set_track", {"track": "Piano", "instrument": "Clarinet"}))
    assert result["instrument_name"] == "Clarinet"
    assert error(tool(song, "set_track", {"track": "Drums", "instrument": "Clarinet"}))["code"] == "BAD_INSTRUMENT"


def test_studio_changes_an_instrument_as_the_person(studio: StudioServer, project) -> None:  # noqa: F811
    conn = http.client.HTTPConnection("127.0.0.1", studio.server_port, timeout=5)
    conn.request("POST", "/api/track", body=json.dumps({"track": "Piano", "instrument": 40}), headers={"Content-Type": "application/json"})
    res = conn.getresponse()
    body = json.loads(res.read())
    conn.close()
    assert res.status == 200 and body["instrument_name"] == "Violin"
    author, type_, payload = studio.store.conn.execute("SELECT author, type, payload FROM events ORDER BY revision DESC LIMIT 1").fetchone()
    assert (author, type_) == ("human", "track_updated") and json.loads(payload)["library"][0]["item_id"] == "gm.violin"
    # common.mid follows the change.
    assert os.path.getsize(project.workspace.common_mid) > 0
    programs = [m.program for t in mido.MidiFile(project.workspace.common_mid).tracks for m in t if m.type == "program_change"]
    assert programs[0] == 40


def test_ai_renames_and_deletes_tracks_and_a_revert_brings_them_back(song) -> None:  # noqa: F811
    renamed = payload(tool(song, "set_track", {"track": "Piano", "new_name": "Keys"}))
    assert renamed["track"] == "Keys"
    summary = payload(tool(song, "get_state"))
    assert [t["track"] for t in summary["tracks"]] == ["Keys", "Drums"]  # same place in the order
    assert payload(tool(song, "get_state", {"detail": "clip", "section": "A", "track": "Keys"}))["clip"] is not None
    assert error(tool(song, "set_track", {"track": "Keys", "new_name": "Drums"}))["code"] == "TRACK_EXISTS"
    assert error(tool(song, "set_track", {"track": "Keys", "new_name": "2nd"}))["code"] == "BAD_TRACK"
    deleted = payload(tool(song, "delete_track", {"track": "Drums"}))
    assert deleted["deleted"] == "Drums" and deleted["tracks"] == ["Keys"]
    assert "Drums" not in song["store"].state["clips"]
    payload(tool(song, "revert"))
    assert [t["track"] for t in payload(tool(song, "get_state"))["tracks"]] == ["Keys", "Drums"]


def test_a_track_the_person_locked_refuses_the_ai_until_unlocked(song) -> None:  # noqa: F811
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


def test_the_studio_locks_and_unlocks_a_track(studio: StudioServer, project) -> None:  # noqa: F811
    status, body = post_track(studio, {"track": "Piano", "owner": "human"})
    assert status == 200 and body["owner"] == "human"
    status, body = post_track(studio, {"track": "Piano", "owner": "ai.main"})
    assert status == 200 and body["owner"] == "ai.main"


def post_track(studio: StudioServer, body: dict):
    conn = http.client.HTTPConnection("127.0.0.1", studio.server_port, timeout=5)
    conn.request("POST", "/api/track", body=json.dumps(body), headers={"Content-Type": "application/json"})
    res = conn.getresponse()
    out = json.loads(res.read())
    conn.close()
    return res.status, out
