"""The person's selection: saved by the studio, read by the AI with `get_selection`."""

from __future__ import annotations

import json

import pytest

from bandroom.core.events import EventStore
from bandroom.core.selection import load_selection, save_selection, selection_path
from bandroom.errors import BandroomError
from bandroom.studio.server import StudioServer
from tests.conftest import build_song

from .test_server import payload, song, tool  # noqa: F401
from .test_studio import get, studio  # noqa: F401


def test_selection_is_described_in_song_bars_and_sections(project, store: EventStore) -> None:
    build_song(store)  # A2 B1 A2
    sel = save_selection(project.workspace, store.state, {"tracks": ["Drums", "Piano"], "from_bar": 2, "to_bar": 3})
    assert sel["tracks"] == ["Piano", "Drums"]  # song order
    assert sel["bars"] == "2-3" and (sel["from_bar"], sel["to_bar"]) == (2, 3) and sel["labels"] == ["Piano@2-3", "Drums@2-3"]
    assert sel["sections"] == [
        {"section": "A", "occurrence": 1, "bars_in_section": "2", "whole_section": False},
        {"section": "B", "occurrence": 1, "bars_in_section": "1", "whole_section": True},
    ]
    assert "repeats" in sel["warning"]  # A is shared with its second occurrence
    assert sel["song_changed_since"] is False
    assert load_selection(project.workspace, store.state) == sel


def test_selection_notices_later_changes(project, store: EventStore) -> None:
    build_song(store)
    save_selection(project.workspace, store.state, {"tracks": ["Piano", "Drums"], "from_bar": 3, "to_bar": 3})
    store.append("ai.main", "library_added", {"item_id": "keys.organ", "kind": "instrument", "body": {"program": 16}})
    sel = load_selection(project.workspace, store.state)
    assert sel["song_changed_since"] is True and "warning" not in sel  # B appears once


def test_a_stored_selection_drops_what_the_song_no_longer_has(project, store: EventStore) -> None:
    build_song(store)  # 5 bars
    path = selection_path(project.workspace)
    # As if saved when the song still had a track called Organ and was longer.
    path.write_text(json.dumps({"tracks": ["Piano", "Organ"], "from_bar": 4, "to_bar": 9, "revision": 3}), encoding="utf-8")
    sel = load_selection(project.workspace, store.state)
    assert sel["tracks"] == ["Piano"] and sel["bars"] == "4-5" and sel["to_bar"] == 5 and sel["song_changed_since"] is True
    path.write_text(json.dumps({"tracks": ["Organ"], "from_bar": 1, "to_bar": 1, "revision": 3}), encoding="utf-8")
    assert load_selection(project.workspace, store.state) is None  # nothing of it is left
    path.write_text("not json", encoding="utf-8")
    assert load_selection(project.workspace, store.state) is None


def test_clearing_and_bad_selections(project, store: EventStore) -> None:
    build_song(store)
    ws = project.workspace
    save_selection(ws, store.state, {"tracks": ["Piano"], "from_bar": 1, "to_bar": 1})
    assert save_selection(ws, store.state, None) is None and not selection_path(ws).exists()
    for bad, code in (
        ({"tracks": ["Bass"], "from_bar": 1, "to_bar": 1}, "TRACK_MISSING"),
        ({"tracks": ["Piano"], "from_bar": 3, "to_bar": 2}, "BAD_SELECTION"),
        ({"tracks": ["Piano"], "from_bar": 1, "to_bar": 6}, "BAD_SELECTION"),
        ({"tracks": [], "from_bar": 1, "to_bar": 1}, "BAD_SELECTION"),
    ):
        with pytest.raises(BandroomError) as err:
            save_selection(ws, store.state, bad)
        assert err.value.code == code


def post(server: StudioServer, body: object, headers: dict[str, str] | None = None):
    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    data = json.dumps(body).encode()
    conn.request("POST", "/api/selection", body=data, headers={"Content-Type": "application/json", **(headers or {})})
    res = conn.getresponse()
    out = (res.status, json.loads(res.read()))
    conn.close()
    return out


def test_studio_saves_and_reads_the_selection(studio: StudioServer) -> None:  # noqa: F811
    status, body = post(studio, {"selection": {"tracks": ["Piano"], "from_bar": 4, "to_bar": 5}})
    assert status == 200 and body["selection"]["labels"] == ["Piano@4-5"]
    status, raw, _ = get(studio, "/api/selection")
    assert status == 200 and json.loads(raw)["selection"]["bars"] == "4-5"
    assert post(studio, {"selection": None}) == (200, {"selection": None})


def test_studio_refuses_foreign_pages_and_bad_input(studio: StudioServer) -> None:  # noqa: F811
    status, body = post(studio, {"selection": {"tracks": ["Piano"], "from_bar": 1, "to_bar": 1}}, {"Origin": "https://example.com"})
    assert status == 403 and body["error"]["code"] == "FORBIDDEN_ORIGIN"
    status, body = post(studio, {"selection": {"tracks": ["Nope"], "from_bar": 1, "to_bar": 1}})
    assert status == 400 and body["error"]["code"] == "TRACK_MISSING"


def test_ai_reads_what_the_studio_selected(song) -> None:  # noqa: F811
    assert payload(tool(song, "get_selection"))["selection"] is None
    save_selection(song["ws"], song["store"].state, {"tracks": ["Drums"], "from_bar": 3, "to_bar": 3})
    assert payload(tool(song, "get_selection"))["selection"]["labels"] == ["Drums@3"]


def test_selection_names_notes_ringing_in_from_an_earlier_section(project, store: EventStore) -> None:
    build_song(store)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}, {"name": "C", "bars": 1}]})
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "2:3:0", "pitch": "E4", "duration": "1n"}]}]})
    sel = save_selection(project.workspace, store.state, {"tracks": ["Piano", "Drums"], "from_bar": 3, "to_bar": 3})
    assert sel["ringing_in"] == [{"track": "Piano", "section": "A", "occurrence": 1, "notes": 1}]
    sel = save_selection(project.workspace, store.state, {"tracks": ["Piano"], "from_bar": 2, "to_bar": 3})
    assert "ringing_in" not in sel  # the note starts inside the selection


def test_studio_refuses_a_field_it_does_not_take(studio: StudioServer) -> None:  # noqa: F811
    status, body = post(studio, {"selection": {"tracks": ["Piano"], "from_bar": 1, "to_bar": 2, "bar": 3}})
    assert status == 400 and body["error"]["code"] == "UNKNOWN_ARGUMENT" and body["error"]["where"] == "bar"
    status, body = post(studio, {"selection": None, "extra": 1})
    assert status == 400 and body["error"]["code"] == "UNKNOWN_ARGUMENT"
