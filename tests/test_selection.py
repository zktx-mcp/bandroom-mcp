"""The person's selection: saved by the studio, read by the AI with `get_selection`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bandroom.core.events import EventStore
from bandroom.core.selection import load_selection, save_selection, selection_path
from bandroom.core.state import VOCAL
from bandroom.core.tracks import create_track, delete_track, set_track
from bandroom.errors import BandroomError
from bandroom.studio.server import Studio

from .conftest import build_song, get, payload, post, tool


def ids(state: dict, *names: str) -> list[int]:
    """The tracks as the studio holds them in a selection: by their ids."""
    return [state["tracks"][name]["id"] for name in names]


def work(store: EventStore) -> str:
    """The work the store read last (its id): a selection is of the work it was made in."""
    assert store.work is not None
    return store.work.id


def kept(ws, store) -> Path:
    """Where the selection is kept, as this computer's file."""
    return Path(str(selection_path(ws, work(store))))


def test_selection_is_described_in_song_bars_and_sections(project, store: EventStore) -> None:
    build_song(store)  # A of 2 bars, B of 1, A2 of 2
    sel = save_selection(project.workspace, store.state, {"tracks": ids(store.state, "Drums", "Piano"), "from_bar": 2, "to_bar": 3}, work(store))
    assert sel["tracks"] == ["Piano", "Drums"]  # song order
    assert sel["bars"] == "2-3" and (sel["from_bar"], sel["to_bar"]) == (2, 3) and sel["labels"] == ["Piano@2-3", "Drums@2-3"]
    assert sel["sections"] == [
        {"section": "A", "bars_in_section": "2", "whole_section": False},
        {"section": "B", "bars_in_section": "1", "whole_section": True},
    ]
    assert sel["song_changed_since"] is False
    assert load_selection(project.workspace, store.state, work(store)) == sel
    assert load_selection(project.workspace, store.state, "another work") is None  # made in another work: none of this one
    # a vocal track between instrument tracks is selected in track order with them
    create_track(store, "ai.main", "Lead", kind=VOCAL)
    create_track(store, "ai.main", "Organ", "Drawbar Organ")
    sel = save_selection(project.workspace, store.state, {"tracks": ids(store.state, "Organ", "Lead", "Piano"), "from_bar": 4, "to_bar": 5}, work(store))
    assert sel["tracks"] == ["Piano", "Lead", "Organ"] and sel["labels"] == ["Piano@4-5", "Lead@4-5", "Organ@4-5"]
    assert sel["sections"] == [{"section": "A2", "bars_in_section": "1-2", "whole_section": True}]


def test_selection_notices_later_changes(project, store: EventStore) -> None:
    build_song(store)
    save_selection(project.workspace, store.state, {"tracks": ids(store.state, "Piano", "Drums"), "from_bar": 3, "to_bar": 3}, work(store))
    set_track(store, "ai.main", "Piano", style="louder")
    sel = load_selection(project.workspace, store.state, work(store))
    assert sel["song_changed_since"] is True


def test_a_section_played_short_of_what_is_written_is_whole_by_its_played_bars(project, store: EventStore) -> None:
    build_song(store)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 1}]})
    selection = save_selection(project.workspace, store.state, {"tracks": ids(store.state, "Piano"), "from_bar": 1, "to_bar": 3}, work(store))
    assert selection["sections"] == [
        {"section": "A", "bars_in_section": "1", "whole_section": True},
        {"section": "B", "bars_in_section": "1", "whole_section": True},
        {"section": "A2", "bars_in_section": "1", "whole_section": False},
    ]


def test_a_stored_selection_drops_what_the_song_no_longer_has(project, store: EventStore) -> None:
    ws = project.workspace
    build_song(store)  # five bars
    five_bars = store.state["structure"]["order"]
    store.append("ai.main", "structure_set", {"sections": [{"name": "C", "bars": 4}], "order": [*five_bars, "C"]})
    create_track(store, "ai.main", "Organ", "Drawbar Organ")
    save_selection(ws, store.state, {"tracks": ids(store.state, "Piano", "Organ"), "from_bar": 4, "to_bar": 9}, work(store))
    delete_track(store, "ai.main", "Organ")
    store.append("ai.main", "structure_set", {"order": five_bars})
    sel = load_selection(ws, store.state, work(store))
    assert sel["tracks"] == ["Piano"] and sel["bars"] == "4-5" and sel["to_bar"] == 5 and sel["song_changed_since"] is True
    create_track(store, "ai.main", "Organ", "Drawbar Organ")
    save_selection(ws, store.state, {"tracks": ids(store.state, "Organ"), "from_bar": 1, "to_bar": 1}, work(store))
    delete_track(store, "ai.main", "Organ")
    assert load_selection(ws, store.state, work(store)) is None  # nothing of it is left
    piano = ids(store.state, "Piano")[0]
    for damaged in ("not json", "[]", '{"tracks": [1], "from_bar": "1", "to_bar": 1}',  # a file damaged outside Bandroom
                    *(json.dumps({"tracks": tracks, "from_bar": 1, "to_bar": last, "revision": store.state["revision"], "work": work(store)})
                      for tracks, last in (([str(piano)], 1), ([{"id": piano}], 1), ([piano], 0))),
                    json.dumps({"tracks": [piano], "from_bar": 1, "to_bar": 1, "revision": store.state["revision"]})):  # no work named
        kept(ws, store).write_text(damaged, encoding="utf-8")
        with pytest.raises(BandroomError) as err:  # what the person selected is not known: not taken for none
            load_selection(ws, store.state, work(store))
        assert err.value.code == "BAD_SELECTION" and err.value.where == "selection"
        assert kept(ws, store).read_text(encoding="utf-8") == damaged  # left as it is
    save_selection(ws, store.state, None, work(store))  # the person clears it
    assert load_selection(ws, store.state, work(store)) is None


def test_clearing_and_bad_selections(project, store: EventStore) -> None:
    build_song(store)
    ws = project.workspace
    save_selection(ws, store.state, {"tracks": ids(store.state, "Piano"), "from_bar": 1, "to_bar": 1}, work(store))
    assert save_selection(ws, store.state, None, work(store)) is None and not kept(ws, store).exists()
    for bad, code in (
        ({"tracks": [999], "from_bar": 1, "to_bar": 1}, "TRACK_MISSING"),
        ({"tracks": ids(store.state, "Piano"), "from_bar": 3, "to_bar": 2}, "BAD_SELECTION"),
        ({"tracks": ids(store.state, "Piano"), "from_bar": 1, "to_bar": 6}, "BAD_SELECTION"),
        ({"tracks": [], "from_bar": 1, "to_bar": 1}, "BAD_SELECTION"),
    ):
        with pytest.raises(BandroomError) as err:
            save_selection(ws, store.state, bad, work(store))
        assert err.value.code == code
    kept(ws, store).mkdir()  # something not a file stands where the selection is kept: it is said, nothing removed
    for given in (None, {"tracks": ids(store.state, "Piano"), "from_bar": 1, "to_bar": 1}):
        with pytest.raises(BandroomError) as err:
            save_selection(ws, store.state, given, work(store))
        assert err.value.code == "BAD_SELECTION" and err.value.where == "selection"
        assert kept(ws, store).is_dir()
    # The project's cache folder made a link to a folder elsewhere: nothing is kept or read through it.
    kept(ws, store).rmdir()
    cache, elsewhere = kept(ws, store).parent, Path(str(ws.root)).parent / "elsewhere"
    cache.rename(Path(str(ws.root)).parent / "old-cache")
    elsewhere.mkdir()
    cache.symlink_to(elsewhere, target_is_directory=True)
    for given in (None, {"tracks": ids(store.state, "Piano"), "from_bar": 1, "to_bar": 1}):
        with pytest.raises(BandroomError) as err:
            save_selection(ws, store.state, given, work(store))
        assert err.value.code == "BAD_SELECTION" and "link" in err.value.hint
    with pytest.raises(BandroomError) as err:
        load_selection(ws, store.state, work(store))
    assert err.value.code == "BAD_SELECTION"
    assert cache.is_symlink() and list(elsewhere.iterdir()) == []


def test_studio_saves_and_reads_the_selection(studio: Studio) -> None:
    status, body = post(studio, "/api/selection", {"selection": {"tracks": ids(studio.store.state, "Piano"), "from_bar": 4, "to_bar": 5}})
    assert status == 200 and body["selection"]["labels"] == ["Piano@4-5"]
    status, raw, _ = get(studio, "/api/selection")
    assert status == 200 and json.loads(raw)["selection"]["bars"] == "4-5"
    assert post(studio, "/api/selection", {"selection": None}) == (200, {"selection": None})


def test_studio_refuses_foreign_pages_and_bad_input(studio: Studio) -> None:
    status, body = post(studio, "/api/selection", {"selection": {"tracks": ids(studio.store.state, "Piano"), "from_bar": 1, "to_bar": 1}}, {"Origin": "https://example.com"})
    assert status == 403 and body["error"]["code"] == "FORBIDDEN_ORIGIN"
    status, body = post(studio, "/api/selection", {"selection": {"tracks": [999], "from_bar": 1, "to_bar": 1}})
    assert status == 400 and body["error"]["code"] == "TRACK_MISSING"


def test_ai_reads_what_the_studio_selected(song) -> None:
    assert payload(tool(song, "get_selection"))["selection"] is None
    store = song["store"]
    save_selection(song["ws"], store.state, {"tracks": ids(store.state, "Drums"), "from_bar": 3, "to_bar": 3}, work(store))
    assert payload(tool(song, "get_selection"))["selection"]["labels"] == ["Drums@3"]


def test_selection_names_notes_written_into_it_from_an_earlier_section(project, store: EventStore) -> None:
    build_song(store)
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "2:3:0", "pitch": "E4", "duration": "1n"}]}]})
    sel = save_selection(project.workspace, store.state, {"tracks": ids(store.state, "Piano", "Drums"), "from_bar": 3, "to_bar": 3}, work(store))
    assert sel["written_into"] == [{"track": "Piano", "section": "A", "notes": 1}]
    sel = save_selection(project.workspace, store.state, {"tracks": ids(store.state, "Piano"), "from_bar": 2, "to_bar": 3}, work(store))
    assert "written_into" not in sel  # the note starts inside the selection


def test_studio_refuses_a_field_it_does_not_take(studio: Studio) -> None:
    status, body = post(studio, "/api/selection", {"selection": {"tracks": ids(studio.store.state, "Piano"), "from_bar": 1, "to_bar": 2, "bar": 3}})
    assert status == 400 and body["error"]["code"] == "UNKNOWN_ARGUMENT" and body["error"]["where"] == "bar"
    status, body = post(studio, "/api/selection", {"selection": None, "extra": 1})
    assert status == 400 and body["error"]["code"] == "UNKNOWN_ARGUMENT"
