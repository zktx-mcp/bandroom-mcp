from dataclasses import replace
from pathlib import Path

from bandroom import db, host, soundfont, works
from bandroom.cli import main
from bandroom.core.events import EventStore
from bandroom.dsl import compile_notes
from bandroom.server import create_server
from bandroom.workspace import MAIN_AGENT_ID, find_workspace, load_config, mcp_args, read_json, write_json

from .conftest import build_song, call, error, finished, resources
from .midi_view import written


def run(argv: list[str]) -> int:
    """A command, run to its end as the host runs it (``cli.main``)."""
    return finished(main(argv))


def _file(path) -> Path:
    """A path of the project as this computer's file."""
    return Path(str(path))


def test_init_and_export(tmp_path, capsys):
    root = tmp_path / "song"
    assert run(["init", str(root), "--title", "Blue", "--key", "Dm", "--bpm", "88", "--time-sig", "6/8"]) == 0
    assert "Created Bandroom project" in capsys.readouterr().out

    store = EventStore.open(find_workspace(root))
    assert store.state["song"] == {"title": "Blue", "key": "Dm", "bpm": 88, "time_sig": "6/8", "template": None}
    assert type(store.state["song"]["bpm"]) is int  # --bpm 88 is read as 88.0 and stored as JSON reads it: 88
    build_song(store)
    latest = store.latest_revision()

    assert run(["export", str(root)]) == 0
    assert f"revision {latest}," in capsys.readouterr().out
    assert written(root / "common.mid").track_count == 3

    assert run(["export", str(root), "--at-revision", "3"]) == 0
    assert (root / "exports" / "at-000003.mid").is_file()


def test_export_warns_when_a_clip_compiles_differently_than_when_it_was_written(project, monkeypatch, capsys):
    store = EventStore.open(project.workspace)
    with monkeypatch.context() as older:  # the clips are written while the compiler gives notes left without a velocity another one
        older.setattr(compile_notes, "DEFAULT_VELOCITY", compile_notes.DEFAULT_VELOCITY + 1)
        build_song(store)
    assert run(["export", str(project.workspace.root)]) == 0
    printed = capsys.readouterr()
    assert "Wrote" in printed.out
    assert sorted(line.split(":")[:2] for line in printed.err.splitlines()) == [["warning", " Drums@B"], ["warning", " Piano@A"]]


def test_errors_print_code_and_hint(tmp_path, capsys):
    assert run(["init", str(tmp_path / "うた")]) == 1
    err = capsys.readouterr().err
    assert "NON_ASCII_PATH" in err and "hint:" in err

    assert run(["export", str(tmp_path)]) == 1
    assert "NOT_A_PROJECT" in capsys.readouterr().err


def test_doctor(project, monkeypatch, capsys, isolated_home):
    assert run(["doctor", str(project.workspace.root)]) == 0
    out = capsys.readouterr().out
    assert "[  ok] project" in out
    assert "[  ok] .mcp.json" in out
    assert "[  ok] soundfont" in out and "Default.sf3" in out  # init downloaded the default one into the project folder

    for font in resources(project.workspace).iterdir():
        font.unlink()
    run(["doctor", str(project.workspace.root)])
    out = capsys.readouterr().out
    assert "[warn] soundfont" in out and "bandroom connect" in out
    assert run(["connect", str(project.workspace.root)]) == 0
    assert "Downloaded Resources/Default.sf3" in capsys.readouterr().out
    assert list(isolated_home.iterdir()) == []  # nothing was written to the home folder


def test_doctor_outside_a_project_says_so(tmp_path, capsys):
    assert run(["doctor", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "[warn] project" in out and "bandroom init" in out


def test_init_without_the_soundfont_says_how_to_get_it(tmp_path, monkeypatch, capsys):
    bank, notice = soundfont.DEFAULT
    unreachable = replace(bank, url="https://example.test/unreachable")  # the default soundfont as it is, where the network does not give it
    monkeypatch.setattr(soundfont, "DEFAULT", (unreachable, notice))
    assert run(["init", str(tmp_path / "song")]) == 0
    printed = capsys.readouterr()
    assert "Created Bandroom project" in printed.out
    assert printed.err.startswith("warning: SOUNDFONT_DOWNLOAD:") and "\nhint: " in printed.err and "bandroom connect" in printed.err


def test_doctor_flags_a_broken_mcp_json_and_connect_repairs_it(project, capsys):
    ws = project.workspace
    root, mcp_json = str(ws.root), _file(ws.mcp_json)
    mcp_json.write_text("{}", encoding="utf-8")
    assert run(["doctor", root]) == 1
    assert "[fail] .mcp.json" in capsys.readouterr().out

    assert run(["connect", root]) == 0
    assert f"Updated {ws.mcp_json}" in capsys.readouterr().out
    assert run(["doctor", root]) == 0
    assert "[  ok] .mcp.json" in capsys.readouterr().out

    # a file only the person can put right: told so, and left as it is
    mcp_json.write_text('{"mcpServers": []}', encoding="utf-8")
    assert run(["doctor", root]) == 1
    out = capsys.readouterr().out
    assert "[fail] .mcp.json" in out and "mcpServers must be an object" in out
    assert run(["connect", root]) == 1
    printed = capsys.readouterr()
    assert "BAD_MCP_JSON" in printed.err and "Updated" not in printed.out
    assert mcp_json.read_text(encoding="utf-8") == '{"mcpServers": []}'
    mcp_json.chmod(0)  # nor one this computer does not let Bandroom read: told so, neither as absent nor as invalid
    try:
        assert run(["doctor", root]) == 1
        assert "[fail] .mcp.json" in capsys.readouterr().out
        assert run(["connect", root]) == 1
        printed = capsys.readouterr()
        assert "BAD_MCP_JSON" in printed.err and "cannot be read" in printed.err and "Updated" not in printed.out
    finally:
        mcp_json.chmod(0o600)
    assert mcp_json.read_text(encoding="utf-8") == '{"mcpServers": []}'


def test_a_log_that_holds_no_song_is_told_and_left_as_it_is(project, tmp_path, monkeypatch, capsys):
    """A file at Work/work.bandroom that is not a work Bandroom can read: the doctor, an export and every tool call
    that reads the song tell it, and nothing is made, set up or repaired in it."""
    ws = project.workspace
    root = str(ws.root)
    work = _file(ws.work_dir) / works.ACTIVE
    monkeypatch.chdir(tmp_path)
    told = {
        "empty file": "is not a Bandroom work",
        "no work in it": "is not a Bandroom work",
        "not a database": "it is not an SQLite database",
        "unreadable": "cannot be read",
    }
    server = create_server(EventStore.open(ws), ws, load_config(ws)["agents"][MAIN_AGENT_ID]["token"])  # the MCP server, started
    for log, message in told.items():
        work.chmod(0o600)
        work.unlink()
        if log == "no work in it":
            db.create(work).close()  # the schema, but no song and no work stamped in it
        else:
            work.write_bytes(b"" if log == "empty file" else b"these are a person's notes, not a log\n" * 8)
        before = work.read_bytes()
        if log == "unreadable":
            work.chmod(0)
        assert run(["doctor", root]) == 1
        out = capsys.readouterr().out
        assert "[fail] event log" in out and message in out and "Bandroom left the file as it is" in out, log
        assert run(["export", root]) == 1
        printed = capsys.readouterr()
        assert printed.err.startswith("error: BAD_EVENT_LOG:") and message in printed.err and "\nhint: " in printed.err
        assert printed.out == ""
        refused = error(call(server, "get_state"))
        assert refused["code"] == "BAD_EVENT_LOG" and message in refused["message"], log
        work.chmod(0o600)
        assert work.read_bytes() == before, log  # nothing created, set up or repaired in it
        assert not _file(ws.common_mid).exists()


def test_doctor_catches_a_stale_mcp_json(project, tmp_path, capsys):
    ws = project.workspace
    data = read_json(ws.mcp_json)
    entry = data["mcpServers"]["bandroom"]
    expected_args = list(entry["args"])
    assert expected_args == mcp_args(ws)

    entry["args"][-1] = str(tmp_path / "old-place")  # the folder was moved or copied
    write_json(ws.mcp_json, data)
    run(["doctor", str(ws.root)])
    assert "[warn] .mcp.json" in capsys.readouterr().out

    entry["command"] = str(tmp_path / "gone" / "node")  # Node.js was moved or reinstalled
    write_json(ws.mcp_json, data)
    assert run(["doctor", str(ws.root)]) == 1
    assert "[fail] .mcp.json" in capsys.readouterr().out

    token = entry["env"]["BANDROOM_TOKEN"]
    entry["command"], entry["env"]["BANDROOM_TOKEN"] = host.node(), "someone-else"
    write_json(ws.mcp_json, data)
    assert run(["doctor", str(ws.root)]) == 1
    assert "does not belong to this project" in capsys.readouterr().out

    entry["env"]["BANDROOM_TOKEN"] = token
    for args in ([expected_args[0], "doctor", "--project", str(ws.root)], [*expected_args[:-1], None]):
        entry["args"] = args  # another command than the server; no folder where the folder goes
        write_json(ws.mcp_json, data)
        assert run(["doctor", str(ws.root)]) == 1
        assert "it does not start Bandroom's MCP server" in capsys.readouterr().out

    entry["args"], entry["command"] = list(expected_args), str(ws.agent_guide)  # a file, but no program
    write_json(ws.mcp_json, data)
    assert run(["doctor", str(ws.root)]) == 1
    assert "is not a program" in capsys.readouterr().out

    locked = tmp_path / "locked"  # a folder on the command's path this account may not search: told, not taken as gone
    locked.mkdir()
    (locked / "node").write_bytes(b"")
    entry["command"] = str(locked / "node")
    write_json(ws.mcp_json, data)
    locked.chmod(0o600)
    try:
        assert run(["doctor", str(ws.root)]) == 1
        out = capsys.readouterr().out
    finally:
        locked.chmod(0o700)
    assert "[fail] .mcp.json" in out and "did not let Bandroom look at" in out


def test_a_refused_init_leaves_nothing_and_can_be_run_again(tmp_path, capsys):
    root = tmp_path / "song"
    assert run(["init", str(root), "--key", "H"]) == 1
    assert "BAD_KEY" in capsys.readouterr().err
    assert not root.exists()  # the song is checked before anything is made
    assert run(["init", str(root), "--key", "B"]) == 0


def test_connect_writes_a_missing_or_broken_config_again(project, capsys):
    ws = project.workspace
    config_path = _file(ws.config_path)
    for broken in (None, "{not json"):
        if broken is None:
            config_path.unlink()
        else:
            config_path.write_text(broken, encoding="utf-8")
        run(["doctor", str(ws.root)])
        out = capsys.readouterr().out
        assert "[fail] config" in out and "bandroom connect" in out
        assert run(["connect", str(ws.root)]) == 0
        assert run(["doctor", str(ws.root)]) == 0 and "[  ok] .mcp.json" in capsys.readouterr().out
    config = read_json(ws.config_path)
    config["agents"][MAIN_AGENT_ID]["token"] = ""  # a token no client can be told apart by
    write_json(ws.config_path, config)
    assert run(["connect", str(ws.root)]) == 0
    assert read_json(ws.config_path)["agents"][MAIN_AGENT_ID]["token"] != ""
    assert run(["doctor", str(ws.root)]) == 0 and "[  ok] .mcp.json" in capsys.readouterr().out


def test_export_errors_are_clear(project, tmp_path, capsys, monkeypatch):
    root = project.workspace.root
    assert run(["export", str(root), "-o", str(root / "exports")]) == 1  # a folder, not a file
    assert "EXPORT_FAILED" in capsys.readouterr().err
    monkeypatch.chdir(tmp_path)
    assert run(["export", str(root), "-o", "elsewhere.mid"]) == 1
    err = capsys.readouterr().err
    assert "OUTSIDE_PROJECT" in err and str(root / "exports" / "song.mid") in err


def test_an_init_that_cannot_write_a_file_leaves_no_project(tmp_path, capsys):
    root = tmp_path / "song"
    root.mkdir()
    (root / ".mcp.json").write_text("[1,2", encoding="utf-8")  # not JSON: init will not overwrite it
    assert run(["init", str(root)]) == 1
    assert "hint:" in capsys.readouterr().err
    assert sorted(path.name for path in root.iterdir()) == [".mcp.json"]  # no project folders, no work
    (root / ".mcp.json").unlink()
    assert run(["init", str(root)]) == 0 and (root / "AGENTS.md").is_file()
    assert not (root / "common.mid").exists()  # init writes no MIDI file
