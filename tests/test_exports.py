"""An export writes a MIDI file only when asked, of one state, and replaces a file already there only when the person
says so; and every answer to an agent tells what others changed since its last one, once. The person's answer is the
dialog's, as ``host.run`` reports it (``exports.run_dialog``, stood in for by ``conftest.person_answers``)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from bandroom import host, works
from bandroom.core import exports, history
from bandroom.core.answers import answer_text
from bandroom.core.events import EventStore
from bandroom.core.exports import export_project
from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes
from bandroom.server import create_server
from bandroom.workspace import Workspace, keep_seen, read_json, seen_revisions, write_json

from .conftest import call, error, finished, payload, person_answers, tool


def _file(path) -> Path:
    """A path of the project as this computer's file."""
    return Path(str(path))


def exported(session) -> dict:
    """An export of the latest state to exports/song.mid (``export_project``), run to its end."""
    return finished(export_project(session["store"], session["ws"]))


def answered_after(monkeypatch, shown, meanwhile, stdout=b"Replace\n"):
    """The person answers the replace dialog after ``meanwhile`` has happened, while it was shown."""

    async def answered(command, timeout):
        shown.append(command)
        meanwhile()
        return host.Ran(0, None, False, stdout, "")

    monkeypatch.setattr(exports, "run_dialog", answered)


def refused(session, **kwargs) -> dict:
    with pytest.raises(BandroomError) as exc:
        finished(export_project(session["store"], session["ws"], **kwargs))
    return exc.value.to_dict()


def leftovers(folder, name="song.mid") -> list[str]:
    return [p.name for p in _file(folder).iterdir() if p.name.startswith(f".{name}.")]


# --- asking the person --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr", "reason"),
    [
        (0, b"Replace\n", b"", None),
        (1, b"", b"execution error: User canceled. (-128)\n", "the person chose Cancel"),
        (0, b"gave up\n", b"", "the person did not answer in time"),
        (1, b"", b"execution error: No user interaction allowed. (-1713)\n", "the person could not be asked on this computer"),
        (1, b"Replace\n", b"", "the person could not be asked on this computer"),  # only a clean Replace is consent
        (0, b"Cancel\n", b"", "the person could not be asked on this computer"),
    ],
)
def test_only_the_person_choosing_replace_allows_it(project, monkeypatch, dialogs, returncode, stdout, stderr, reason):
    person_answers(monkeypatch, dialogs, stdout=stdout, returncode=returncode, stderr=stderr)
    assert finished(exports.confirm_replace("song.bandroom", project.workspace.exports_dir / "song.mid", 7, 30)) == reason
    assert len(dialogs) == 1


def test_no_answer_and_no_dialog_are_refusals(project, monkeypatch, dialogs):
    entry = project.workspace.exports_dir / "song.mid"
    assert finished(exports.confirm_replace("song.bandroom", entry, 7, 30)) == "the person could not be asked on this computer"  # osascript fails to start

    async def waits(command, timeout):  # the dialog still up when its time ran out: the host stops it
        dialogs.append(command)
        return host.Ran(None, "SIGTERM", True, b"", "")

    monkeypatch.setattr(exports, "run_dialog", waits)
    assert finished(exports.confirm_replace("song.bandroom", entry, 7, 30)) == "the person did not answer in time"
    shown = len(dialogs)
    assert finished(exports.confirm_replace("song.bandroom", entry, 7, 0)) == "no time was left to ask the person" and len(dialogs) == shown


def test_the_dialog_names_the_file_only_as_an_argument(project):
    entry = project.workspace.root / 'a" & (do shell script "touch x") & ".mid'
    command = exports.dialog_command("take.bandroom", entry, 12, 30)
    assert command[0] == exports.OSASCRIPT == "/usr/bin/osascript"
    script = command[1:-4]
    assert script == [part for line in exports.DIALOG_SCRIPT for part in ("-e", line)]  # the script is fixed
    assert command[-4:] == ["take.bandroom", str(entry), "12", "30"]
    assert 'default button "Cancel"' in "".join(exports.DIALOG_SCRIPT) and 'cancel button "Cancel"' in "".join(exports.DIALOG_SCRIPT)


# --- writing the file ---------------------------------------------------------------------------------------------


def test_a_free_name_is_written_without_asking_and_a_file_there_is_kept_unless_replaced(song, monkeypatch, dialogs):
    common = _file(song["ws"].exports_dir / "song.mid")
    first = payload(tool(song, "export_midi"))
    assert not dialogs and common.read_bytes() == export_bytes(song["store"].state_at(first["revision"])).data
    song["store"].append("human", "track_updated", {"track": "Piano", "mix": {"volume": 30}})
    kept = common.read_bytes()
    # No one can be asked here (the tests' stand-in): the file stays as it was.
    no = error(tool(song, "export_midi"))
    assert no["code"] == "EXPORT_FAILED" and "could not be asked" in no["message"] and no["where"] == str(common)
    assert common.read_bytes() == kept and len(dialogs) == 1 and not leftovers(common.parent)
    person_answers(monkeypatch, dialogs, returncode=1, stdout=b"", stderr=b"User canceled. (-128)")
    assert "the person chose Cancel" in error(tool(song, "export_midi"))["message"] and common.read_bytes() == kept
    person_answers(monkeypatch, dialogs)
    done = payload(tool(song, "export_midi"))
    assert done["revision"] == song["store"].latest_revision()
    assert dialogs[-1][-4:-1] == ["song.bandroom", str(common), str(done["revision"])]
    assert common.read_bytes() == export_bytes(song["store"].state).data != kept and not leftovers(common.parent)


def test_a_folder_at_the_name_is_refused_without_asking(song, dialogs):
    common = _file(song["ws"].exports_dir / "song.mid")
    common.mkdir()
    assert "is a folder" in refused(song)["message"] and not dialogs and common.is_dir()


def test_all_works_and_a_numbered_backup_are_never_replaced_nor_asked_about(song, monkeypatch, dialogs):
    ws, store = song["ws"], song["store"]
    person_answers(monkeypatch, dialogs)  # whoever is asked would choose Replace
    folder = _file(ws.works_dir)
    works.copy_work(ws, "second.bandroom", None, target=store.work)
    store = EventStore.open(ws, file=works.FIRST_FILE)
    song = {**song, "store": store}
    (folder / "001.before the bridge.bak").write_bytes(b"saved earlier")
    (_file(ws.root) / "linked").symlink_to(folder, target_is_directory=True)
    names = [works.FIRST_FILE, "second.bandroom", "001.before the bridge.bak", *([works.FIRST_FILE.upper()] if (folder / works.FIRST_FILE.upper()).exists() else [])]
    held = {name: (folder / name).read_bytes() for name in names}
    for name in names:
        for out in (ws.works_dir / name, ws.root / "linked" / name):
            no = refused(song, out=out)
            assert no["code"] == "EXPORT_FAILED" and "was not replaced" in no["message"], out
    assert not _file(ws.dot / "active.json").exists()
    assert not dialogs and {name: (folder / name).read_bytes() for name in names} == held
    # Another file the person keeps in works/ is asked about, as anywhere else.
    (folder / "sketch.mid").write_bytes(b"theirs")
    finished(export_project(store, ws, out=ws.works_dir / "sketch.mid"))
    assert len(dialogs) == 1 and (folder / "sketch.mid").read_bytes() == export_bytes(store.state).data


def test_a_file_put_at_a_free_name_meanwhile_is_kept(song, monkeypatch, dialogs):
    common = _file(song["ws"].exports_dir / "song.mid")
    stage = exports.staged_bytes

    def staged_then_taken(folder, name, data, **options):
        staged = stage(folder, name, data, **options)
        common.write_bytes(b"another export, first")  # another export, or the person, puts a file there
        return staged

    monkeypatch.setattr(exports, "staged_bytes", staged_then_taken)
    out = refused(song)
    assert out["code"] == "EXPORT_FAILED" and "another file was put there meanwhile" in out["message"]
    assert common.read_bytes() == b"another export, first" and not dialogs and not leftovers(common.parent)


def test_a_file_changed_while_the_person_was_asked_is_left_as_it_is_now(song, monkeypatch, dialogs):
    common = _file(song["ws"].exports_dir / "song.mid")
    exported(song)
    answered_after(monkeypatch, dialogs, lambda: common.write_bytes(b"edited while the dialog was up"))
    assert "changed while the person was asked" in refused(song)["message"]
    assert common.read_bytes() == b"edited while the dialog was up" and not leftovers(common.parent)


def test_a_folder_that_holds_another_project_once_the_person_answers_gets_no_file(song, monkeypatch, dialogs, tmp_path):
    """Projects swapped while the person was asked: nothing of the song read is put into the folder's project now, not
    even a temporary file, whatever the answer."""
    root = _file(song["ws"].root)
    exported(song)
    copy = tmp_path / "copy"
    shutil.copytree(root, copy)
    (copy / "exports/song.mid").write_bytes(b"the other project's export")

    def swapped():
        root.rename(tmp_path / "aside")
        copy.rename(root)

    answered_after(monkeypatch, dialogs, swapped)
    monkeypatch.setattr(exports, "staged_bytes", lambda *args, **kwargs: pytest.fail("this song's bytes staged in another project's folder"))
    out = refused(song)
    assert out["code"] == "PROJECT_REPLACED" and out["where"] == "project" and len(dialogs) == 1
    assert (root / "exports/song.mid").read_bytes() == b"the other project's export" and not leftovers(root / "exports")


def test_of_two_exports_asked_about_one_file_the_one_answered_second_does_not_replace_the_first(song, monkeypatch, dialogs):
    store, ws = song["store"], song["ws"]
    common = _file(ws.exports_dir / "song.mid")
    exported(song)
    store.append("human", "track_updated", {"track": "Piano", "mix": {"volume": 30}})

    def the_other_export_first():
        if len(dialogs) == 1:  # while this one is asked, another is asked about the same file and answered first
            exported(song)

    answered_after(monkeypatch, dialogs, the_other_export_first)
    placed = []
    rename = host.rename

    def replace(source, target):  # the host's rename, counted: what puts a file in place over another
        placed.append(str(target))
        rename(source, target)

    with monkeypatch.context() as watch:
        watch.setattr(host, "rename", replace)
        assert "changed while the person was asked" in refused(song)["message"]
    assert len(dialogs) == 2 and placed == [str(common)]  # the other one replaced the file; this one did not
    assert common.read_bytes() == export_bytes(store.state).data and not leftovers(common.parent)


def test_the_answer_gives_the_revision_the_file_holds(song, monkeypatch, dialogs):
    store = song["store"]
    exported(song)
    asked_at = store.latest_revision()
    answered_after(monkeypatch, dialogs, lambda: store.append("human", "track_updated", {"track": "Piano", "mix": {"volume": 30}}))
    done = payload(tool(song, "export_midi"))
    assert done["revision"] == asked_at < store.latest_revision() and dialogs[-1][-2] == str(asked_at)
    assert _file(song["ws"].exports_dir / "song.mid").read_bytes() == export_bytes(store.state_at(asked_at)).data != export_bytes(store.state).data


def test_exports_stay_in_the_project_through_a_linked_folder_and_a_linked_file(song, monkeypatch, dialogs, tmp_path):
    ws = song["ws"]
    root, common = _file(ws.root), _file(ws.exports_dir / "song.mid")
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "linked").symlink_to(outside)
    out = refused(song, out=ws.root / "linked" / "song.mid")
    assert out["code"] == "OUTSIDE_PROJECT" and list(outside.iterdir()) == [] and not dialogs
    # A link at the name is the entry the person is asked about, and it is what is replaced: what it pointed to is not.
    (outside / "theirs.mid").write_bytes(b"theirs")
    common.symlink_to(outside / "theirs.mid")
    person_answers(monkeypatch, dialogs)
    exported(song)
    assert not common.is_symlink() and (outside / "theirs.mid").read_bytes() == b"theirs"


def test_no_time_left_to_ask_is_a_refusal_without_a_dialog(song, monkeypatch, dialogs):
    exported(song)
    monkeypatch.setattr(exports, "CALL_SECONDS", exports.ASK_MARGIN)
    assert "no time was left" in refused(song)["message"] and not dialogs


# --- what others changed ------------------------------------------------------------------------------------------


def told(answer) -> list[tuple[str, str]]:
    return [(c["author"], c["type"]) for c in answer.get("changes_by_others", {}).get("changes", [])]


def test_a_refusal_to_the_agent_carries_the_news_and_a_refusal_to_no_one_does_not(song):
    store = song["store"]
    client = create_server(store, song["ws"])
    payload(call(client, "get_state"))  # the first answer tells nothing and begins from here
    store.append("human", "track_updated", {"track": "Piano", "style": "airy"})
    gone = Workspace(song["ws"].root, ("0", "0"))  # a project the folder no longer holds: no call to its server has a caller
    stranger = error(call(create_server(EventStore.open(gone), gone), "get_state"))
    assert stranger["code"] == "PROJECT_REPLACED" and "changes_by_others" not in stranger
    wrong = error(call(client, "get_state", {"detail": "bogus"}))
    assert wrong["code"] == "BAD_ARGUMENT" and told(wrong) == [("human", "track_updated")]
    assert told(payload(tool(song, "get_state"))) == []  # told once


def test_a_change_recorded_after_the_answer_was_read_is_told_next_time(song, monkeypatch):
    store = song["store"]
    payload(tool(song, "get_state"))
    store.append("human", "track_updated", {"track": "Piano", "style": "airy"})
    tell = history.changes_by_others
    late = []

    def then_a_memo(*args):
        news = tell(*args)
        if not late:  # another process records a memo calling the agent once this answer's state was read
            late.append(store.append("human", "tag_created", {"tag": "late", "location": None, "text": "@ai.main after the read"}))
        return news

    monkeypatch.setattr(history, "changes_by_others", then_a_memo)
    assert told(payload(tool(song, "get_state"))) == [("human", "track_updated")]
    news = payload(tool(song, "get_state"))["changes_by_others"]["changes"]
    assert [(c["revision"], c.get("mentions_you")) for c in news] == [(late[0].revision, True)]


def test_news_not_kept_as_told_is_told_again(song, monkeypatch):
    store = song["store"]
    payload(tool(song, "get_state"))
    store.append("human", "track_updated", {"track": "Piano", "style": "airy"})
    def full_disk(*args):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as failing:
        failing.setattr("bandroom.mcp_tools.keep_seen", full_disk)
        assert told(payload(tool(song, "get_state"))) == [("human", "track_updated")]
    assert told(payload(tool(song, "get_state"))) == [("human", "track_updated")]
    assert told(payload(tool(song, "get_state"))) == []
    # An answer that could not be made was not told: the failure answered in its place carries the news.
    store.append("human", "track_updated", {"track": "Piano", "style": "dry"})
    unmade = []

    def once_unmade(body):
        if not unmade:
            unmade.append(body)
            raise TypeError("not JSON")
        return answer_text(body)

    with monkeypatch.context() as failing:
        failing.setattr("bandroom.mcp_tools.answer_text", once_unmade)
        refused = error(tool(song, "get_state"))
    assert refused["code"] == "INTERNAL_ERROR" and told(refused) == [("human", "track_updated")] == told(unmade[0])
    assert told(payload(tool(song, "get_state"))) == []


def test_what_each_agent_has_seen_only_moves_forward_and_keeps_the_others(song):
    ws, store = song["ws"], song["store"]
    work = store.work.id  # what each agent has seen is of the work it was told of
    path = ws.cache_dir / "seen.json"
    second = 7
    write_json(path, {work: {"ai.main": 10, "ai.second": second}})
    with seen_revisions(ws) as seen:
        keep_seen(ws, seen, "ai.main", work, 5)  # an answer of an older state, kept after a newer one
    assert read_json(path) == {work: {"ai.main": 10, "ai.second": second}}
    with seen_revisions(ws) as seen:
        keep_seen(ws, seen, "ai.main", work, 12)
    assert read_json(path) == {work: {"ai.main": 12, "ai.second": second}}
    payload(tool(song, "get_state"))
    assert read_json(path)[work]["ai.second"] == second


def test_a_seen_file_that_cannot_be_read_is_left_as_it_is(song):
    path = _file(song["ws"].cache_dir) / "seen.json"
    path.write_text("[1, 2", encoding="utf-8")
    song["store"].append("human", "track_updated", {"track": "Piano", "style": "airy"})
    answer = payload(tool(song, "get_state"))
    assert "changes_by_others" not in answer and path.read_text(encoding="utf-8") == "[1, 2"
