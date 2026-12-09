from __future__ import annotations

import hashlib
import io
import json
import struct
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from bandroom import soundfont
from bandroom.core.events import EventStore
from bandroom.core.project import InitResult, create_project

GOLDEN = Path(__file__).parent / "golden"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty home folder, and a small stand-in server for the default soundfont: tests never reach the internet."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(soundfont, "DEFAULT", tuple(soundfont.Download(name, f"https://example.test/{name}", len(data), hashlib.sha256(data).hexdigest()) for name, data in FAKE_SERVER.items()))
    monkeypatch.setattr(soundfont, "fetch", fake_fetch)
    return home


def soundfont_file(presets: list[tuple[str, int, int]]) -> bytes:
    """A soundfont with a preset list of (name, program, bank) and nothing else, enough to be read."""
    records = b"".join(struct.pack("<20sHHHIII", name.encode(), program, bank, 0, 0, 0, 0) for name, program, bank in presets)
    phdr = records + struct.pack("<20sHHHIII", b"EOP", 0, 0, 0, 0, 0, 0)
    pdta = b"pdta" + b"phdr" + struct.pack("<I", len(phdr)) + phdr
    sdta = b"sdta" + b"smpl" + struct.pack("<I", 4) + b"\0\0\0\0"
    body = b"sfbk" + b"LIST" + struct.pack("<I", len(sdta)) + sdta + b"LIST" + struct.pack("<I", len(pdta)) + pdta
    return b"RIFF" + struct.pack("<I", len(body)) + body


FAKE_SERVER = {"Default.sf3": soundfont_file([("Grand Piano", 0, 0), ("Standard", 0, 128)]), "Default_License.md": b"license text"}


def fake_fetch(url: str):
    name = url.rsplit("/", 1)[-1]
    if name not in FAKE_SERVER:
        raise urllib.error.URLError("no route to host")
    return io.BytesIO(FAKE_SERVER[name])


@pytest.fixture
def project(tmp_path: Path) -> InitResult:
    return create_project(tmp_path / "song", title="Test Song", key="Am", bpm=96)


@pytest.fixture
def store(project: InitResult):
    s = EventStore.open(project.workspace.db_path)
    yield s
    s.close()


def load_events(name: str) -> list[dict[str, Any]]:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def apply_events(store: EventStore, events: list[dict[str, Any]]) -> None:
    for i, event in enumerate(events):
        store.append(event["author"], event["type"], event["payload"], ts=f"2026-01-01T00:00:{i:02d}.000Z")


def build_song(store: EventStore) -> None:
    """A small song on top of a fresh project: two instruments, A2 B1 A2, two clips."""
    store.append("human", "library_added", {"item_id": "keys.piano", "kind": "instrument", "body": {"program": 0, "range": ["A0", "C8"]}})
    store.append("human", "library_added", {"item_id": "drums.kit", "kind": "instrument", "body": {"program": 0, "drums": True}})
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}]})
    store.append("ai.main", "track_created", {"track": "Piano", "instrument": "keys.piano", "style": "sparse"})
    store.append("ai.main", "track_created", {"track": "Drums", "instrument": "drums.kit"})
    store.append(
        "ai.main",
        "clips_written",
        {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "2n"}]}]},
    )
    store.append(
        "ai.main",
        "clips_written",
        {"track": "Drums", "clips": [{"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 36, "duration": "8n"}]}]},
    )
