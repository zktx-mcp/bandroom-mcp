"""Rendering a vocal track whole in the studio: the request the page renders it with (``/api/sing``, decided in
``core.singing``) from the files the Node reader reads for the track's voice, vocoder and lexicons; each model's bytes
as that answer named them (``/api/sing/model``); each phrase's next step from what its models predicted
(``/api/sing/phrases``); the track's one waveform, kept only as the request the page rendered (``/api/sing/render``);
and an agent's sing request, asked with the tool sing and claimed by one page (``/api/sing/claim``). The page's own
run of the models (ONNX Runtime Web) is not run here."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import struct
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import urlencode

import pytest

from bandroom.core import singing
from bandroom.core.events import EventStore, utc_now
from bandroom.core.vocals import CLAIMED, FINISHED, WITHDRAWN, Work, given, vocals
from bandroom.engine import TIMEOUT_S, ask_sing, render_evidence, sing_step, sing_steps, work_read
from bandroom.errors import BandroomError
from bandroom.export.smf import sending
from bandroom.studio.server import Studio

from .conftest import Session, payload, post, request, resources, tool
from .test_lyrics import vocal, with_melody, write
from .voicebank import (  # noqa: F401  (the test voicebank, kept where the checks that wait on the host read it too)
    ACOUSTIC_PHONEMES, ALIKE, CONFIGS, MODELS, SPEAKERS, TABLES, VARIANCE_PHONEMES, observed, put_bank, sha,
)

# The song read (/api/song) runs the engine for what the synthesizer holds, a wait on the host: not run here, and not what
# these tests check (tests/waiting checks it).
pytestmark = pytest.mark.usefixtures("engine_not_run")

# The melody of test_lyrics (section A: C4 D4 E4 F4 a quarter each, then G4 a half, at 96 BPM), sung as three
# syllables, the last held over E4 and F4; G4 is not sung. The notes follow one another: one phrase.
PIECES = [("la ", [1]), ("li ", [2]), ("lu\n", [3, 4])]
# The same words with a rest between notes 1 and 3: two phrases.
SPLIT = [("la ", [1]), ("li ", [3]), ("lu\n", [4])]
MARKS = [{"from": 0, "to": 2, "hint": "en/aa"}, {"from": 3, "to": 5, "hint": "en/iy"}, {"from": 6, "to": 8, "hint": "en/uw"}]

# A duration model in the voicebank's dsdur folder, as the Node reader tells it (``with_duration``).
DURATION_PHONEMES = {"SP": 0, "en/s": 1, "en/ah": 2, "en/n": 3, "ko/a": 4}


def with_duration(read: dict[str, Any]) -> dict[str, Any]:
    """``read`` with a duration model in the voicebank's dsdur folder, with its own tables and no speaker."""
    def model(name: str) -> dict[str, Any]:
        return {"path": f"singer/dsdur/{name}.onnx", "sha256": sha(name.encode()), "size": len(name)}

    read["configs"]["duration"] = {
        "path": "singer/dsdur", "file": "dsconfig.yaml", "sha256": "5" * 64,
        "content": {"linguistic": "linguistic.onnx", "dur": "dur.onnx", "phonemes": "phonemes.json", "languages": "languages.json", "hidden_size": 4,
                    "sample_rate": 44100, "hop_size": 512, "use_lang_id": True},
        "files": {"linguistic": model("linguistic"), "dur": model("dur"),
                  "phonemes": {"path": "singer/dsdur/phonemes.json", "sha256": "6" * 64, "table": DURATION_PHONEMES},
                  "languages": {"path": "singer/dsdur/languages.json", "sha256": "7" * 64, "table": {"en": 1, "ko": 2}}},
    }
    return read


def with_pitch(read: dict[str, Any]) -> dict[str, Any]:
    """``read`` with a pitch model in the voicebank's dspitch folder, with its own tables and no speaker."""
    def model(name: str) -> dict[str, Any]:
        return {"path": f"singer/dspitch/{name}.onnx", "sha256": sha(f"pitch {name}".encode()), "size": len(name)}

    read["configs"]["pitch"] = {
        "path": "singer/dspitch", "file": "dsconfig.yaml", "sha256": "8" * 64,
        "content": {"linguistic": "linguistic.onnx", "pitch": "pitch.onnx", "phonemes": "phonemes.json", "languages": "languages.json", "hidden_size": 4,
                    "sample_rate": 44100, "hop_size": 512, "use_lang_id": True},
        "files": {"linguistic": model("linguistic"), "pitch": model("pitch"),
                  "phonemes": {"path": "singer/dspitch/phonemes.json", "sha256": "9" * 64, "table": VARIANCE_PHONEMES},
                  "languages": {"path": "singer/dspitch/languages.json", "sha256": "a" * 64, "table": {"en": 1}}},
    }
    return read


def dictionary(language: str, entries: dict[str, list[str]], symbols: dict[str, str]) -> dict[str, Any]:
    """The voicebank's phoneme dictionary of ``language`` as the Node reader tells it."""
    return {"path": f"singer/dsdur/dsdict-{language}.yaml", "file": f"dsdict-{language}.yaml", "sha256": sha(language.encode()), "entries": entries,
            "symbols": symbols}


def write_lead(store: EventStore, pieces: list[tuple[str, list[int]]] = PIECES, **more: Any) -> None:
    """The melody on a new instrument track Vocal, and the vocal track "lead" fitted to it, with a hint for each sung
    syllable."""
    with_melody(store)
    rewrite_lead(store, pieces, **more)


def rewrite_lead(store: EventStore, pieces: list[tuple[str, list[int]]] = PIECES, **more: Any) -> None:
    """The words of the vocal track "lead" written whole again on the Vocal track as it is (``write_lead``), with what
    sings it as given."""
    write(store, "lead", pieces, **{"language": "en", "marks": MARKS, "voice": "singer", "vocoder": "vocoder", **more})


def plan_of(store: EventStore, read: dict[str, Any] | None = None) -> dict[str, Any]:
    return singing.plan(singing.line(store.state, "lead"), read or observed())


def test_a_phrase_is_given_in_frames_of_its_notes_with_its_phonemes_in_each_models_tables(store: EventStore) -> None:
    write_lead(store)
    planned = plan_of(store)
    assert "none" in planned["predict"]["duration"] and "none" in planned["predict"]["pitch"]
    assert planned["speakers"] == {"acoustic": SPEAKERS["singer/lead.emb"], "variance": SPEAKERS["singer/dsvariance/lead.emb"]}
    [made] = planned["phrases"]  # the notes follow one another: one phrase
    # one grid of 512-sample frames at 44100 Hz from the song's start: a quarter at 96 BPM is 0.625 s, and each time is on
    # its nearest frame (0, 54, 108, 161, 215: 1.875 s is frame 161.499), so the held syllable's two notes add up to its frames
    assert (made["phrase"], made["onset"], made["end"], made["floor"], made["lead"], made["intervals"]) == (1, 0, 215, 0, 0, [54, 54, 107])
    assert made["notes"] == [[60, 54], [62, 54], [64, 53], [65, 54]]
    assert made["phonemes"] == ["en/aa", "en/iy", "en/uw"]
    # each phrase with SP before and after it, each phoneme by its id in each model's own tables
    assert made["variance"] == {"tokens": [0, 2, 3, 4, 0], "languages": [0, 1, 1, 1, 0], "steps": 40, "retake": 2}
    assert made["acoustic"] == {"tokens": [0, 10, 11, 12, 0], "languages": [0, 3, 3, 3, 0], "steps": 20, "gender": 0, "velocity": 1, "depth": 0.3}
    assert (made["duration"], made["pitch"], list(planned["models"]), planned["lost"]) == (None, None, ["linguistic", "variance", "acoustic", "vocoder"], ["pitch"])
    final = singing.staged(made, None, None)
    assert (final["next"], final["durations"], final["frames"]) == ("final", [8, 54, 54, 107, 8], 231)
    assert final["pitch"] == [60] * 62 + [62] * 54 + [64] * 53 + [65] * 62  # the notes', the SP frames on the first and last
    assert final["f0"][0] == pytest.approx(261.6256, abs=1e-4) and final["f0"][-1] == pytest.approx(349.2282, abs=1e-4)
    assert (final["start"], final["crop"]) == (0, {"offset": 8, "frames": 215})  # the SP frames are cut away
    # what a model sends that this phrase does not take is refused
    with pytest.raises(BandroomError) as bad:
        singing.staged(made, [1, 2, 3, 4], None)
    assert bad.value.code == "BAD_PREDICTION"
    # the same part read from the same files is the same request; another file read is another, from the same input
    again = plan_of(store)
    assert (again["identity"], again["input"]) == (planned["identity"], planned["input"])
    other = observed()
    other["configs"]["acoustic"]["files"]["speakers"][0]["sha256"] = "2" * 64
    assert (plan_of(store, other)["identity"], plan_of(store, other)["input"]) != (planned["identity"], planned["input"])
    assert plan_of(store, other)["input"] == planned["input"]
    # a part rendered without a pitch model, as the voicebank lacked one: a pitch model there now is said before a new
    # render takes it, as one the voicebank lost is; the files both were read with are as they were
    without = singing.known(singing.provenance(planned))
    pitched = plan_of(store, with_pitch(observed()))
    assert pitched["lost"] == [] and pitched["phrases"][0]["pitch"] is not None
    assert singing.changed_from(singing.provenance(pitched), without) == ["pitch (missing before)"]
    with_it = singing.known(singing.provenance(pitched))
    assert singing.changed_from(singing.provenance(planned), with_it) == ["pitch (missing now)"]
    assert singing.changed_from(singing.provenance(planned), {}) is None  # never rendered: nothing to compare


def test_a_rest_ends_a_phrase_and_each_is_placed_at_its_own_frames(store: EventStore) -> None:
    write_lead(store, SPLIT)
    first, second = plan_of(store)["phrases"]
    # the phrases are how the models are run; each is kept no earlier than the end of the one before (``floor``)
    assert (first["phrase"], first["onset"], first["end"], first["floor"]) == (1, 0, 54, 0)
    assert (second["phrase"], second["onset"], second["end"], second["floor"], second["context"]) == (2, 108, 215, 54, 43)
    final = singing.staged(second, None, None)
    assert (final["start"], final["crop"]) == (108, {"offset": 8, "frames": 107})


def test_a_phrase_after_a_short_rest_keeps_nothing_of_the_one_before(store: EventStore) -> None:
    # at 180 BPM a quarter is 1/3 s: "la" on note 1 ends on frame 29, "sun" on note 3 starts on frame 57; the duration
    # model is given half a second before it (43 frames), and says "s" takes 30 of them, more than the rest has
    lexicons = {"en": "lexicons/en.dict"}
    write_lead(store, [("la ", [1]), ("sun\n", [3])], marks=[{"from": 0, "to": 2, "language": "ko"}], lexicons=lexicons)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bpm": 180}]})  # the fit stays
    read = with_duration(observed())
    read["dictionaries"] = {"en": dictionary("en", {"s": ["en/s"], "ah": ["en/ah"], "n": ["en/n"]}, {"en/s": "fricative", "en/ah": "vowel", "en/n": "nasal"}),
                            "ko": dictionary("ko", {"la": ["ko/a"]}, {"ko/a": "vowel"})}
    read["lexicons"] = {"en": {"path": "lexicons/en.dict", "sha256": sha(b"lexicon"), "entries": {"SUN": ["S", "AH1", "N"]}}}
    first, second = singing.plan(singing.line(store.state, "lead"), read)["phrases"]
    assert (first["end"], second["floor"], second["onset"], second["end"], second["lead"]) == (29, 29, 57, 86, 1)
    final = singing.staged(second, [3, 30, 10, 5], None)
    # the "s" sounds its 30 frames in the model's run, and what is kept starts where the phrase before ends
    assert final["durations"] == [8, 30, 19, 10, 8]
    assert (final["start"], final["crop"]) == (29, {"offset": 10, "frames": 57})


def test_words_are_said_by_the_lexicon_named_for_their_language_through_the_voicebanks_dictionary(store: EventStore) -> None:
    # "la" in a ko mark (a meaningless syllable) and "sun" in en, on notes 1 and 2: one phrase in two languages
    lexicons = {"en": "lexicons/en.dict"}
    write_lead(store, [("la ", [1]), ("sun\n", [2])], marks=[{"from": 0, "to": 2, "language": "ko"}], lexicons=lexicons)
    line = singing.line(store.state, "lead")
    asked = singing.inputs(line)
    assert (asked["dictionaries"], asked["lexicons"], asked["words"]) == (
        {"ko": ["singer/dsdur", "dsdict-ko.yaml"], "en": ["singer/dsdur", "dsdict-en.yaml"]}, lexicons, {"en": ["sun", "SUN"]})
    read = with_duration(observed())
    read["dictionaries"] = {"en": dictionary("en", {"s": ["en/s"], "ah": ["en/ah"], "n": ["en/n"]}, {"en/s": "fricative", "en/ah": "vowel", "en/n": "nasal"}),
                            "ko": dictionary("ko", {"la": ["ko/a"]}, {"ko/a": "vowel"})}
    read["lexicons"] = {"en": {"path": "lexicons/en.dict", "sha256": sha(b"lexicon"), "entries": {"SUN": ["S", "AH1", "N"]}}}
    planned = singing.plan(line, read)
    [made] = planned["phrases"]
    assert made["phonemes"] == ["ko/a", "en/s", "en/ah", "en/n"]
    # each onset on its vowel, the consonant before it at the end of the note before; the duration model shares the frames
    assert (made["lead"], made["groups"], made["intervals"]) == (0, [2, 2], [54, 54])
    assert made["duration"] == {"tokens": [0, 4, 1, 2, 3], "languages": [0, 2, 1, 1, 1], "word_div": [1, 2, 2], "word_dur": [43, 54, 54],
                                "ph_midi": [60, 60, 62, 62, 62]}
    assert made["variance"]["languages"] == [0, 3, 1, 1, 1, 0] and planned["lexicons"] == lexicons
    assert planned["read"]["lexicon en"] == {"file": sha(b"lexicon")} and {"dictionary en", "dictionary ko"} <= set(planned["read"])
    assert list(planned["models"]) == ["duration_linguistic", "duration", "linguistic", "variance", "acoustic", "vocoder"]
    assert planned["lost"] == ["pitch"]  # what it would be given if the voicebank had it
    final = singing.staged(made, [3, 30, 10, 5, 20], None)
    assert (final["durations"], final["start"], final["crop"]) == ([8, 40, 14, 11, 43, 8], 0, {"offset": 8, "frames": 108})
    # a consonant before the song's first note: the models are given the 5 frames predicted for it (within the 43 of
    # context), and what falls before the song's start is cut: from 13 frames into the waveform (8 SP and those 5)
    plain = {"language": "en", "voice": "singer", "vocoder": "vocoder", "lexicons": lexicons}  # no marks
    write(store, "lead", [("sun\n", [1])], **plain)
    [made] = singing.plan(singing.line(store.state, "lead"), read)["phrases"]
    assert (made["lead"], made["groups"], made["duration"]["word_div"]) == (1, [2], [2, 2])
    final = singing.staged(made, [10, 5, 30, 20], None)
    assert (final["durations"], final["start"], final["crop"]) == ([8, 5, 32, 22, 8], 0, {"offset": 13, "frames": 54})
    # a lexicon looked up is a file the part is rendered with also when it does not have the word and the dictionary says
    # it: another lexicon could say it otherwise
    read["dictionaries"]["en"]["entries"]["sun"] = ["en/s", "en/ah", "en/n"]
    read["lexicons"]["en"]["entries"] = {}
    looked = singing.plan(singing.line(store.state, "lead"), read)
    assert looked["read"]["lexicon en"] == {"file": sha(b"lexicon")} and looked["lexicons"] == lexicons
    del read["dictionaries"]["en"]["entries"]["sun"]
    # every word nothing says is named; a lexicon that cannot be read is said where it is named
    write(store, "lead", [("la ", [1]), ("sun\n", [2])], **plain)
    read["lexicons"]["en"]["entries"] = {}
    with pytest.raises(BandroomError) as refused:
        singing.plan(singing.line(store.state, "lead"), read)
    assert refused.value.code == "CANNOT_SING" and all(f"'{word}' (en): lexicons/en.dict does not have it" in refused.value.message for word in ("la", "sun"))
    read["lexicons"]["en"] = {"path": "lexicons/en.dict", "problem": "missing"}
    with pytest.raises(BandroomError) as refused:
        singing.plan(singing.line(store.state, "lead"), read)
    assert (refused.value.code, refused.value.where) == ("CANNOT_SING", "lexicons.en")


def test_a_voicebank_is_sung_with_what_its_configs_hold_where_they_leave_keys_out(store: EventStore) -> None:
    # a voicebank of an observed shape: no dsvariance folder, and an acoustic model that asks for none of its parameters;
    # no model takes language ids (the acoustic config names no language table; those of dsdur and dspitch name one,
    # without the lyrics' languages); the acoustic config leaves out hidden_size, its speaker as long as the format's
    # own; the pitch model takes note rests
    lexicons = {"en": "lexicons/en.dict"}
    write_lead(store, [("la ", [1]), ("sun\n", [2])], marks=[{"from": 0, "to": 2, "language": "ko"}], lexicons=lexicons)
    read = with_pitch(with_duration(observed()))
    read["dictionaries"] = {"en": dictionary("en", {"s": ["en/s"], "ah": ["en/ah"], "n": ["en/n"]}, {"en/s": "fricative", "en/ah": "vowel", "en/n": "nasal"}),
                            "ko": dictionary("ko", {"la": ["ko/a"]}, {"ko/a": "vowel"})}
    read["lexicons"] = {"en": {"path": "lexicons/en.dict", "sha256": sha(b"lexicon"), "entries": {"SUN": ["S", "AH1", "N"]}}}
    read["configs"]["variance"] = {"path": "singer/dsvariance", "file": "dsconfig.yaml", "problem": "missing"}
    acoustic = read["configs"]["acoustic"]
    for key in ("languages", "use_lang_id", "hidden_size"):
        del acoustic["content"][key]
    del acoustic["files"]["languages"]
    acoustic["content"] |= {f"use_{name}_embed": False for name in singing.VARIANCE_PARAMETERS}
    acoustic["files"]["speakers"][0]["vector"] = [0.5] * 256
    for role in ("duration", "pitch"):
        read["configs"][role]["content"]["use_lang_id"] = False
        read["configs"][role]["files"]["languages"]["table"] = {"ja": 1}
    read["configs"]["pitch"]["content"]["use_note_rest"] = True
    del read["configs"]["pitch"]["content"]["hop_size"]  # left out: the format's own 512, as the voicebank's
    line = singing.line(store.state, "lead")
    planned = singing.plan(line, read)
    [made] = planned["phrases"]
    assert list(planned["models"]) == ["duration_linguistic", "duration", "pitch_linguistic", "pitch", "acoustic", "vocoder"]
    assert (made["variance"], made["duration"]["languages"], made["pitch"]["languages"], made["acoustic"]["languages"]) == (None, None, None, None)
    assert planned["speakers"] == {"acoustic": [0.5] * 256, "duration": None, "pitch": None}
    # sung with no variance config and no language table its models do not take: another one changes nothing
    assert sorted(planned["read"]) == ["acoustic", "dictionary en", "dictionary ko", "duration", "lexicon en", "pitch", "vocoder"]
    assert all("languages" not in planned["read"][role] for role in ("acoustic", "duration", "pitch"))
    assert planned["lost"] == ["variance"] and planned["predict"]["variance"].startswith("none: singer/dsvariance/dsconfig.yaml is missing")
    read["configs"]["pitch"]["files"]["languages"]["sha256"] = "b" * 64
    assert singing.plan(line, read)["identity"] == planned["identity"]
    # the frames before the first note and after the last are given to the pitch model as rests, at the pitch beside each
    step = singing.staged(made, [3, 30, 10, 5, 20], None)
    assert (step["next"], step["note_midi"], step["note_dur"], step["note_rest"]) == ("pitch", [60.0, 60.0, 62.0, 62.0], [8, 54, 54, 8], [True, False, False, True])
    assert sum(step["note_dur"]) == step["frames"] == sum(step["durations"])
    assert singing.staged(made, [3, 30, 10, 5, 20], [61.0] * step["frames"])["next"] == "final"
    # a part rendered with a variance model the voicebank no longer has is told before a new render is made without it
    before = copy.deepcopy(singing.provenance(planned))
    before["read"]["variance"], before["lost"] = {"config": "1" * 64}, []
    assert singing.changed_from(singing.provenance(planned), singing.known(before)) == ["variance (missing now)"]
    # an acoustic model that asks for a variance parameter is not sung without the variance model
    acoustic["content"]["use_breathiness_embed"] = True
    with pytest.raises(BandroomError) as refused:
        singing.plan(line, read)
    assert (refused.value.code, refused.value.where) == ("VOICE_UNAVAILABLE", "variance")


def change(path: list[Any], value: Any):
    def changed(found: dict[str, Any]) -> None:
        *way, last = path
        for step in way:
            found = found[step]
        found[last] = value
    return changed


@pytest.mark.parametrize(("pieces", "more", "changed", "said"), [
    (PIECES, {"marks": MARKS[:2]}, None, "'lu' (en): the voicebank has no singer/dsdur/dsdict-en.yaml"),
    (PIECES, {"marks": [{"from": 0, "to": 5, "hint": "en/aa"}, MARKS[2]]}, None, "it is sung over 2 syllables, and no dictionary of the voicebank types"),
    (PIECES, {"marks": [{"from": 0, "to": 1, "hint": "en/aa"}, *MARKS[1:]]}, None, "'a' (en): the voicebank has no"),
    ([("la", [1]), ("lu\n", [])], {"marks": [{"from": 0, "to": 4, "hint": "en/aa en/uw"}]}, None, "its hint says all of 'lalu', and only 'la' of it is sung"),
    (PIECES, {"marks": [{"from": 0, "to": 2, "hint": "too"}, *MARKS[1:]]}, None, "too is not a phoneme of singer/files/phonemes.json"),
    (PIECES, {"marks": [{"from": 0, "to": 2, "hint": "en/iy en/aa"}, *MARKS[1:]]}, None, "no dictionary of the voicebank types them all"),
    (PIECES, {"language": "ja"}, None, "a phoneme of en, and it is written in ja"),
    (PIECES, {}, change(["configs", "acoustic", "files", "phonemes", "table"], {"en/aa": 10}), "SP is not a phoneme of singer/phonemes.json"),
    (PIECES, {}, change(["configs", "acoustic", "files", "languages", "table"], {"ko": 4}), "en (en/aa) is not a language of singer/languages.json"),
    (PIECES, {}, change(["configs", "acoustic", "files", "speakers"], [{"path": "a.emb", "sha256": "0" * 64, "vector": [0.0] * 4}] * 2), "names 2 speakers"),
    (PIECES, {}, change(["configs", "variance", "content", "predict_energy"], True), "predicts energy, breathiness, tension"),
    (PIECES, {}, change(["configs", "vocoder", "content", "hop_size"], 256), "do not hold their settings alike"),
    (PIECES, {}, change(["configs", "variance", "content", "hop_size"], 256), "gives sample_rate 44100 and hop_size 256, and the voicebank is sung at"),
])  # fmt: skip
def test_what_this_line_cannot_sing_yet_is_said_before_anything_runs(store: EventStore, pieces, more, changed, said) -> None:
    write_lead(store, pieces, **more)  # written as it is: a hint is not refused when written
    read = observed()
    if changed:
        changed(read)
    with pytest.raises(BandroomError) as refused:
        singing.plan(singing.line(store.state, "lead"), read)
    assert refused.value.code == "CANNOT_SING" and said in refused.value.message


def test_words_not_sung_are_not_said(store: EventStore) -> None:
    # "xx" has no note, no hint, and nothing in the files says it: the track is rendered without it
    write_lead(store, [("la ", [1]), ("xx ", []), ("lu\n", [3])], marks=[MARKS[0], MARKS[2]])
    first, second = plan_of(store)["phrases"]
    assert (first["phonemes"], second["phonemes"]) == (["en/aa"], ["en/uw"])
    # a hint moved over letters not sung no longer says the span sung ("la" of "lalu"): another input, which a page that
    # showed the track before cannot have rendered
    rewrite_lead(store, [("la", [1]), ("lu\n", [])], marks=[{"from": 0, "to": 2, "hint": "en/aa"}])
    said = singing.line(store.state, "lead").input
    rewrite_lead(store, [("la", [1]), ("lu\n", [])], marks=[{"from": 0, "to": 4, "hint": "en/aa"}])
    assert singing.line(store.state, "lead").input != said


def test_lyrics_not_fitted_to_the_melody_as_it_is_are_not_sung(store: EventStore) -> None:
    write_lead(store)
    store.append("ai.main", "clips_written", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "1n"}]}]})
    with pytest.raises(BandroomError) as refused:
        singing.line(store.state, "lead")
    assert refused.value.code == "CANNOT_SING" and refused.value.where == "fit"
    # fitted again with no note sung: the fit is current and gives nothing to render, so the track needs a fit that does
    rewrite_lead(store, [("la ", []), ("li ", []), ("lu\n", [])])
    with pytest.raises(BandroomError) as refused:
        singing.line(store.state, "lead")
    assert (refused.value.code, refused.value.where) == ("CANNOT_SING", "fit.syllables")
    [part] = vocals(store.state, sending(store.state), Work(store.state["revision"], (), {}, {}))
    assert (part.fit, part.needs, part.line) == ("current", ("fit",), "none")


def sing_path(server: Studio, path: str, **query: str) -> str:
    """A studio address for the vocal track "lead" of the song the page shows, by its id; Sing (/api/sing) asks for the
    input the song read shows for it, as singing.js does."""
    if "track" not in query:
        query["track"] = str(lead_of(server))
    if path == "/api/sing":
        query = {"input": song_vocal(server).get("input", ""), **query}
    return f"{path}?{urlencode({'project': json.dumps(server.store.shown), **query})}"


def lead_of(server: Studio) -> int:
    return server.store.state["tracks"]["lead"]["id"]


def test_the_studio_gives_the_phrases_and_their_models_as_they_were_read(studio: Studio) -> None:
    root = resources(studio.ws)
    put_bank(root)
    write_lead(studio.store)
    status, body, _ = request(studio, "GET", sing_path(studio, "/api/sing"))
    assert status == 200, body
    asked = json.loads(body)
    [phrase] = asked["phrases"]
    assert asked["project"] == studio.store.shown and phrase["intervals"] == [54, 54, 107] and asked["render"] is None
    assert asked["models"] == {name: {"path": path, "sha256": sha(MODELS[path]), "size": len(MODELS[path])} for name, path in
                               zip(["linguistic", "variance", "acoustic", "vocoder"], MODELS)}
    assert asked["speakers"] == {"acoustic": SPEAKERS["singer/lead.emb"], "variance": SPEAKERS["singer/dsvariance/lead.emb"]}
    assert "none" in asked["predict"]["duration"] and "none" in asked["predict"]["pitch"]  # the bank has neither model
    for name, path in zip(["linguistic", "variance", "acoustic", "vocoder"], MODELS):
        status, body, headers = request(studio, "GET", sing_path(studio, "/api/sing/model", model=name, sha256=asked["models"][name]["sha256"]))
        assert (status, body, headers["X-Model-Sha256"]) == (200, MODELS[path], sha(MODELS[path]))
    # a model replaced since the line was read is not given for it, and the line read again is another
    (root / "singer/acoustic.onnx").write_bytes(b"another acoustic model")
    status, body, _ = request(studio, "GET", sing_path(studio, "/api/sing/model", model="acoustic", sha256=asked["models"]["acoustic"]["sha256"]))
    assert status == 400 and json.loads(body)["error"]["code"] == "VOICE_CHANGED"
    again = json.loads(request(studio, "GET", sing_path(studio, "/api/sing"))[1])
    assert again["identity"] != asked["identity"] and again["phrases"][0]["intervals"] == phrase["intervals"]
    # only the models a line is sung with, by name; nothing for another project's page
    assert json.loads(request(studio, "GET", sing_path(studio, "/api/sing/model", model="../acoustic", sha256="0" * 64))[1])["error"]["code"] == "BAD_ARGUMENT"
    assert request(studio, "GET", f"/api/sing?{urlencode({'project': json.dumps([0, 0]), 'track': str(lead_of(studio))})}")[0] == 400
    # only a vocal track is sung: an instrument track is not, though the page names it by its id
    guide = studio.store.state["tracks"]["Vocal"]["id"]
    assert json.loads(request(studio, "GET", sing_path(studio, "/api/sing", track=str(guide)))[1])["error"]["code"] == "NOT_VOCAL"


def keep(studio: Studio, identity: str, sent: list[tuple[dict[str, Any], bytes]], **query: str) -> tuple[int, dict[str, Any]]:
    """The page sending back the track it rendered: one line of JSON naming the request it rendered and, for each phrase
    in order, what its models predicted (nothing here) and how many bytes its samples are; then the samples."""
    header = {"identity": identity, "phrases": [{"bytes": len(data)} for _, data in sent]}
    body = json.dumps(header).encode() + b"\n" + b"".join(data for _, data in sent)
    status, raw, _ = request(studio, "POST", sing_path(studio, "/api/sing/render", **query), body,
                             {"Content-Type": "application/octet-stream", "Content-Length": str(len(body))})
    return status, json.loads(raw)


def asked_now(studio: Studio, **query: str) -> dict[str, Any]:
    """What Sing is given for the vocal track "lead" now (``/api/sing``)."""
    return json.loads(request(studio, "GET", sing_path(studio, "/api/sing", **query))[1])


def sung(studio: Studio, value: float = 0.25, **query: str) -> tuple[dict[str, Any], list[tuple[dict[str, Any], bytes]]]:
    """What the page renders now, as singing.js does with no model predicting: the request (``/api/sing``), each
    phrase's final step (``/api/sing/phrases``) and samples of ``value`` for its cut. A render is made each time, the
    same input as the kept render's included."""
    asked = asked_now(studio, **query)
    body = json.dumps({"identity": asked["identity"], "phrases": [{} for _ in asked["phrases"]]}).encode()
    status, raw, _ = request(studio, "POST", sing_path(studio, "/api/sing/phrases"), body, {"Content-Type": "application/json", "Content-Length": str(len(body))})
    assert status == 200, raw
    finals = json.loads(raw)["phrases"]
    counts = [final["crop"]["frames"] * asked["hop"] for final in finals]
    return asked, [(phrase, struct.pack(f"<{count}f", *([value] * count))) for phrase, count in zip(asked["phrases"], counts)]


def song_vocal(studio: Studio, name: str = "lead") -> dict[str, Any]:
    song = json.loads(request(studio, "GET", "/api/song")[1])
    return next(v for v in song["vocals"] if v["track"] == name)


def test_a_track_is_rendered_whole_kept_as_one_waveform_and_played_until_a_new_render_takes_its_place(studio: Studio) -> None:
    folder = resources(studio.ws)
    put_bank(folder)
    write_lead(studio.store, SPLIT)
    asked, sent = sung(studio)
    assert asked["engine"] == singing.ENGINE and (asked["voice"], asked["vocoder"]) == ("singer", "vocoder") and len(sent) == 2
    (_, one), (second, two) = sent
    assert song_vocal(studio)["line"] == "none"

    # not what the phrases give, or not the request rendered: refused whole, nothing kept
    assert keep(studio, asked["identity"], [sent[0], (second, two[:-4])])[1]["error"]["code"] == "BAD_SAMPLES"
    assert keep(studio, asked["identity"], [sent[0], (second, two[:-4] + struct.pack("<f", float("nan")))])[1]["error"]["code"] == "BAD_SAMPLES"
    assert keep(studio, asked["identity"], sent[:1])[1]["error"]["code"] == "BAD_PREDICTION"
    assert keep(studio, "0" * 64, sent)[1]["error"]["code"] == "SUNG_LINE_CHANGED"
    assert song_vocal(studio)["line"] == "none"

    status, body = keep(studio, asked["identity"], sent)
    assert status == 200, body
    # one waveform from the first phrase's first sound to the last one's end, the rest between them (frames 54 to 108) silent
    waveform = one + bytes(54 * 512 * 4) + two
    vocal = song_vocal(studio)
    assert vocal["line"] == "rendered" and vocal["current"]["id"] == body["render"]
    assert (vocal["current"]["seconds"], vocal["current"]["samples"], vocal["current"]["sha256"]) == (0, 215 * 512, sha(waveform))
    status, got, headers = request(studio, "GET", sing_path(studio, "/api/sing/render", render=str(body["render"])))
    assert (status, got, headers["X-Render-Sha256"]) == (200, waveform, sha(waveform))
    # what each phrase was rendered with is kept with the render, and reads tell it in seconds
    evidence = render_evidence(studio.ws, studio.store, monotonic() + TIMEOUT_S, body["render"])
    phrase = evidence["phrases"][1]
    assert (phrase["phonemes"], phrase["durations"], phrase["render"], phrase["crop"]) == (
        ["SP", "en/iy", "en/uw", "SP"], [8, 53, 54, 8], {"start": 100, "frames": 123}, {"offset": 8, "frames": 107})
    told = given({"rate": 44100, "hop": 512}, evidence)["phrases"]
    assert told[0] == {"duration": "the notes' own", "pitch": "the notes' own", "phonemes": [["en/aa", 0.0, 0.627, 60, 60]]}
    assert told[1]["phonemes"] == [["en/iy", 1.254, 1.869, 64, 64], ["en/uw", 1.869, 2.496, 65, 65]]
    # the page reads the same of the render the track plays when the person asks on its head
    status, raw, _ = request(studio, "GET", sing_path(studio, "/api/sing/given"))
    shown = json.loads(raw)
    assert (status, shown["render"], shown["given"]["phrases"]) == (200, body["render"], told), shown

    # Sing is of the track as the page shows it; asked again as it is, it is rendered again, and the new render takes
    # the place of the one kept, which is kept no more
    assert asked_now(studio, input="0" * 64)["error"]["code"] == "SUNG_LINE_CHANGED"
    again, more = sung(studio)
    assert (again["identity"], again["render"], again["changed_from"], len(more)) == (asked["identity"], body["render"], None, 2)
    status, same = keep(studio, again["identity"], more)
    assert status == 200 and song_vocal(studio)["current"]["id"] == same["render"] != body["render"], same
    assert request(studio, "GET", sing_path(studio, "/api/sing/render", render=str(body["render"])))[0] == 400

    # a file it was not rendered with: which file is said before a new render, and its render still plays
    (folder / "singer/acoustic.onnx").write_bytes(b"another acoustic model")
    assert asked_now(studio)["changed_from"] == ["acoustic"]
    assert song_vocal(studio)["line"] == "rendered"
    (folder / "singer/acoustic.onnx").write_bytes(MODELS["singer/acoustic.onnx"])

    # the mix is no part of a render; a word is, and the render kept plays on as it was made until a new one takes its
    # place
    changed = [*MARKS[:2], {"from": 6, "to": 8, "hint": "en/aa"}]
    studio.store.append("ai.main", "track_updated", {"track": "lead", "mix": {"volume": 30}})
    assert song_vocal(studio)["line"] == "rendered" and song_vocal(studio)["mix"] == {"volume": 30, "pan": 64}
    rewrite_lead(studio.store, SPLIT, marks=changed)
    vocal = song_vocal(studio)
    assert (vocal["line"], vocal["current"]["id"]) == ("rendered", same["render"])
    again, more = sung(studio, 0.5)
    assert again["render"] == same["render"] and again["identity"] != asked["identity"] and len(more) == 2
    status, kept = keep(studio, again["identity"], more)
    assert status == 200 and song_vocal(studio)["current"]["id"] == kept["render"] != same["render"], kept

    # changed while it was rendered: nothing of it is kept, and the render kept plays on
    studio.store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bpm": 120}]})  # the fit stays; the track moves
    assert (song_vocal(studio)["fit"], song_vocal(studio)["line"]) == ("current", "rendered")
    asked, sent = sung(studio)
    rewrite_lead(studio.store, SPLIT)
    status, refused = keep(studio, asked["identity"], sent)
    assert (status, refused["error"]["code"], song_vocal(studio)["current"]["id"]) == (400, "SUNG_LINE_CHANGED", kept["render"])

    # rendered as it is now; then another voice tried, named for the first time: the track's new choice, not a change of
    # files its render was made with, so nothing is said of it (the vocoder both are rendered with is as it was)
    asked, sent = sung(studio)
    status, first = keep(studio, asked["identity"], sent)
    assert status == 200, first
    shutil.copytree(folder / "singer", folder / "tenor")
    rewrite_lead(studio.store, SPLIT, marks=changed, voice="tenor")
    tried, sent = sung(studio)
    assert (tried["voice"], tried["changed_from"], tried["render"], song_vocal(studio)["line"]) == ("tenor", None, first["render"], "rendered")
    status, tenor = keep(studio, tried["identity"], sent)
    assert status == 200, tenor
    # written back: the voice before is back, the track plays the tenor's render until it is rendered again, and is
    # rendered with the singer's files as it was rendered with them
    rewrite_lead(studio.store, SPLIT)
    back = asked_now(studio)
    assert (back["voice"], back["render"], back["changed_from"], song_vocal(studio)["line"]) == ("singer", tenor["render"], None, "rendered")
    # a file of the singer replaced: told, though the render made with it was replaced by the tenor's
    (folder / "singer/acoustic.onnx").write_bytes(b"another acoustic model")
    assert asked_now(studio)["changed_from"] == ["acoustic"]
    (folder / "singer/acoustic.onnx").write_bytes(MODELS["singer/acoustic.onnx"])
    # a file both renders were made with replaced: told, whatever voice the track names now
    (folder / "vocoder/model.onnx").write_bytes(b"another vocoder")
    assert asked_now(studio)["changed_from"] == ["vocoder"]

    # the track deleted while a page renders it: nothing of the render comes back, and the one it kept is gone with it
    asked, sent = sung(studio)
    track = lead_of(studio)
    studio.store.append("ai.main", "track_deleted", {"track": "lead"})
    assert keep(studio, asked["identity"], sent, track=str(track))[1]["error"]["code"] == "TRACK_MISSING"
    work = work_read(studio.ws, studio.store, monotonic() + TIMEOUT_S)
    assert [r for r in work.renders if r["track"] == track] == [] and track not in work.known


def test_mutes_are_kept_for_what_the_song_has_and_read_with_it(studio: Studio) -> None:
    write_lead(studio.store)
    track, lead = studio.store.state["tracks"]["Vocal"]["id"], lead_of(studio)
    project = studio.store.shown
    shown = lambda: json.loads(request(studio, "GET", "/api/song")[1])["muted"]  # noqa: E731
    assert shown() == [lead]  # never switched: a vocal track starts off, an instrument track on
    status, body = post(studio, "/api/mute", {"project": project, "tracks": [track], "muted": True})
    assert status == 200, body
    assert shown() == sorted([track, lead])
    assert post(studio, "/api/mute", {"project": project, "tracks": [lead], "muted": False})[0] == 200 and shown() == [track]  # switched on, it stays on
    # one id the song does not have refuses the whole change; another project's page changes nothing
    assert post(studio, "/api/mute", {"project": project, "tracks": [lead, 999], "muted": True})[1]["error"]["code"] == "TRACK_MISSING"
    assert post(studio, "/api/mute", {"project": [0, 0], "tracks": [track], "muted": False})[1]["error"]["code"] == "PROJECT_REPLACED"
    assert post(studio, "/api/mute", {"project": project, "tracks": [track], "lyrics": [], "muted": False})[1]["error"]["code"] == "UNKNOWN_ARGUMENT"
    assert shown() == [track]
    # mute all names every track the song has now, instrument and vocal (the fixture's own instruments too): a list that
    # leaves one out (one added since the page read the song) refuses it whole
    everything = sorted(t["id"] for t in studio.store.state["tracks"].values())
    every = {"project": project, "tracks": everything, "muted": False, "all": True}
    assert post(studio, "/api/mute", {**every, "tracks": [track]})[1]["error"]["code"] == "SONG_PARTS_CHANGED"
    assert post(studio, "/api/mute", {**every, "tracks": [t for t in everything if t != lead]})[1]["error"]["code"] == "SONG_PARTS_CHANGED"
    assert shown() == [track]
    assert post(studio, "/api/mute", every)[0] == 200 and shown() == []
    assert post(studio, "/api/mute", {**every, "muted": True})[0] == 200 and shown() == everything
    # a mute is not part of the song's history: an edit of the song leaves it
    studio.store.append("ai.main", "track_updated", {"track": "Vocal", "style": "airy"})
    assert shown() == everything
    # a track deleted takes its setting with it; one made again under its name is another track, and starts as its
    # kind does
    assert post(studio, "/api/mute", {"project": project, "tracks": [lead], "muted": False})[0] == 200
    studio.store.append("ai.main", "track_deleted", {"track": "lead"})
    assert lead not in work_read(studio.ws, studio.store, monotonic() + TIMEOUT_S).mutes
    vocal(studio.store, "lead")
    assert lead_of(studio) != lead and lead_of(studio) in shown()


def test_an_agents_sing_request_is_claimed_by_one_page_and_finished_with_what_it_kept(studio: Studio) -> None:
    put_bank(resources(studio.ws))
    write_lead(studio.store)
    ws, store, project = studio.ws, studio.store, studio.store.shown
    deadline = monotonic() + TIMEOUT_S

    def ask(made: str | None = None) -> int:  # as the tool sing asks
        return ask_sing(ws, store, deadline, store.state["revision"], {"track": lead_of(studio), "input": song_vocal(studio)["input"], "agent": "ai.main",
                                                                       "made": made or utc_now()})

    def claim(number: int) -> tuple[int, dict[str, Any]]:
        return post(studio, "/api/sing/claim", {"project": project, "request": number})

    number = ask()
    assert song_vocal(studio)["request"]["state"] == "pending"
    # one page claims it, and renders the track as it was asked for; no other page does, and the asking call can no
    # longer withdraw it
    status, body = claim(number)
    assert status == 200 and (body["track"], body["name"], body["input"]) == (lead_of(studio), "lead", song_vocal(studio)["input"]), body
    assert claim(number)[1]["error"]["code"] == "SING_REQUEST_TAKEN"
    with pytest.raises(BandroomError) as taken:
        sing_step(ws, store, deadline, number, WITHDRAWN, {}, utc_now(), unless=(CLAIMED, WITHDRAWN))
    assert taken.value.code == "SING_REQUEST_TAKEN" and song_vocal(studio)["request"]["state"] == "claimed"
    asked, sent = sung(studio, request=str(number))
    status, kept = keep(studio, asked["identity"], sent, request=str(number))
    assert status == 200, kept
    now = song_vocal(studio)["request"]
    assert (now["id"], now["state"], now["outcome"]) == (number, "finished", {"outcome": "kept"})
    assert song_vocal(studio)["current"]["id"] == kept["render"]
    assert post(studio, "/api/sing/outcome", {"project": project, "request": number, "outcome": "failed"})[1]["error"]["code"] == "SING_REQUEST_TAKEN"
    # one the asking call withdrew is never claimed, nor one asked too long ago, nor one not kept
    withdrawn = ask()
    # the finished one is kept past the next request while the call that asked may still read how it ended
    assert sing_steps(ws, store, deadline, number)["steps"][FINISHED]["detail"] == {"outcome": "kept"}
    sing_step(ws, store, deadline, withdrawn, WITHDRAWN, {"outcome": "not_claimed"}, utc_now(), unless=(CLAIMED, WITHDRAWN))
    assert claim(withdrawn)[1]["error"]["code"] == "SING_REQUEST_TAKEN"
    late = ask("2026-01-01T00:00:00.000Z")
    assert claim(late)[1]["error"]["code"] == "SING_REQUEST_LATE"
    assert claim(999)[1]["error"]["code"] == "NO_SUCH_REQUEST"
    # claimed for a track changed since it was asked: finished as refused at once, and not sung; asking it let go of the
    # one asked too long ago for any call to wait for it
    changed = ask()
    assert claim(late)[1]["error"]["code"] == "NO_SUCH_REQUEST"
    rewrite_lead(store, marks=[*MARKS[:2], {"from": 6, "to": 8, "hint": "en/aa"}])
    assert claim(changed)[1]["error"]["code"] == "SUNG_LINE_CHANGED"
    assert song_vocal(studio)["request"]["outcome"]["outcome"] == "refused"
    # claimed for a track the person locked since: refused, as only its owner has it rendered; the guide's lock is no
    # matter
    store.append("human", "track_updated", {"track": "Vocal", "owner": "human"})
    guided = ask()
    status, body = claim(guided)
    assert status == 200, body
    store.append("human", "track_updated", {"track": "lead", "owner": "human"})
    assert claim(ask())[1]["error"]["code"] == "NOT_OWNER"


def test_a_missing_variance_model_is_said_where_it_is_named(studio: Studio) -> None:
    root = resources(studio.ws)
    put_bank(root)
    (root / "singer/files/variance.onnx").unlink()
    write_lead(studio.store)
    status, body, _ = request(studio, "GET", sing_path(studio, "/api/sing"))
    error = json.loads(body)["error"]
    assert (status, error["code"], error["where"]) == (400, "VOICE_UNAVAILABLE", "variance") and "missing" in error["message"]
