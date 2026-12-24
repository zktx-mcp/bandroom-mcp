"""History: the song rebuilt from its log alone, and a change that writes no file."""

from __future__ import annotations

from pathlib import Path

from bandroom.core.events import EventStore
from bandroom.core.state import state_hash
from bandroom.studio.server import Studio

from .conftest import new_occurrences, payload, post, tool


NOTE = {"position": "1:1:0", "pitch": "E4", "duration": 960, "velocity": 70}


def build(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(song, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))


def test_replay_gives_the_same_state_from_the_log_alone(empty) -> None:
    build(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "mix": {"pan": 20}}))
    payload(tool(empty, "set_track", {"track": "Lead", "style": "airy"}))
    live = state_hash(empty["store"].state)
    reopened = EventStore.open(empty["ws"])
    assert state_hash(reopened.state) == live  # rebuilt from the log alone
    assert state_hash(reopened.state_at(empty["store"].latest_revision() - 1)) != live


def test_a_change_writes_no_midi_file(studio: Studio) -> None:
    from bandroom.workspace import MAIN_AGENT_ID, load_config

    song = {"ws": studio.ws, "store": studio.store, "token": load_config(studio.ws)["agents"][MAIN_AGENT_ID]["token"]}
    before = studio.store.latest_revision()
    # From the studio and from a tool: the change is recorded and answered, and only an export writes the file.
    status, body = post(studio, "/api/mix", {"tracks": {str(studio.store.state["tracks"]["Piano"]["id"]): {"volume": 50}}})
    assert status == 200 and body["revision"] == before + 1 and "export_warning" not in body
    changed = payload(tool(song, "set_track", {"track": "Piano", "style": "sparse, low"}))
    assert changed["revision"] == before + 2 and "export_warning" not in changed
    assert not Path(str(studio.ws.common_mid)).exists()
