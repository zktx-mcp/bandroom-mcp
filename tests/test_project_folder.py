"""Everything about a song happens inside its folder: a whole session leaves nothing elsewhere. The studio's song is
read without an engine run (``conftest.engine_not_run``): the engine's own files are the package's, not the project's."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from bandroom import host
from bandroom.cli import main
from bandroom.core.project import create_project

from .conftest import finished, get, opened, payload, post, serving, tool

pytestmark = pytest.mark.usefixtures("engine_not_run")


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


def test_a_whole_session_stays_in_the_project_folder(tmp_path: Path, isolated_home: Path, capsys, monkeypatch) -> None:
    folder = tmp_path / "work" / "song"
    folder.parent.mkdir()
    isolated_home.chmod(stat.S_IRUSR | stat.S_IXUSR)  # anything that tries to write to the home folder fails loudly
    before = tree(tmp_path, folder)
    try:
        with opened(finished(create_project(folder, title="Folder Song")).workspace) as session:
            payload(tool(session, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
            payload(tool(session, "create_track", {"track": "Lead", "instrument": "Flute"}))
            payload(tool(session, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C5", "duration": "2n"}]}]}))
            payload(tool(session, "set_effects", {"reverb": {"type": "plate"}}))
            payload(tool(session, "export_midi", {"at_revision": 3}))
            payload(tool(session, "export_midi"))
            with serving(session["ws"], session["store"]) as server:
                assert get(server, "/api/song")[0] == 200 and get(server, "/api/soundfont")[0] == 200
                lead = session["store"].state["tracks"]["Lead"]["id"]  # the studio holds a track by its id
                assert post(server, "/api/selection", {"selection": {"tracks": [lead], "from_bar": 1, "to_bar": 2}})[0] == 200
                assert post(server, "/api/mix", {"tracks": {str(lead): {"volume": 50}}})[0] == 200
        monkeypatch.setattr(host, "cwd", lambda: str(folder))  # the commands, run in the project folder
        assert finished(main(["export", "--at-revision", "4"])) == 0
        assert finished(main(["doctor"])) == 0
        assert finished(main(["connect"])) == 0
        capsys.readouterr()
    finally:
        isolated_home.chmod(stat.S_IRWXU)
    assert tree(tmp_path, folder) == before  # nothing outside the project folder was created or changed
    assert list(isolated_home.iterdir()) == []
    made = {str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()}
    assert {"works/song.bandroom", f".bandroom/cache/selection-{session['store'].work.id}.json", "resources/Default.sf3", "exports/song.mid", "AGENTS.md"} <= made
    assert "exports/at-000003/song.mid" in made and "exports/at-000004/song.mid" in made and not any(name.startswith(".bandroom/listening/") for name in made)
