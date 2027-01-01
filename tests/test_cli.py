from dataclasses import replace
from pathlib import Path

import pytest

from bandroom import db, host, soundfont, works
from bandroom.cli import main
from bandroom.core.events import EventStore
from bandroom.manuals import GUIDE_BEGIN
from bandroom.core.state import NEW_SONG
from bandroom.dsl import compile_notes
from bandroom.server import create_server
from bandroom.workspace import command, project_in

from .conftest import build_song, call, error, finished, payload, resources
from .midi_view import written


def run(argv: list[str]) -> int:
    """A command, run to its end as the host runs it (``cli.main``)."""
    return finished(main(argv))


@pytest.fixture
def cd(monkeypatch):
    """``cd(folder)``: the commands run after it are run in ``folder``, the working directory the host gives them
    (``host.cwd``)."""
    return lambda folder: monkeypatch.setattr(host, "cwd", lambda: str(folder))


def _file(path) -> Path:
    """A path of the project as this computer's file."""
    return Path(str(path))


@pytest.mark.parametrize("folder", ["song", "きょく/うた"])
def test_init_and_export(tmp_path, cd, capsys, folder):
    root = tmp_path / folder
    root.mkdir(parents=True)
    cd(root)
    assert run(["init", "--title", "Blue", "--key", "Dm", "--bpm", "88", "--time-sig", "6/8"]) == 0
    assert "Created Bandroom project" in capsys.readouterr().out

    store = EventStore.open(project_in(root))
    assert store.state["song"] == {"title": "Blue", "key": "Dm", "bpm": 88, "time_sig": "6/8", "template": None}
    assert type(store.state["song"]["bpm"]) is int  # --bpm 88 is read as 88.0 and stored as JSON reads it: 88
    build_song(store)
    latest = store.latest_revision()

    assert run(["export"]) == 0
    assert f"revision {latest}," in capsys.readouterr().out
    assert written(root / "exports/song.mid").track_count == 3

    assert run(["export", "--at-revision", "3"]) == 0
    assert (root / "exports" / "at-000003/song.mid").is_file()
    works.copy_work(store.ws, "Second.bandroom", None, target=store.work)
    assert run(["export"]) == 1 and "WORK_AMBIGUOUS" in capsys.readouterr().err
    assert run(["export", "--file", "Second.bandroom"]) == 0
    assert (root / "exports/Second.mid").read_bytes() == (root / "exports/song.mid").read_bytes()
    capsys.readouterr()
    assert run(["doctor"]) == 0
    unselected = capsys.readouterr().out
    assert "[warn] event log" in unselected and "--file" in unselected and "[  ok] soundfont" in unselected
    assert run(["doctor", "--file", "Second.bandroom"]) == 0
    assert "Second.bandroom" in capsys.readouterr().out


@pytest.mark.parametrize("revision", [2, 6])
def test_export_checks_and_reads_the_revision_of_one_work(song, revision, monkeypatch, cd, capsys):
    """Another draft takes the place of the work just checked. Even a revision both have belongs to that work."""
    ws = song["ws"]
    cd(ws.root)
    latest = EventStore.latest_revision

    def switch_after_read(store):
        result = latest(store)
        monkeypatch.setattr(EventStore, "latest_revision", latest)
        works.new_work(ws, "Another.bandroom", {"title": "Another", **NEW_SONG, "main_app": "mcp-client"})
        host.rename(ws.works_dir / "Another.bandroom", ws.works_dir / works.FIRST_FILE)
        return result

    monkeypatch.setattr(EventStore, "latest_revision", switch_after_read)
    assert run(["export", "--at-revision", str(revision)]) == 1
    assert "WORK_REPLACED" in capsys.readouterr().err
    assert not list(_file(ws.exports_dir).iterdir())


def test_export_warns_when_a_clip_compiles_differently_than_when_it_was_written(project, monkeypatch, cd, capsys):
    store = EventStore.open(project.workspace)
    with monkeypatch.context() as older:  # the clips are written while the compiler gives notes left without a velocity another one
        older.setattr(compile_notes, "DEFAULT_VELOCITY", compile_notes.DEFAULT_VELOCITY + 1)
        build_song(store)
    cd(project.workspace.root)
    assert run(["export"]) == 0
    printed = capsys.readouterr()
    assert "Wrote" in printed.out
    assert sorted(line.split(":")[:2] for line in printed.err.splitlines()) == [["warning", " Drums@B"], ["warning", " Piano@A"], ["warning", " Piano@A2"]]


def test_errors_print_code_and_hint(tmp_path, cd, capsys):
    folder = tmp_path / "うた"
    (folder / ".bandroom").mkdir(parents=True)  # part of a project, which init leaves as it is
    cd(folder)
    assert run(["init"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: PROJECT_EXISTS:") and "うた" in err and "\nhint: " in err

    cd(tmp_path)
    assert run(["export"]) == 1
    assert "NOT_A_PROJECT" in capsys.readouterr().err


def test_doctor(project, cd, capsys, isolated_home):
    cd(project.workspace.root)
    assert run(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "[  ok] project" in out
    assert "[  ok] soundfont" in out and "Default.sf3" in out  # init downloaded the default one into the project folder

    for font in resources(project.workspace).iterdir():
        font.unlink()
    run(["doctor"])
    out = capsys.readouterr().out
    assert "[warn] soundfont" in out and command("connect") in out  # of the installation run here, not of one on the PATH
    assert run(["connect"]) == 0
    assert "Downloaded resources/Default.sf3" in capsys.readouterr().out
    assert run(["connect"]) == 0 and "Nothing to download" in capsys.readouterr().out
    assert list(isolated_home.iterdir()) == []  # nothing was written to the home folder


def test_doctor_outside_a_project_says_so(tmp_path, cd, capsys):
    cd(tmp_path)
    assert run(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "[warn] project" in out and "bandroom-mcp init" in out


def test_init_without_the_soundfont_says_how_to_get_it(tmp_path, monkeypatch, cd, capsys):
    bank, notice = soundfont.DEFAULT
    unreachable = replace(bank, url="https://example.test/unreachable")  # the default soundfont as it is, where the network does not give it
    monkeypatch.setattr(soundfont, "DEFAULT", (unreachable, notice))
    (tmp_path / "song").mkdir()
    cd(tmp_path / "song")
    assert run(["init"]) == 0
    printed = capsys.readouterr()
    assert "Created Bandroom project" in printed.out
    assert printed.err.startswith("warning: SOUNDFONT_DOWNLOAD:") and "\nhint: " in printed.err and command("connect") in printed.err


def test_a_log_that_holds_no_song_is_told_and_left_as_it_is(project, cd, capsys):
    """A file at works/song.bandroom that is not a work Bandroom can read: the doctor, an export and every tool call
    that reads the song tell it, and nothing is made, set up or repaired in it."""
    ws = project.workspace
    work = _file(ws.works_dir) / works.FIRST_FILE
    cd(ws.root)
    told = {
        "empty file": "is not a Bandroom work",
        "no work in it": "is not a Bandroom work",
        "not a database": "it is not an SQLite database",
        "unreadable": "cannot be read",
    }
    server = create_server(EventStore.open(ws), ws)  # the MCP server, started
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
        assert run(["doctor"]) == 1
        out = capsys.readouterr().out
        assert "[fail] event log" in out and message in out and "Bandroom left the file as it is" in out, log
        assert run(["export"]) == 1
        printed = capsys.readouterr()
        assert printed.err.startswith("error: BAD_EVENT_LOG:") and message in printed.err and "\nhint: " in printed.err
        assert printed.out == ""
        refused = error(call(server, "get_state"))
        assert refused["code"] == "BAD_EVENT_LOG" and message in refused["message"], log
        work.chmod(0o600)
        assert work.read_bytes() == before, log  # nothing created, set up or repaired in it
        assert not _file(ws.exports_dir / "song.mid").exists()


def test_a_log_that_fails_unexpectedly_is_told_without_the_failure_text(project, cd, capsys, monkeypatch):
    """Reading the song fails in a way Bandroom does not recognize (here a bare KeyError): the doctor fails the check
    with something to go on, and the exception's own text is shown nowhere."""
    def broken(store):
        raise KeyError("track")

    monkeypatch.setattr(EventStore, "state", property(broken))
    cd(project.workspace.root)
    assert run(["doctor"]) == 1
    printed = capsys.readouterr()
    line = next(row for row in printed.out.splitlines() if "event log" in row)
    assert line.startswith("[fail] event log") and line.removeprefix("[fail] event log").strip()
    assert "'track'" not in printed.out + printed.err


def test_a_work_a_newer_bandroom_saved_is_told_and_left_as_it_is(project, cd, capsys):
    """The song after an update, met by a Bandroom that was not updated (here: its work format raised by one). The
    doctor, an export and the MCP server started before it, on a read, an edit and each operation requiring that work, all
    tell it (WORK_NEWER) with what to do, and works/ keeps every file and byte."""
    ws = project.workspace
    work = _file(ws.works_dir) / works.FIRST_FILE
    cd(ws.root)
    server = create_server(EventStore.open(ws), ws)  # the MCP server, started while the work was this Bandroom's
    payload(call(server, "get_state"))  # and it read the song then
    assert payload(call(server, "save_point", {"name": "saved"}))["save_point"]["name"] == "saved"
    with host.Db.open(work) as conn:
        conn.script(f"PRAGMA user_version = {db.FORMAT + 1}")
    before = work.read_bytes()
    assert run(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "[fail] event log" in out and "was saved by a newer Bandroom" in out and "Ask the person to update Bandroom" in out
    assert run(["export"]) == 1
    printed = capsys.readouterr()
    assert printed.err.startswith("error: WORK_NEWER:") and "\nhint: " in printed.err and printed.out == ""
    calls = {"get_state": {}, "set_song_info": {"title": "Lost"}, "get_save_points": {}, "save_point": {"name": "more"}, "open_work": {"file": work.name}, "copy_work": {"file": "other.bandroom"}}
    for name, args in calls.items():
        failure = error(call(server, name, args))
        assert failure["code"] == "WORK_NEWER" and "Ask the person to update Bandroom" in failure["hint"], name
    assert work.read_bytes() == before
    assert sorted(path.name for path in work.parent.iterdir()) == [works.FIRST_FILE]
    assert not _file(ws.exports_dir / "song.mid").exists()


def test_a_refused_init_leaves_nothing_and_can_be_run_again(tmp_path, cd, capsys):
    root = tmp_path / "song"
    root.mkdir()
    cd(root)
    assert run(["init", "--key", "H"]) == 1
    assert "BAD_KEY" in capsys.readouterr().err
    assert list(root.iterdir()) == []  # the song is checked before anything is made
    assert run(["init", "--key", "B"]) == 0


def test_export_errors_are_clear(project, cd, capsys):
    root = project.workspace.root
    cd(root)
    assert run(["export", "-o", str(root / "exports")]) == 1  # a folder, not a file
    assert "EXPORT_FAILED" in capsys.readouterr().err
    assert run(["export", "-o", "../elsewhere.mid"]) == 1
    err = capsys.readouterr().err
    assert "OUTSIDE_PROJECT" in err and str(root / "exports" / "song.mid") in err


def test_an_init_that_cannot_write_a_file_leaves_no_project(tmp_path, cd, capsys):
    root = tmp_path / "song"
    root.mkdir()
    cd(root)
    (root / "AGENTS.md").write_text(f"{GUIDE_BEGIN}\n", encoding="utf-8")  # a section begun and never ended: init will not write into it
    assert run(["init"]) == 1
    assert "GUIDE_MARKERS" in capsys.readouterr().err
    assert sorted(path.name for path in root.iterdir()) == ["AGENTS.md"]  # no project folders, no work
    (root / "AGENTS.md").unlink()
    assert run(["init"]) == 0 and (root / "AGENTS.md").is_file()
    assert not (root / "exports/song.mid").exists()  # init writes no MIDI file
