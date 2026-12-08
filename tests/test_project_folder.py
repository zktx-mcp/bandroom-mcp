"""Everything about a song happens inside its folder: a whole session leaves nothing elsewhere."""

from __future__ import annotations

import http.client
import json
import os
import stat
import threading
from pathlib import Path

from bandroom.cli import main
from bandroom.core.events import EventStore
from bandroom.core.project import create_project
from bandroom.studio.server import StudioServer
from bandroom.workspace import MAIN_AGENT_ID, load_config

from .test_server import payload, tool


def tree(root: Path, skip: Path) -> dict[str, int]:
    """Every file under root outside skip, with its size and modification time folded into one number."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        if Path(dirpath) == skip or skip in Path(dirpath).parents:
            dirnames[:] = []
            continue
        for name in filenames:
            path = Path(dirpath) / name
            info = path.stat()
            out[str(path.relative_to(root))] = info.st_size * 1_000_003 + info.st_mtime_ns
    return out


def test_a_whole_session_stays_in_the_project_folder(tmp_path: Path, isolated_home: Path, capsys) -> None:
    song = tmp_path / "work" / "song"
    song.parent.mkdir()
    isolated_home.chmod(stat.S_IRUSR | stat.S_IXUSR)  # anything that tries to write to the home folder fails loudly
    before = tree(tmp_path, song)
    try:
        ws = create_project(song, title="Folder Song").workspace
        store = EventStore.open(ws.db_path)
        session = {"ws": ws, "store": store, "token": load_config(ws)["agents"][MAIN_AGENT_ID]["token"]}
        try:
            payload(tool(session, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
            payload(tool(session, "create_track", {"track": "Lead", "instrument": "Flute"}))
            payload(tool(session, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C5", "duration": "2n"}]}]}))
            payload(tool(session, "set_effects", {"reverb": {"type": "plate"}}))
            payload(tool(session, "export_midi", {"at_revision": 3}))
            payload(tool(session, "revert"))

            server = StudioServer(ws, store, port=0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                for method, path, body in (("GET", "/api/song", None), ("GET", "/api/soundfont", None), ("POST", "/api/selection", {"selection": {"tracks": ["Lead"], "from_bar": 1, "to_bar": 2}}), ("POST", "/api/undo", {})):
                    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    data = json.dumps(body).encode() if body is not None else None
                    conn.request(method, path, body=data, headers={"Content-Type": "application/json"} if data else {})
                    assert conn.getresponse().status == 200, path
                    conn.close()
            finally:
                server.shutdown()
                server.server_close()
        finally:
            store.close()
        assert main(["export", str(song), "--at-revision", "4"]) == 0
        assert main(["doctor", str(song)]) == 0
        assert main(["connect", str(song)]) == 0
        capsys.readouterr()
    finally:
        isolated_home.chmod(stat.S_IRWXU)
    assert tree(tmp_path, song) == before  # nothing outside the project folder was created or changed
    assert list(isolated_home.iterdir()) == []
    made = {str(p.relative_to(song)) for p in song.rglob("*") if p.is_file()}
    assert {".bandroom/project.db", ".bandroom/config.json", ".bandroom/cache/selection.json", "soundfonts/Default.sf3", "common.mid", "AGENTS.md", ".mcp.json"} <= made
    assert any(name.startswith("exports/") for name in made)
