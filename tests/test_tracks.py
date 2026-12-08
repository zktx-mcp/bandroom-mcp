"""Changing a track's instrument: from the MCP tool and from the track screen, through one core function."""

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


def test_screen_changes_an_instrument_as_the_person(studio: StudioServer, project) -> None:  # noqa: F811
    conn = http.client.HTTPConnection("127.0.0.1", studio.server_port, timeout=5)
    conn.request("POST", "/api/track", body=json.dumps({"track": "Piano", "instrument": 40}), headers={"Content-Type": "application/json"})
    res = conn.getresponse()
    body = json.loads(res.read())
    conn.close()
    assert res.status == 200 and body["instrument_name"] == "Violin"
    events = [tuple(r) for r in studio.store.conn.execute("SELECT author, type FROM events ORDER BY revision DESC LIMIT 2")]
    assert events == [("human", "track_updated"), ("human", "library_added")]
    # common.mid follows the change.
    assert os.path.getsize(project.workspace.common_mid) > 0
    programs = [m.program for t in mido.MidiFile(project.workspace.common_mid).tracks for m in t if m.type == "program_change"]
    assert programs[0] == 40
