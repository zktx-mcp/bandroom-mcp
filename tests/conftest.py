from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from bandroom.core.events import EventStore
from bandroom.core.project import InitResult, create_project

GOLDEN = Path(__file__).parent / "golden"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep the machine-wide cache inside the test's temp folder."""
    home = tmp_path / "bandroom-home"
    monkeypatch.setenv("BANDROOM_HOME", str(home))
    return home


@pytest.fixture
def project(tmp_path: Path) -> InitResult:
    return create_project(tmp_path / "song", title="Test Song", key="Am", bpm=96)


@pytest.fixture
def store(project: InitResult):
    s = EventStore.open(project.workspace.db_path, checkpoint_every=4)
    yield s
    s.close()


def load_events(name: str) -> list[dict[str, Any]]:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def apply_events(store: EventStore, events: list[dict[str, Any]]) -> None:
    for i, event in enumerate(events):
        store.append(event["actor"], event["type"], event["payload"], ts=f"2026-01-01T00:00:{i:02d}.000Z")


def build_song(store: EventStore) -> None:
    """A small song on top of a fresh project: two instruments, A2 B1 A2, two clips."""
    store.append("human", "palette_added", {"item_id": "keys.piano", "kind": "instrument", "body": {"program": 0, "range": ["A0", "C8"]}})
    store.append("human", "palette_added", {"item_id": "drums.kit", "kind": "instrument", "body": {"program": 0, "drums": True}})
    store.append("ai.main", "skeleton_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}]})
    store.append("ai.main", "track_created", {"track_id": "Piano", "instrument": "keys.piano", "persona": "sparse"})
    store.append("ai.main", "track_created", {"track_id": "Drums", "instrument": "drums.kit"})
    store.append(
        "ai.main",
        "clips_written",
        {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [{"at": "1:1:0", "pitch": "C4", "dur": "2n"}]}]},
    )
    store.append(
        "ai.main",
        "clips_written",
        {"track": "Drums", "clips": [{"section": "B", "kind": "notes", "notes": [{"at": "1:1:0", "pitch": 36, "dur": "8n"}]}]},
    )
