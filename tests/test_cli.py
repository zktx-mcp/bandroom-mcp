import sys

from bandroom.cli import main
from bandroom.core.events import EventStore
from bandroom.dsl import compile_notes
from bandroom.workspace import MAIN_AGENT_ID, read_json, write_json

from .conftest import build_song, fake_fetch
from .midi_view import written


def test_init_and_export(tmp_path, capsys):
    root = tmp_path / "song"
    assert main(["init", str(root), "--title", "Blue", "--key", "Dm", "--bpm", "88", "--time-sig", "6/8"]) == 0
    assert "Created Bandroom project" in capsys.readouterr().out

    store = EventStore.open(root / ".bandroom" / "project.db")
    try:
        assert store.state["song"] == {"title": "Blue", "key": "Dm", "bpm": 88, "time_sig": "6/8", "template": None}
        assert type(store.state["song"]["bpm"]) is int  # --bpm 88 is read as 88.0 and stored as JSON reads it: 88
        build_song(store)
        latest = store.latest_revision()
    finally:
        store.close()

    assert main(["export", str(root)]) == 0
    assert f"revision {latest}," in capsys.readouterr().out
    assert written(root / "common.mid").track_count == 3

    assert main(["export", str(root), "--at-revision", "3"]) == 0
    assert (root / "exports" / "at-000003.mid").is_file()


def test_export_warns_when_a_clip_compiles_differently_than_when_it_was_written(project, monkeypatch, capsys):
    store = EventStore.open(project.workspace.db_path)
    with monkeypatch.context() as older:  # the clips are written while the compiler gives notes left without a velocity another one
        older.setattr(compile_notes, "DEFAULT_VELOCITY", compile_notes.DEFAULT_VELOCITY + 1)
        build_song(store)
    store.close()
    assert main(["export", str(project.workspace.root)]) == 0
    printed = capsys.readouterr()
    assert "Wrote" in printed.out
    assert sorted(line.split(":")[:2] for line in printed.err.splitlines()) == [["warning", " Drums@B"], ["warning", " Piano@A"]]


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


def test_doctor_outside_a_project_says_so(tmp_path, capsys):
    assert main(["doctor", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "[warn] project" in out and "bandroom init" in out


def test_init_without_the_soundfont_says_how_to_get_it(tmp_path, monkeypatch, capsys):
    from bandroom import soundfont

    monkeypatch.setattr(soundfont, "fetch", lambda url: fake_fetch("https://example.test/unreachable"))
    assert main(["init", str(tmp_path / "song")]) == 0
    printed = capsys.readouterr()
    assert "Created Bandroom project" in printed.out
    assert printed.err.startswith("warning: SOUNDFONT_DOWNLOAD:") and "\nhint: " in printed.err and "bandroom connect" in printed.err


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

    # a file only the person can put right: told so, and left as it is
    ws.mcp_json.write_text('{"mcpServers": []}', encoding="utf-8")
    assert main(["doctor", root]) == 1
    out = capsys.readouterr().out
    assert "[fail] .mcp.json" in out and "mcpServers must be an object" in out
    assert main(["connect", root]) == 1
    printed = capsys.readouterr()
    assert "BAD_MCP_JSON" in printed.err and "Updated" not in printed.out
    assert ws.mcp_json.read_text(encoding="utf-8") == '{"mcpServers": []}'
    ws.mcp_json.chmod(0)  # nor one this computer does not let Bandroom read: told so, neither as absent nor as invalid
    try:
        assert main(["doctor", root]) == 1
        assert "[fail] .mcp.json" in capsys.readouterr().out
        assert main(["connect", root]) == 1
        printed = capsys.readouterr()
        assert "BAD_MCP_JSON" in printed.err and "cannot be read" in printed.err and "Updated" not in printed.out
    finally:
        ws.mcp_json.chmod(0o600)
    assert ws.mcp_json.read_text(encoding="utf-8") == '{"mcpServers": []}'


def test_a_log_that_holds_no_song_is_told_and_left_as_it_is(project, tmp_path, monkeypatch, capsys):
    ws = project.workspace
    root = str(ws.root)
    monkeypatch.chdir(tmp_path)  # the server finds the project by --project
    told = {
        "empty file": "is not the event log of a Bandroom song",
        "empty event table": "is not the event log of a Bandroom song",
        "not a database": "it is not an SQLite database",
        "unreadable": "cannot be read",
    }
    for log, message in told.items():
        ws.db_path.chmod(0o600)
        ws.db_path.unlink()
        if log == "empty event table":
            EventStore.create(ws.db_path).close()
        else:
            ws.db_path.write_bytes(b"" if log == "empty file" else b"these are a person's notes, not a log\n" * 8)
        before = ws.db_path.read_bytes()
        if log == "unreadable":
            ws.db_path.chmod(0)
        assert main(["doctor", root]) == 1
        out = capsys.readouterr().out
        assert "[fail] event log" in out and message in out and "project folder" in out, log
        for command in (["export", root], ["mcp", "--project", root]):
            assert main(command) == 1
            printed = capsys.readouterr()
            assert printed.err.startswith("error: BAD_EVENT_LOG:") and message in printed.err and "\nhint: " in printed.err
            assert printed.out == ""
        ws.db_path.chmod(0o600)
        assert ws.db_path.read_bytes() == before, log  # nothing created, set up or repaired in it
        assert not ws.common_mid.exists()


def test_doctor_catches_a_stale_mcp_json(project, tmp_path, capsys):
    ws = project.workspace
    data = read_json(ws.mcp_json)
    entry = data["mcpServers"]["bandroom"]
    expected_args = list(entry["args"])

    entry["args"][-1] = str(tmp_path / "old-place")  # the folder was moved or copied
    write_json(ws.mcp_json, data)
    main(["doctor", str(ws.root)])
    assert "[warn] .mcp.json" in capsys.readouterr().out

    entry["command"] = str(tmp_path / "gone" / "python")  # Python was reinstalled
    write_json(ws.mcp_json, data)
    assert main(["doctor", str(ws.root)]) == 1
    assert "[fail] .mcp.json" in capsys.readouterr().out

    token = entry["env"]["BANDROOM_TOKEN"]
    entry["command"], entry["env"]["BANDROOM_TOKEN"] = sys.executable, "someone-else"
    write_json(ws.mcp_json, data)
    assert main(["doctor", str(ws.root)]) == 1
    assert "does not belong to this project" in capsys.readouterr().out

    entry["env"]["BANDROOM_TOKEN"] = token
    for args in (["-m", "bandroom", "doctor", "--project", str(ws.root)], ["-m", "bandroom", "mcp", "--project", None]):
        entry["args"] = args  # another command than the server; no folder where the folder goes
        write_json(ws.mcp_json, data)
        assert main(["doctor", str(ws.root)]) == 1
        assert "it does not start Bandroom's MCP server" in capsys.readouterr().out

    entry["args"], entry["command"] = list(expected_args), str(ws.agent_guide)  # a file, but no program
    write_json(ws.mcp_json, data)
    assert main(["doctor", str(ws.root)]) == 1
    assert "is not a program" in capsys.readouterr().out

    locked = tmp_path / "locked"  # a folder on the command's path this account may not search: told, not taken as gone
    locked.mkdir()
    (locked / "python").write_bytes(b"")
    entry["command"] = str(locked / "python")
    write_json(ws.mcp_json, data)
    locked.chmod(0o600)
    try:
        assert main(["doctor", str(ws.root)]) == 1
        out = capsys.readouterr().out
    finally:
        locked.chmod(0o700)
    assert "[fail] .mcp.json" in out and "did not let Bandroom look at" in out


def test_a_refused_init_leaves_nothing_and_can_be_run_again(tmp_path, capsys):
    root = tmp_path / "song"
    assert main(["init", str(root), "--key", "H"]) == 1
    assert "BAD_KEY" in capsys.readouterr().err
    assert sorted(p.name for p in (root / ".bandroom").iterdir()) == ["cache", "config.json"]  # no event log: not a project
    assert not (root / "common.mid").exists()
    assert main(["init", str(root), "--key", "B"]) == 0


def test_connect_writes_a_missing_or_broken_config_again(project, capsys):
    ws = project.workspace
    for broken in (None, "{not json"):
        if broken is None:
            ws.config_path.unlink()
        else:
            ws.config_path.write_text(broken, encoding="utf-8")
        main(["doctor", str(ws.root)])
        out = capsys.readouterr().out
        assert "[fail] config" in out and "bandroom connect" in out
        assert main(["connect", str(ws.root)]) == 0
        assert main(["doctor", str(ws.root)]) == 0 and "[  ok] .mcp.json" in capsys.readouterr().out
    config = read_json(ws.config_path)
    config["agents"][MAIN_AGENT_ID]["token"] = ""  # a token no client can be told apart by
    write_json(ws.config_path, config)
    assert main(["connect", str(ws.root)]) == 0
    assert read_json(ws.config_path)["agents"][MAIN_AGENT_ID]["token"] != ""
    assert main(["doctor", str(ws.root)]) == 0 and "[  ok] .mcp.json" in capsys.readouterr().out


def test_export_errors_are_clear(project, tmp_path, capsys, monkeypatch):
    root = project.workspace.root
    assert main(["export", str(root), "-o", str(root / "exports")]) == 1  # a folder, not a file
    assert "EXPORT_FAILED" in capsys.readouterr().err
    monkeypatch.chdir(tmp_path)
    assert main(["export", str(root), "-o", "elsewhere.mid"]) == 1
    err = capsys.readouterr().err
    assert "OUTSIDE_PROJECT" in err and str(root / "exports" / "song.mid") in err


def test_an_init_that_cannot_write_a_file_leaves_no_project(tmp_path, capsys):
    root = tmp_path / "song"
    root.mkdir()
    (root / ".mcp.json").write_text("[1,2", encoding="utf-8")  # not JSON: init will not overwrite it
    assert main(["init", str(root)]) == 1
    assert "hint:" in capsys.readouterr().err
    assert not (root / ".bandroom" / "project.db").exists()
    (root / ".mcp.json").unlink()
    assert main(["init", str(root)]) == 0 and (root / "AGENTS.md").is_file()
    assert not (root / "common.mid").exists()  # init writes no MIDI file
