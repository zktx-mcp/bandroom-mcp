import sys

import mido

from bandroom.cli import main
from bandroom.core.events import EventStore
from bandroom.workspace import read_json, write_json

from .conftest import build_song


def test_init_and_export(tmp_path, capsys):
    root = tmp_path / "song"
    assert main(["init", str(root), "--title", "Blue", "--key", "Dm", "--bpm", "88", "--time-sig", "6/8"]) == 0
    assert "Created Bandroom project" in capsys.readouterr().out

    store = EventStore.open(root / ".bandroom" / "project.db")
    try:
        assert store.state["song"] == {"title": "Blue", "key": "Dm", "bpm": 88, "time_sig": "6/8", "template": None}
        build_song(store)
    finally:
        store.close()

    assert main(["export", str(root)]) == 0
    assert "revision 9" in capsys.readouterr().out
    assert len(mido.MidiFile(root / "common.mid").tracks) == 3

    assert main(["export", str(root), "--at-revision", "3"]) == 0
    assert (root / "exports" / "at-000003.mid").is_file()


def test_errors_print_code_and_hint(tmp_path, capsys):
    assert main(["init", str(tmp_path / "うた")]) == 1
    err = capsys.readouterr().err
    assert "NON_ASCII_PATH" in err and "hint:" in err

    assert main(["export", str(tmp_path)]) == 1
    assert "NOT_A_PROJECT" in capsys.readouterr().err


def test_doctor(project, monkeypatch, capsys, isolated_home):
    assert main(["doctor", str(project.workspace.root)]) == 0
    out = capsys.readouterr().out
    assert "[  ok] project" in out
    assert "[  ok] .mcp.json" in out
    assert "[  ok] soundfont" in out and "Default.sf3" in out  # init downloaded the default one into the project folder

    for font in project.workspace.soundfonts_dir.iterdir():
        font.unlink()
    main(["doctor", str(project.workspace.root)])
    out = capsys.readouterr().out
    assert "[warn] soundfont" in out and "bandroom connect" in out
    assert main(["connect", str(project.workspace.root)]) == 0
    assert "Downloaded soundfonts/Default.sf3" in capsys.readouterr().out
    assert list(isolated_home.iterdir()) == []  # nothing was written to the home folder


def test_doctor_flags_a_broken_mcp_json_and_connect_repairs_it(project, capsys):
    ws = project.workspace
    root = str(ws.root)
    ws.mcp_json.write_text("{}", encoding="utf-8")
    assert main(["doctor", root]) == 1
    assert "[fail] .mcp.json" in capsys.readouterr().out

    assert main(["connect", root]) == 0
    assert f"Updated {ws.mcp_json}" in capsys.readouterr().out
    assert main(["doctor", root]) == 0
    assert "[  ok] .mcp.json" in capsys.readouterr().out


def test_doctor_catches_a_stale_mcp_json(project, tmp_path, capsys):
    ws = project.workspace
    data = read_json(ws.mcp_json)
    entry = data["mcpServers"]["bandroom"]

    entry["args"][-1] = str(tmp_path / "old-place")  # the folder was moved or copied
    write_json(ws.mcp_json, data)
    main(["doctor", str(ws.root)])
    assert "[warn] .mcp.json" in capsys.readouterr().out

    entry["command"] = str(tmp_path / "gone" / "python")  # Python was reinstalled
    write_json(ws.mcp_json, data)
    assert main(["doctor", str(ws.root)]) == 1
    assert "[fail] .mcp.json" in capsys.readouterr().out

    entry["command"], entry["env"]["BANDROOM_TOKEN"] = sys.executable, "someone-else"
    write_json(ws.mcp_json, data)
    assert main(["doctor", str(ws.root)]) == 1
    assert "does not belong to this project" in capsys.readouterr().out


def test_doctor_says_a_newer_project_needs_a_newer_bandroom(project, capsys, isolated_home):
    import sqlite3

    from bandroom.core.state import PAYLOAD_VERSION

    conn = sqlite3.connect(project.workspace.db_path)
    conn.execute("DROP TRIGGER events_no_update")
    conn.execute("UPDATE events SET v = ? WHERE revision = 1", (PAYLOAD_VERSION + 1,))
    conn.commit()
    conn.close()
    main(["doctor", str(project.workspace.root)])
    out = capsys.readouterr().out
    assert "[fail] event log" in out and "newer Bandroom" in out and "Update Bandroom" in out
