"""Voicebanks and vocoders in a project's Resources/ folder, read by the server's Node reader and judged in Python, as
the tools give them: `get_voices`, and `get_state(detail="lyrics")` for the voice and vocoder a vocal track names."""

from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path

import pytest

from bandroom import host
from bandroom.core import views
from bandroom.core.events import EventStore
from bandroom.core.resources import SETTINGS

from .conftest import Session, error, payload, tool
from .conftest import resources as resources_folder
from .voicebank import ALIKE


def yaml(values: dict) -> str:
    """A YAML mapping of plain values, one per line, with a dictionaries mapping nested."""
    lines = []
    for key, value in values.items():
        if isinstance(value, dict):
            lines += [f"{key}:", *(f"  {k}: {v}" for k, v in value.items())]
        else:
            lines.append(f"{key}: {'true' if value is True else value}")
    return "\n".join(lines) + "\n"


def put(root: Path, path: str, text: str = "model bytes") -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text, encoding="utf-8")


@pytest.fixture
def banks(song: Session, tmp_path: Path) -> Session:
    """Resources/ as people fill it: a voicebank with its own vocoder, a duration model inside it and a language table
    it shares with it; a second voicebank whose model path leaves Resources/; a vocoder shared by folders and one
    written for another hop size; a broken config with a good voicebank inside its folder; and a link to a bank
    elsewhere."""
    root = resources_folder(song["ws"])
    put(root, "choir/soprano/dsconfig.yaml", yaml({
        "acoustic": "acoustic.onnx", "languages": "languages.json", "dictionaries": {"en": "dsdict-en.yaml", "ko": "dsdict-ko.yaml", "ar": "dsdict-ar.yaml"},
        "num_lang": 2, "use_lang_id": True, "vocoder": "nsf_hifigan", **ALIKE,
    }))  # fmt: skip
    put(root, "choir/soprano/acoustic.onnx")
    put(root, "choir/soprano/languages.json", '{"en": 1, "ko": 2, "ja": 3}')
    put(root, "choir/soprano/dsdur/dsconfig.yaml", yaml({"languages": "../languages.json", "dur": "dur.onnx"}))
    put(root, "choir/soprano/dsvocoder/vocoder.yaml", yaml({"model": "model.onnx", **ALIKE}))
    put(root, "choir/soprano/dsvocoder/model.onnx")
    put(root, "choir/alto/dsconfig.yaml", yaml({"acoustic": "../../../song.onnx", **ALIKE}))
    put(root.parent, "song.onnx")  # in the project, outside Resources/: not looked at
    put(root, "shared/vocoder.yaml", yaml({"model": "model.onnx", **{k: v for k, v in ALIKE.items() if k != "mel_scale"}}))  # its model is not there
    put(root, "wide/vocoder.yaml", yaml({"model": "model.onnx", **ALIKE, "hop_size": 256}))
    put(root, "wide/model.onnx")
    put(root, "broken/dsconfig.yaml", "acoustic: [not closed\n")
    put(root, "broken/inner/dsconfig.yaml", yaml({"acoustic": "acoustic.onnx", **ALIKE}))
    put(root, "broken/inner/acoustic.onnx")
    put(tmp_path, "elsewhere/bank/dsconfig.yaml", yaml({"acoustic": "acoustic.onnx"}))
    (root / "linked").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    return song


def test_get_voices_lists_what_each_bank_says_and_what_it_could_not_read(banks: Session) -> None:
    listed = payload(tool(banks, "get_voices"))
    assert listed["resources"] == "folder"
    voices = {voice.pop("voice"): voice for voice in listed["voices"]}
    # each voicebank by its own config: the one inside a broken folder is there, the duration model is not one
    assert sorted(voices) == ["broken/inner", "choir/alto", "choir/soprano"]
    assert voices["choir/soprano"] == {
        "acoustic": "file", "language_ids": ["en", "ko", "ja"], "dictionaries": ["en", "ko", "ar"], "num_lang": 2, "use_lang_id": True,
        "vocoder_name": "nsf_hifigan", "bundled_vocoder": "choir/soprano/dsvocoder", "matching_vocoders": ["choir/soprano/dsvocoder"],
    }  # fmt: skip
    # a model path that leaves Resources/ is not looked at, so nothing agrees with it
    assert (voices["choir/alto"]["acoustic"], voices["choir/alto"]["matching_vocoders"]) == ("outside", [])
    assert listed["vocoders"] == [{"vocoder": "choir/soprano/dsvocoder", "model": "file"}, {"vocoder": "shared", "model": "missing"}, {"vocoder": "wide", "model": "file"}]
    # the link is reported, not followed and not taken for nothing there
    assert listed["problems"] == [{"path": "broken/dsconfig.yaml", "problem": "invalid"}, {"path": "linked", "problem": "link"}]


def test_a_project_with_voicebanks_and_no_soundfont_lists_its_voicebanks(banks: Session) -> None:
    for soundfont in [*resources_folder(banks["ws"]).glob("*.sf2"), *resources_folder(banks["ws"]).glob("*.sf3")]:
        soundfont.unlink()  # the soundfonts go; the voicebanks and vocoders beside them stay
    error(tool(banks, "get_sounds"))  # no instrument to list
    assert [voice["voice"] for voice in payload(tool(banks, "get_voices"))["voices"]] == ["broken/inner", "choir/alto", "choir/soprano"]


SUNG_BY = ("voice", "vocoder", "lexicons")


def write(session: Session, name: str, **record) -> None:
    """The vocal track ``name`` (made when the song has none) sung with exactly what ``record`` names (set_track; any
    other choice it holds taken away), and its words as ``record`` gives them (write_lyrics, when they change)."""
    held = session["store"].state["tracks"].get(name)
    if held is None:
        payload(tool(session, "create_track", {"track": name, "kind": "vocal"}))
        held = session["store"].state["tracks"][name]
    sung = {key: record.pop(key) for key in SUNG_BY if key in record}
    changed = {key: value for key, value in sung.items() if held.get(key) != value}
    unset = [key for key in SUNG_BY if key in held and key not in sung]
    if changed or unset:
        payload(tool(session, "set_track", {"track": name, **changed, **({"unset": unset} if unset else {})}))
    words = {"text": "abc def\n", **record}
    if any(held.get(key) != words.get(key) for key in ("text", "language", "marks")):
        payload(tool(session, "write_lyrics", {"track": name, **words}))


def resources(session: Session, name: str) -> dict:
    return payload(tool(session, "get_state", {"detail": "lyrics", "track": name}))["resources"]


def test_each_vocal_track_is_told_what_is_known_of_its_voice_and_vocoder(banks: Session) -> None:
    marks = [{"from": 0, "to": 3, "language": "en"}, {"from": 4, "to": 7, "language": "fr"}]
    write(banks, "lead", voice="choir/soprano", vocoder="wide", language="ko", marks=marks)
    lead = resources(banks, "lead")
    assert lead["voice"]["language_ids"] == ["en", "ko", "ja"]  # what get_voices gives for it
    assert lead["vocoder"] == {"model": "file", "agrees": False, "settings_matched": [s for s in SETTINGS if s != "hop_size"],
                               "settings_differ": {"hop_size": [512, 256]}, "settings_unknown": [], "settings_defaulted": []}
    # the whole text's language and each mark's, by exact text in each list as written
    assert lead["languages"] == [{"language": "ko", "language_ids": True, "dictionaries": True}, {"language": "en", "language_ids": True, "dictionaries": True},
                                 {"language": "fr", "language_ids": False, "dictionaries": False}]
    # vocal tracks share a vocoder or use their own; a missing model or a setting the vocoder leaves out never agrees
    write(banks, "harmony", voice="choir/soprano", vocoder="shared")
    write(banks, "answer", voice="choir/soprano", vocoder="choir/soprano/dsvocoder", language="ar")
    assert resources(banks, "harmony")["vocoder"] == {"model": "missing", "agrees": False, "settings_matched": list(SETTINGS[:-1]), "settings_differ": {},
                                                      "settings_unknown": ["mel_scale"], "settings_defaulted": []}
    answer = resources(banks, "answer")
    assert answer["vocoder"]["agrees"] is True and answer["languages"] == [{"language": "ar", "language_ids": False, "dictionaries": True}]
    # what is not a voicebank or vocoder there says why, and only what is not there is missing
    write(banks, "far", voice="linked/bank", vocoder="choir/soprano/dsdur", language="en")
    far = resources(banks, "far")
    assert (far["voice"], far["vocoder"]) == ({"problem": "link"}, {"problem": "missing"})
    assert far["languages"] == [{"language": "en", "language_ids": None, "dictionaries": None}]
    for voice, problem in (("choir/soprano/dsdur", "not_acoustic"), ("broken", "invalid"), ("nowhere", "missing")):
        write(banks, "far", voice=voice)
        assert resources(banks, "far") == {"voice": {"problem": problem}}
    # with neither, nothing is read
    write(banks, "plain")
    assert "resources" not in payload(tool(banks, "get_state", {"detail": "lyrics", "track": "plain"}))


def test_a_setting_a_voicebank_leaves_out_holds_the_formats_own_value(banks: Session) -> None:
    root = resources_folder(banks["ws"])
    written = {key: value for key, value in ALIKE.items() if key not in ("hop_size", "mel_fmin", "mel_fmax")}
    put(root, "solo/dsconfig.yaml", yaml({"acoustic": "acoustic.onnx", "fmin": 60, "fmax": 1200, **written}))  # fmin and fmax are other keys
    put(root, "solo/acoustic.onnx")
    voices = {voice.pop("voice"): voice for voice in payload(tool(banks, "get_voices"))["voices"]}
    defaulted = ["hop_size", "mel_fmin", "mel_fmax"]
    assert voices["solo"] == {"acoustic": "file", "settings_defaulted": defaulted, "matching_vocoders": ["choir/soprano/dsvocoder"]}
    # told apart from what is written, however they compare
    write(banks, "lead", voice="solo", vocoder="wide")
    assert resources(banks, "lead")["vocoder"] == {"model": "file", "agrees": False, "settings_matched": [s for s in SETTINGS if s != "hop_size"],
                                                   "settings_differ": {"hop_size": [512, 256]}, "settings_unknown": [], "settings_defaulted": defaulted}
    # written as something else, a setting is not known: it does not hold the format's own value
    put(root, "solo/dsconfig.yaml", yaml({"acoustic": "acoustic.onnx", **written, "mel_fmin": "low"}))
    write(banks, "lead", voice="solo", vocoder="choir/soprano/dsvocoder")
    told = resources(banks, "lead")
    assert (told["vocoder"]["agrees"], told["vocoder"]["settings_unknown"], told["vocoder"]["settings_defaulted"]) == (False, ["mel_fmin"], ["hop_size", "mel_fmax"])
    assert told["voice"]["matching_vocoders"] == []


def test_a_path_is_told_as_it_stands_part_by_part(banks: Session, tmp_path: Path) -> None:
    """A config's path through a link or a file is that, not the file a shortcut of it names; a sibling's table is
    read; a refused bundled vocoder is no vocoder of the voicebank; a name held by the wrong kind is told so."""
    root = resources_folder(banks["ws"])
    put(root, "choir/alto/acoustic.onnx")
    (root / "choir/alto/sub").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    put(root, "choir/alto/dsconfig.yaml", yaml({"acoustic": "sub/../acoustic.onnx", "languages": "../soprano/languages.json", **ALIKE}))
    put(root, "choir/tenor/dsconfig.yaml", yaml({"acoustic": "acoustic.onnx", "languages": "acoustic.onnx/../languages.json", **ALIKE}))
    put(root, "choir/tenor/acoustic.onnx")
    put(root, "choir/bass/dsconfig.yaml", yaml({"acoustic": "acoustic.onnx/", "languages": "languages.json/.", **ALIKE}))  # files named as folders
    put(root, "choir/bass/acoustic.onnx")
    put(root, "choir/bass/languages.json", '{"en": 1}')
    put(root, "choir/soprano/dsvocoder/vocoder.yaml", "model: [not closed\n")
    (root / "odd/dsconfig.yaml").mkdir(parents=True)
    listed = payload(tool(banks, "get_voices"))
    voices = {voice.pop("voice"): voice for voice in listed["voices"]}
    assert (voices["choir/alto"]["acoustic"], voices["choir/alto"]["language_ids"]) == ("link", ["en", "ko", "ja"])
    assert (voices["choir/tenor"]["acoustic"], voices["choir/tenor"]["language_ids_problem"]) == ("file", "not_folder")
    assert (voices["choir/bass"]["acoustic"], voices["choir/bass"]["language_ids_problem"]) == ("not_folder", "not_folder")
    assert "bundled_vocoder" not in voices["choir/soprano"] and voices["choir/soprano"]["matching_vocoders"] == []
    assert {"path": "choir/soprano/dsvocoder/vocoder.yaml", "problem": "invalid"} in listed["problems"]
    assert {"path": "odd/dsconfig.yaml", "problem": "not_file"} in listed["problems"]
    write(banks, "lead", voice="choir/soprano", vocoder="choir/soprano/dsvocoder")
    lead = resources(banks, "lead")
    assert "bundled_vocoder" not in lead["voice"] and lead["vocoder"] == {"problem": "invalid"}
    for voice, problem in (("odd", "not_file"), ("choir/soprano/acoustic.onnx", "not_folder"), ("choir/soprano/acoustic.onnx/x", "not_folder")):
        write(banks, "lead", voice=voice)
        assert resources(banks, "lead") == {"voice": {"problem": problem}}


def test_resources_that_cannot_be_listed_are_unreadable_not_missing(banks: Session) -> None:
    write(banks, "lead", voice="choir/soprano", vocoder="wide")
    root = resources_folder(banks["ws"])
    root.chmod(0o300)  # it can be passed through, not listed
    try:
        listed = payload(tool(banks, "get_voices"))
        chosen = resources(banks, "lead")
    finally:
        root.chmod(0o755)
    assert (listed["voices"], listed["problems"]) == ([], [{"path": "", "problem": "unreadable"}])
    assert chosen == {"voice": {"problem": "unreadable"}, "vocoder": {"problem": "unreadable"}}


def test_a_project_put_in_the_folder_while_resources_are_read_is_not_read_for_this_one(banks: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    write(banks, "lead", voice="choir/soprano")
    dot = Path(str(banks["ws"].dot))  # the project is known by its .bandroom folder
    kept = dot.with_name("opened.bandroom")
    swapped_at = []

    def another_project_first(where: str) -> None:
        if not swapped_at:
            swapped_at.append(where)
            os.replace(dot, kept)  # the opened project moves away, another takes its place, after the call was identified
            shutil.copytree(kept, dot)

    def put_back() -> None:
        if kept.exists():
            shutil.rmtree(dot)
            os.replace(kept, dot)

    # replaced as Resources/ is read (the host's reader): the lyrics of the opened log are told, nothing the reader found
    engine_read = host.engine_read

    def reading(reader, job):
        if reader == "resources":
            another_project_first("resources")
        return engine_read(reader, job)

    monkeypatch.setattr(host, "engine_read", reading)
    try:
        read = payload(tool(banks, "get_state", {"detail": "lyrics", "track": "lead"}))
    finally:
        put_back()
    monkeypatch.setattr(host, "engine_read", engine_read)
    assert swapped_at == ["resources"] and read["line"] == "none"
    assert (read["text"], read["voice"], read["resources_unavailable"]["code"]) == ("abc def\n", "choir/soprano", "PROJECT_REPLACED")
    assert "resources" not in read
    # replaced as the work is read (its own store), before: neither the folder's work nor its Resources/ is told, the
    # lyrics still are
    swapped_at.clear()
    work_job = EventStore.work_job

    def working(store, job, data=None):
        another_project_first("work")
        return work_job(store, job, data)

    monkeypatch.setattr(EventStore, "work_job", working)
    try:
        read = payload(tool(banks, "get_state", {"detail": "lyrics", "track": "lead"}))
    finally:
        put_back()
    assert swapped_at == ["work"] and (read["text"], read["line"], read["work_unavailable"]["code"]) == ("abc def\n", "unreadable", "PROJECT_REPLACED")
    assert read["resources_unavailable"]["code"] == "PROJECT_REPLACED" and "resources" not in read


@pytest.mark.parametrize("child", ["not launched", "not understood"])
def test_a_reader_that_fails_takes_nothing_from_the_lyrics(banks: Session, monkeypatch: pytest.MonkeyPatch, child: str) -> None:
    write(banks, "lead", voice="choir/soprano")

    def failed(reader, job):  # the host's reader of Resources/: not started, or its answer not one the host reads
        if child == "not launched":
            raise OSError(errno.ENOEXEC, "Exec format error")
        raise host.HostError("The reader's answer is not JSON")

    monkeypatch.setattr(host, "engine_read", failed)
    assert error(tool(banks, "get_voices"))["code"] == "ENGINE_FAILED"
    read = payload(tool(banks, "get_state", {"detail": "lyrics", "track": "lead"}))
    assert (read["text"], read["voice"], read["resources_unavailable"]["code"]) == ("abc def\n", "choir/soprano", "ENGINE_FAILED")
    assert "resources" not in read
    assert views.lyrics_view(banks["store"].state, "lead")["voice"] == "choir/soprano"  # a read that does not ask reads nothing
