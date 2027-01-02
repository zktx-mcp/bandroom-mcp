"""The common audio output: what the tool ``listen`` gives in its answer only, with nothing of it kept, and the
finished song's WAV file (the tool ``export_wav``, the studio's download), refused while the song is not ready. The
engine's part is left out here (``silence``, ``recorded``): the output the song processor makes, the same bytes on every path, and
an engine failure, are checked where the engine runs (``tests/waiting/listening.py``, whose helpers these tests
share)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from time import monotonic

import pytest

from bandroom import listening
from bandroom.server import create_server
from bandroom.core.events import EventStore
from bandroom.core import exports
from bandroom.core.held import Held
from bandroom.engine import keep_mutes

from .authority_support import request, start
from .conftest import call, error, payload, person_answers, tool
from .test_singing import write_lead
from .waiting.listening import given, refused

pytestmark = pytest.mark.usefixtures("engine_not_run")


def _file(path) -> Path:
    """A path of the project as this computer's file."""
    return Path(str(path))


def silence(monkeypatch, frames, then=None):
    """The engine's part left out: ``frames`` frames of silence, made after ``then`` if any."""

    async def made(ws, played, start, end, *, sung=(), mute=None):
        if then:
            then()
        return frames, bytes(8 * frames), []

    monkeypatch.setattr(listening, "common_audio", made)


def not_made(monkeypatch, why):
    """The engine's part must not be asked for: a call fails the test."""
    monkeypatch.setattr(listening, "common_audio", lambda *args, **kwargs: pytest.fail(why))


def recorded(monkeypatch, session):
    """The engine's run of the song of ``write_lead``, as the output reads it (``Held.needs``): the notes that need the
    sound that cannot be played are the Vocal track's own, as it alone plays on its channel. Without this the run is one
    that failed (``conftest.engine_not_run``), which tells nobody's notes."""
    vocal = session["store"].state["tracks"]["Vocal"]["id"]

    async def held(ws, state, played, *, deadline=None):
        assert [entry["track_id"] for entry in played.lacking] == [vocal]
        return Held(played.revision, played.id, played.banks, lacking=played.lacking, needs=frozenset({(0, vocal)}))

    monkeypatch.setattr(listening, "held", held)


def switched_off(session, *rows):
    """The mute settings ``rows`` ({track: its id, muted}) kept with the work, as the person's M keeps them."""
    store = session["store"]
    assert keep_mutes(session["ws"], store, monotonic() + 60, store.state["revision"], list(rows)) is not None


def ready(session):
    """The song of ``write_lead`` with what is not ready in it switched off: the Vocal track, whose sound was chosen
    with no soundfont to play from, switched off by the person; the vocal track lead, not rendered, as it starts."""
    write_lead(session["store"])
    vocal = session["store"].state["tracks"]["Vocal"]["id"]
    switched_off(session, {"track": vocal, "muted": True})


def test_an_output_is_given_in_its_answer_only(project, empty, monkeypatch):
    """Each answer carries its own audio and the work it was made from; nothing of it is kept, and the studio serves
    no list or replay of outputs, and no setting for it. A new project says where the audio goes; the setting an older
    Bandroom kept in a project is neither read nor removed."""
    ws = empty["ws"]
    assert project.listening == listening.NOTICE and not (_file(ws.dot) / "listening").exists()
    start(empty, 1)
    old = _file(ws.dot) / "listening"
    old.mkdir()
    record = json.dumps({"allowed": False, "project": [int(n) for n in ws.project]})  # as an older Bandroom kept listening switched off here
    (old / "permission.json").write_text(record, encoding="utf-8")
    silence(monkeypatch, 4)
    first, data = given(tool(empty, "listen", {"bars": "1"}))
    second, same = given(tool(empty, "listen", {"bars": "1"}))
    assert same == data and first["work"] == second["work"] == empty["store"].shown["work"]
    assert [path.name for path in old.iterdir()] == ["permission.json"] and (old / "permission.json").read_text(encoding="utf-8") == record
    assert not _file(ws.exports_dir / "song.wav").exists()
    assert not list(_file(ws.exports_dir).iterdir())
    for path in ("listening", "listening/output?output_id=1"):
        status, answer, _ = request(empty, path)
        assert (status, json.loads(answer)["error"]["code"]) == (404, "NOT_FOUND")
    assert request(empty, "listening", {"allowed": True})[0] == 405
    assert "listening" not in json.loads(request(empty, "status")[1])


def test_audio_is_given_only_while_the_folder_holds_the_project_it_was_made_in(empty, tmp_path, monkeypatch):
    """Projects swapped while the audio was made: it is not given for the folder's project now, also when what the
    agent has seen cannot be read there and the answer is made without it (``Output.release``)."""
    ws = empty["ws"]
    start(empty, 1)
    copy = tmp_path / "copy"
    shutil.copytree(str(ws.root), copy)
    root = _file(ws.root)

    def swapped():
        root.rename(tmp_path / "aside")
        copy.rename(root)

    silence(monkeypatch, 4, then=swapped)
    refused(tool(empty, "listen", {"bars": "1"}), "PROJECT_REPLACED")


def test_reference_audio_uses_its_own_mutes_and_rechecks_the_work_before_release(empty, monkeypatch):
    ready(empty)
    recorded(monkeypatch, empty)
    ws = empty["ws"]
    client = create_server(empty["store"], ws)
    original = payload(call(client, "join"))["work"]
    file = "Reference.bandroom"
    payload(call(client, "copy_work", {"file": file}))
    reference = EventStore.open(ws, file=file)
    reference.append("human", "work_lock_set", {"work_locked": True})
    lead = reference.state["tracks"]["lead"]["id"]
    switched_off({"store": reference, "ws": ws}, {"track": lead, "muted": False})
    silence(monkeypatch, 4)
    args = {"bars": "1", "file": file}
    said, _ = given(call(client, "listen", args))
    assert (said["file"], said["work"], said["muted"]) == (file, reference.work.id, ["Vocal"])
    done = payload(call(client, "export_wav"))
    assert (done["file"], done["work"], done["muted"]) == (original["file"], original["id"], ["Vocal", "lead"])
    path = _file(ws.works_dir / file)

    def replace():
        saved = path.rename(path.with_name("aside"))
        path.write_bytes(saved.read_bytes())

    silence(monkeypatch, 4, then=replace)
    refused(call(client, "listen", args), "WORK_REPLACED")


def test_the_finished_song_waits_for_what_play_waits_for_and_is_one_file_on_every_path(empty, monkeypatch, dialogs):
    """Refused, with what it names and nothing made, while a track switched on cannot be played or a vocal track
    switched on has no render; listening plays the rest, leaves the vocal track out and says its line. Once they are
    switched off, the tool puts the file in the project and answers with no audio, and the studio serves it as WAV with
    its revision. That the bytes are the song as Play plays it, the same on every path, is checked where the engine runs
    (``tests/waiting/listening.py``)."""
    store, ws = empty["store"], empty["ws"]
    write_lead(store)
    recorded(monkeypatch, empty)
    lead = store.state["tracks"]["lead"]["id"]
    switched_on = {"track": lead, "muted": False}  # a vocal track starts off: the person switches it on to hear it
    switched_off(empty, switched_on)
    not_made(monkeypatch, "made for a song not ready")
    instrument = error(tool(empty, "export_wav"))
    assert (instrument["code"], [(entry["track"], entry["needed_by"]) for entry in instrument["affected"]]) == ("NO_SOUNDFONT", [("Vocal", ["Vocal"])])
    switched_off(empty, {"track": store.state["tracks"]["Vocal"]["id"], "muted": True})
    part = error(tool(empty, "export_wav"))
    assert part["code"] == "VOCALS_NOT_RENDERED" and "lead: not rendered" in part["message"] and "Sing" in part["hint"]
    assert part["affected"] == [{"track": "lead", "line": "none", "needs": []}]
    assert error(tool(empty, "export_wav", {"bars": "2"}))["affected"] == part["affected"]
    status, answer, _ = request(empty, "song.wav")
    assert (status, json.loads(answer)["error"]["message"]) == (400, part["message"])
    assert not _file(ws.exports_dir / "song.wav").exists()
    silence(monkeypatch, 4)
    said, _ = given(tool(empty, "listen", {"bars": "1"}))
    assert (said["muted"], said["vocals"], said["sung"]) == (["Vocal"], [{"track": "lead", "line": "none"}], [])

    switched_off(empty, {**switched_on, "muted": True})
    named = error(tool(empty, "export_wav", {"bars": "2", "tracks": ["lead"]}))
    assert named["code"] == "VOCALS_NOT_RENDERED" and named["affected"] == part["affected"]
    assert error(tool(empty, "export_wav", {"tracks": ["Vocal"]}))["affected"] == instrument["affected"]
    result = tool(empty, "export_wav")
    done = payload(result)
    assert [c["type"] for c in result["content"]] == ["text"]  # the file is in the project, not in the answer
    assert (done["path"], done["warnings"], done["bars"], done["muted"]) == (str(ws.exports_dir / "song.wav"), [], "1-5", ["Vocal", "lead"])
    assert (done["tracks"], done["excluded"]) == (["Piano", "Drums"], [])
    assert _file(ws.exports_dir / "song.wav").exists() and not dialogs
    status, _, headers = request(empty, "song.wav")
    assert (status, headers["Content-Type"], headers["X-Revision"]) == (200, "audio/wav", str(done["revision"]))


def test_invalid_wav_scope_never_reaches_audio_or_replacement(empty, monkeypatch, dialogs):
    ready(empty)
    common = _file(empty["ws"].exports_dir / "song.wav")
    common.write_bytes(b"theirs")
    not_made(monkeypatch, "made for an invalid scope")
    for args, code in (({"bars": "4-6"}, "BAD_ARGUMENT"), ({"tracks": []}, "BAD_ARGUMENT"),
                       ({"tracks": ["lead", "gone"]}, "TRACK_MISSING")):
        assert error(tool(empty, "export_wav", args))["code"] == code
    assert not dialogs and common.read_bytes() == b"theirs"


def test_a_file_there_is_replaced_only_when_the_person_says_so_asked_once_the_song_is_made(empty, monkeypatch, dialogs):
    """As the MIDI file: the person is asked, and only Replace replaces it. Making the song takes none of their time to
    answer: here it takes a whole call's time, and they are still given all of theirs."""
    ready(empty)
    recorded(monkeypatch, empty)
    common =_file(empty["ws"].exports_dir / "song.wav")
    common.write_bytes(b"theirs")
    real, later = monotonic, [0.0]
    for module in (listening, exports):
        monkeypatch.setattr(module, "monotonic", lambda: real() + later[0])
    silence(monkeypatch, 4, then=lambda: later.__setitem__(0, later[0] + exports.CALL_SECONDS))
    person_answers(monkeypatch, dialogs, returncode=1, stdout=b"", stderr=b"User canceled. (-128)")
    assert "the person chose Cancel" in error(tool(empty, "export_wav", {"bars": "2", "tracks": ["Piano"]}))["message"]
    assert common.read_bytes() == b"theirs"
    assert int(dialogs[-1][-1]) >= exports.CALL_SECONDS - exports.ASK_MARGIN - 1
    person_answers(monkeypatch, dialogs)
    done = payload(tool(empty, "export_wav"))
    assert dialogs[-1][-2] == str(done["revision"]) and common.read_bytes() == request(empty, "song.wav")[1] != b"theirs"
