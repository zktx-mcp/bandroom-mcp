"""One line of lyrics sung by its voicebank: what the voicebank's models are given for it, decided once, here.

The studio's page sings the lyrics it shows when the person asks (``studio/static/singing.js``): it runs the
voicebank's models with ONNX Runtime Web in the browser (``ENGINE``) and sends the waveform they give back. The server
makes the request again from the files as they are then and keeps the waveform only when its identity is the one the
page sang and the samples are what such a line gives (``kept``): with the work, in the project database
(``engine/work.mjs``), each accepted line kept from then on. Which kept line a lyrics part plays is decided from the
song as it is (``core.vocals``); Play and the common audio output an AI listens to mix it there, and the MIDI file
does not have it.

What is sung (``line``): lyrics fitted to their track's melody as it is now (``core.lyrics``: current), naming a voice
and a vocoder. What they are sung with: the files the server's Node reader read for them (``engine.singing_inputs``,
``engine/singing.mjs``) from the configurations ``configs`` gives: the voicebank's ``dsconfig.yaml`` (the acoustic
model), the ``dsconfig.yaml`` of its ``dsvariance`` folder (the linguistic and variance models) and the vocoder's
``vocoder.yaml``. ``request`` judges them and makes every number the models are given from the line's sung input
(``core.lyrics.sung_input``: the very input its identity is the hash of), or refuses, saying what, before anything runs.

What a line can be now, as this first step sings it, and what is refused otherwise (CANNOT_SING):

- its sung notes follow one another with no rest and no overlap, a held syllable's notes included;
- each sung syllable is said by one mark inside it whose hint is one phoneme key of the voicebank written with its
  language, as the voicebank's tables write it (``ko/a``: language ``ko``); the rest of the syllable's text is spaces,
  punctuation and line ends only; a language the syllable is written in (the mark's, else the whole text's) is that
  same language. A hint that is not this stays written as it is: it is not refused when written, only not sung;
- the voicebank and the vocoder write the ``core.resources.SETTINGS`` alike, and the variance config writes the same
  sample rate and hop size;
- the variance model takes phoneme durations (``predict_dur`` not true) and predicts breathiness and tension, and
  nothing more;
- each config names one speaker at most (choosing among several is not done yet), whose vector is as long as its
  ``hidden_size``.

Where each number comes from:

- the phonemes: each sung syllable's hint, by its id in the phoneme table, and its language's id in the language table,
  of the config of the model given them (``variance`` for the linguistic and variance models, ``acoustic``);
- durations: one grid of frames of ``hop_size`` samples at ``sample_rate``, counted from the song's start; a time is
  on the frame nearest it (a half rounds up). Each syllable lasts from the frame of its first note's start to the frame
  of its last note's end, so the line's frames add up with no frame counted twice; the line starts at the frame of its
  first note (``start``) and its waveform is placed there in the song, once;
- pitch: each frame's note, the one whose frames hold it, as a MIDI number for the variance model and in Hz for the
  acoustic model and the vocoder (equal temperament, A4 = 440 Hz);
- breathiness and tension: what the voicebank's variance model predicts, given zeros where it takes them and asked to
  predict both (``retake``) over the whole line;
- the rest, as the variance and acoustic models are given them in OpenUtau's DiffSinger renderer: the variance model's
  ``steps`` (``VARIANCE_STEPS``), the acoustic model's ``steps`` (``ACOUSTIC_STEPS``), gender 0, velocity 1, and
  ``depth`` full (``FULL_DEPTH``) as far as the voicebank's ``max_depth`` allows.

The score's timing and pitch are given to the models as conditions, not predicted; of the variance controls, only
breathiness and tension are predicted, by the voicebank's own model. The identity of what is sung (``identity``)
covers the lyrics, the line's sung input, every file read for it (by SHA-256) and every number made from them; the
server compares it again when the page sends the waveform back (``kept``), and a line whose identity changed meanwhile
is not kept as this one. Which files the part's lines made with the same voice, or the same vocoder, were made with,
when they are not the ones read now, is said too (``changed_from``), also while those lines are stale, so a new line
made with other files does not silently take their place.
"""

from __future__ import annotations

import hashlib
import math
import struct
import unicodedata
from dataclasses import dataclass
from typing import Any

from bandroom.core.lyrics import CURRENT, fitted, input_identity, lyrics_named, sung_input
from bandroom.core.resources import DSCONFIG, VOCODER_CONFIG, settings_compared
from bandroom.errors import BandroomError
from bandroom.export.smf import sending
from bandroom.export.tempo import time_map
from bandroom.jsonutil import sha256_hex

# What runs the models: part of a request's identity, so a line sung by another engine is another line.
ENGINE = "onnxruntime-web 1.31.1"
SAMPLE_BYTES = 4  # a sample of a sung line as the page sends it and the work keeps it: float32, little-endian
VARIANCE = "dsvariance"  # the folder in which a voicebank keeps its variance models (as an OpenUtau DiffSinger singer does)
VARIANCE_STEPS = 40
ACOUSTIC_STEPS = 20
FULL_DEPTH = 1.0
A4, A4_HZ = 69, 440.0
# What a variance model can predict, in the order it takes them (``retake``), and what this line takes from it.
VARIANCE_PARAMETERS = ("energy", "breathiness", "voicing", "tension")
PREDICTED = ("breathiness", "tension")
# The models a line is sung with, in the order they run: each by the role of the config that names it and its key there.
MODELS = {"linguistic": ("variance", "linguistic"), "variance": ("variance", "variance"), "acoustic": ("acoustic", "acoustic"), "vocoder": ("vocoder", "model")}
PHONEMES, LANGUAGES, SPEAKERS = "phonemes", "languages", "speakers"
LANGUAGE_MARK = "/"  # between a phoneme key's language and the phoneme (``ko/a``)


@dataclass(frozen=True)
class Line:
    """Lyrics to sing: their name as the song keeps them, their record, the id of the track they are fitted to and their
    sung input (``sung_input``)."""

    name: str
    record: dict[str, Any]
    track: int
    sung: dict[str, Any]


def cannot(message: str, *, where: str | None = None, hint: str | None = None) -> BandroomError:
    return BandroomError("CANNOT_SING", message, where=where, hint=hint or "Nothing was sung. The lyrics and their fit are as written.")


def line(state: dict[str, Any], given: Any) -> Line:
    """The lyrics ``given`` names, to sing: fitted to their track's melody as it is now, naming a voice and a vocoder."""
    name, record = lyrics_named(state, given)
    decided = sending(state)  # one decision for the fit and the time map
    lyrics = next(found for found in fitted(state, decided) if found.name == name)
    if lyrics.state != CURRENT:
        raise cannot(f"The lyrics {name} are not fitted to their track's melody as it is now", where="lyrics", hint="Ask your AI to fit them.")
    for key in ("voice", "vocoder"):
        if key not in record:
            raise cannot(f"The lyrics {name} name no {key}", where=key, hint=f"Ask your AI to name the {key} they are sung with (get_voices lists them).")
    return Line(name, record, record["fit"]["track"], sung_input(lyrics, time_map(state, decided.layout)))


def configs(record: dict[str, Any]) -> dict[str, list[str]]:
    """The configurations a lyrics record's voice and vocoder give, by role: [folder inside Resources/, file name]."""
    voice, vocoder = record["voice"], record["vocoder"]
    return {"acoustic": [voice, DSCONFIG], "variance": [f"{voice}/{VARIANCE}", DSCONFIG], "vocoder": [vocoder, VOCODER_CONFIG]}


def model_named(given: Any) -> tuple[str, str]:
    """A model a line is sung with, by its name in ``MODELS``: the role of the config that names it and its key there."""
    if given not in MODELS:
        raise BandroomError("BAD_ARGUMENT", f"No model {given!r}", where="model", hint=f"The models: {', '.join(MODELS)}.")
    return MODELS[given]


# --- judging what was read ----------------------------------------------------------------------------------------


def _config(observed: dict[str, Any], role: str) -> dict[str, Any]:
    config = observed["configs"][role]
    if "problem" in config:
        raise BandroomError("VOICE_UNAVAILABLE", f"{config['path']}/{config['file']} cannot be read: {config['problem']}", where=role,
                            hint="get_voices says what is in Resources/. Nothing was sung.")
    return config


def _named(config: dict[str, Any], key: str) -> dict[str, Any]:
    """A file a config names under ``key``, as read; refused when it names none or the file could not be read."""
    where = f"{config['path']}/{config['file']}"
    if not isinstance(config["content"].get(key), str):
        raise cannot(f"{where} names no {key}", where=key)
    found = config["files"][key]
    if "problem" in found:
        raise BandroomError("VOICE_UNAVAILABLE", f"The {key} {found['name']!r} that {where} names cannot be read: {found['problem']}", where=key,
                            hint="get_voices says what is in Resources/. Nothing was sung.")
    return found


def _table(config: dict[str, Any], key: str) -> dict[str, int]:
    found = _named(config, key)
    table = found["table"]
    if not all(isinstance(value, int) and not isinstance(value, bool) for value in table.values()):
        raise BandroomError("VOICE_UNAVAILABLE", f"{found['path']} is not a table of whole numbers", where=key, hint="Nothing was sung.")
    return table


def _number(config: dict[str, Any], key: str) -> int | float | None:
    value = config["content"].get(key)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _speaker(config: dict[str, Any]) -> dict[str, Any] | None:
    """The one speaker a config names, as read; None when it names none."""
    where = f"{config['path']}/{config['file']}"
    if SPEAKERS not in config["content"]:
        return None
    found = config["files"][SPEAKERS]
    if isinstance(found, dict):  # not a list of names
        raise BandroomError("VOICE_UNAVAILABLE", f"The speakers {where} names are not a list of names", where=SPEAKERS, hint="Nothing was sung.")
    if len(found) > 1:
        raise cannot(f"{where} names {len(found)} speakers; choosing one of several is not done yet", where=SPEAKERS)
    if not found:
        return None
    speaker = found[0]
    if "problem" in speaker:
        raise BandroomError("VOICE_UNAVAILABLE", f"The speaker {speaker['name']!r} that {where} names cannot be read: {speaker['problem']}", where=SPEAKERS,
                            hint="get_voices says what is in Resources/. Nothing was sung.")
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in speaker["vector"]):  # a NaN is told as null
        raise BandroomError("VOICE_UNAVAILABLE", f"The speaker {speaker['path']} holds a value that is not a number", where=SPEAKERS, hint="Nothing was sung.")
    size = _number(config, "hidden_size")
    if size is None or len(speaker["vector"]) != size:
        raise BandroomError("VOICE_UNAVAILABLE", f"The speaker {speaker['path']} has {len(speaker['vector'])} numbers; {where} gives hidden_size {size}",
                            where=SPEAKERS, hint="Nothing was sung.")
    return speaker


def _unspoken(char: str) -> bool:
    """Whether a character is said by no phoneme: a space or other separator, punctuation, or a control (a line end)."""
    category = unicodedata.category(char)
    return category[0] in "ZP" or category == "Cc"


@dataclass(frozen=True)
class Phoneme:
    syllable: int  # its number in the fit, from 1
    text: str
    key: str
    language: str
    notes: list[list[Any]]  # as the sung input gives them: [start tick, end tick, pitch, start s, end s]


def _phonemes(sung: dict[str, Any]) -> list[Phoneme]:
    """Each sung syllable's phoneme: the hint of the one mark inside it, with its language."""
    marks = [mark for mark in sung.get("marks", []) if "hint" in mark]
    out: list[Phoneme] = []
    end = 0
    for number, (text, notes) in enumerate(sung["syllables"], 1):
        start, end = end, end + len(text)
        if not notes:
            continue
        where = f"fit.syllables[{number - 1}]"
        said = f"Syllable {number} ({text!r}, text {start}-{end})"
        inside = [mark for mark in marks if mark["from"] < end and mark["to"] > start]
        if not inside:
            raise cannot(f"{said} has no hint: each sung syllable is sung now from its hint, one phoneme of the voicebank", where=where)
        if len(inside) > 1:
            raise cannot(f"{said} has {len(inside)} hints: one phoneme for each sung syllable is sung now", where=where)
        mark = inside[0]
        if mark["from"] < start or mark["to"] > end:
            raise cannot(f"The hint {mark['hint']!r} (text {mark['from']}-{mark['to']}) reaches outside syllable {number} ({text!r}, text {start}-{end})", where=where)
        rest = text[: mark["from"] - start] + text[mark["to"] - start :]
        if not all(_unspoken(char) for char in rest):
            raise cannot(f"{said}: {rest!r} is outside its hint (text {mark['from']}-{mark['to']}), and only spaces and punctuation may be", where=where)
        key = mark["hint"]
        language, mark_sign, phoneme = key.partition(LANGUAGE_MARK)
        if not mark_sign or not language or not phoneme or any(char.isspace() for char in key):
            raise cannot(f"The hint {key!r} of syllable {number} is not one phoneme key with its language, such as ko/a", where=where)
        written = mark.get("language", sung.get("language"))
        if written is not None and written != language:
            raise cannot(f"The hint {key!r} of syllable {number} is a phoneme of {language}, and the syllable is written in {written}", where=where)
        out.append(Phoneme(number, text, key, language, notes))
    if not out:
        raise cannot("No syllable of these lyrics is sung: none has notes", where="fit.syllables")
    return out


def _ids(config: dict[str, Any], phonemes: list[Phoneme]) -> dict[str, list[int]]:
    """The phonemes' ids and their languages' ids in a config's tables."""
    table, languages = _table(config, PHONEMES), _table(config, LANGUAGES)
    for p in phonemes:
        if p.key not in table:
            raise cannot(f"{p.key} (syllable {p.syllable}) is not a phoneme of {_named(config, PHONEMES)['path']}", where=f"fit.syllables[{p.syllable - 1}]")
        if p.language not in languages:
            raise cannot(f"{p.language} (syllable {p.syllable}) is not a language of {_named(config, LANGUAGES)['path']}", where=f"fit.syllables[{p.syllable - 1}]")
    return {"tokens": [table[p.key] for p in phonemes], "languages": [languages[p.language] for p in phonemes]}


def _settings(acoustic: dict[str, Any], variance: dict[str, Any], vocoder: dict[str, Any]) -> tuple[int, int]:
    """The sample rate and hop size the three configs write alike, each a whole number above zero."""
    compared = settings_compared(acoustic["content"], vocoder["content"])
    if compared["settings_differ"] or compared["settings_unknown"]:
        raise cannot(f"The voicebank {acoustic['path']} and the vocoder {vocoder['path']} do not write their settings alike: "
                     f"different {compared['settings_differ']}, not written {compared['settings_unknown']}", where="vocoder")
    rate, hop = _number(acoustic, "sample_rate"), _number(acoustic, "hop_size")
    if (_number(variance, "sample_rate"), _number(variance, "hop_size")) != (rate, hop):
        raise cannot(f"{variance['path']}/{variance['file']} does not write the sample rate and hop size the voicebank writes ({rate}, {hop})", where="voice")
    # before any number is made from them: frames are counted in whole samples, and a line is kept so
    if not all(isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n) and float(n).is_integer() and n > 0 for n in (rate, hop)):
        raise cannot(f"A line is sung at a whole sample rate and hop size above zero, and {acoustic['path']} writes {rate} and {hop}", where="voice")
    return int(rate), int(hop)


def _variance(config: dict[str, Any]) -> int:
    """How many parameters the variance model predicts (``retake``): breathiness and tension, from phoneme durations."""
    where = f"{config['path']}/{config['file']}"
    if config["content"].get("predict_dur") is True:
        raise cannot(f"{where} predicts durations, and its models then take words; this line gives each phoneme's frames", where="voice")
    predicted = tuple(name for name in VARIANCE_PARAMETERS if config["content"].get(f"predict_{name}") is True)
    if predicted != PREDICTED:
        raise cannot(f"{where} predicts {', '.join(predicted) or 'nothing'}; this line is sung with breathiness and tension predicted, and nothing more", where="voice")
    return len(predicted)


# --- the line's numbers -------------------------------------------------------------------------------------------


def _frames(phonemes: list[Phoneme], rate: int | float, hop: int | float) -> tuple[int, list[int], list[int]]:
    """The line on one grid of frames from the song's start: its first frame, each phoneme's frames and each frame's
    pitch (the note whose frames hold it)."""

    def frame(seconds: float) -> int:
        return math.floor(seconds * rate / hop + 0.5)

    notes = [(p.syllable, note) for p in phonemes for note in p.notes]
    for (before, a), (after, b) in zip(notes, notes[1:]):
        if b[0] > a[1]:
            raise cannot(f"A rest comes between syllable {before} and syllable {after} (ticks {a[1]}-{b[0]}): a line is sung now with no rest in it",
                         where=f"fit.syllables[{after - 1}]")
        if b[0] < a[1]:
            raise cannot(f"A note of syllable {after} starts at tick {b[0]}, before the note before it ends (tick {a[1]}): a line is sung now one note at a time",
                         where=f"fit.syllables[{after - 1}]")
    durations = []
    for p in phonemes:
        frames = frame(p.notes[-1][4]) - frame(p.notes[0][3])
        if frames < 1:
            raise cannot(f"Syllable {p.syllable} lasts less than one frame ({hop} samples at {rate} Hz)", where=f"fit.syllables[{p.syllable - 1}]")
        durations.append(frames)
    pitch = [note[2] for _syllable, note in notes for _frame in range(frame(note[4]) - frame(note[3]))]
    return frame(notes[0][1][3]), durations, pitch


def hertz(pitch: int) -> float:
    """A MIDI note number's frequency, in equal temperament with A4 at 440 Hz."""
    return A4_HZ * 2 ** ((pitch - A4) / 12)


def request(line: Line, observed: dict[str, Any]) -> dict[str, Any]:
    """Everything the page needs to sing ``line`` with the files ``observed`` (``engine.singing_inputs``), and its
    identity; or why it cannot be sung now (CANNOT_SING, VOICE_UNAVAILABLE)."""
    acoustic, variance, vocoder = (_config(observed, role) for role in ("acoustic", "variance", "vocoder"))
    models = {name: _named(observed["configs"][role], key) for name, (role, key) in MODELS.items()}  # each {path, sha256, size}
    rate, hop = _settings(acoustic, variance, vocoder)
    retake = _variance(variance)
    phonemes = _phonemes(line.sung)
    start, durations, pitch = _frames(phonemes, rate, hop)
    speakers = {role: _speaker(config) for role, config in (("variance", variance), ("acoustic", acoustic))}
    max_depth = _number(acoustic, "max_depth")
    made: dict[str, Any] = {
        "engine": ENGINE, "voice": line.record["voice"], "vocoder": line.record["vocoder"],
        "lyrics": line.name, "track": line.track, "input": input_identity(line.sung),
        "rate": rate, "hop": hop, "start": start, "seconds": start * hop / rate, "frames": len(pitch),
        "phonemes": [{"syllable": p.syllable, "text": p.text, "phoneme": p.key, "language": p.language, "frames": frames} for p, frames in zip(phonemes, durations)],
        "durations": durations, "pitch": pitch, "f0": [hertz(p) for p in pitch],
        "variance": {**_ids(variance, phonemes), "speaker": speakers["variance"] and speakers["variance"]["vector"], "steps": VARIANCE_STEPS, "retake": retake},
        "acoustic": {**_ids(acoustic, phonemes), "speaker": speakers["acoustic"] and speakers["acoustic"]["vector"], "steps": ACOUSTIC_STEPS,
                     "gender": 0, "velocity": 1, "depth": None if max_depth is None else min(FULL_DEPTH, max_depth)},
        "models": models,
        "read": {
            role: {"config": config["sha256"], **{key: config["files"][key]["sha256"] for key in (PHONEMES, LANGUAGES) if key in config["files"]},
                   **({SPEAKERS: speakers[role]["sha256"]} if speakers.get(role) else {})}
            for role, config in (("acoustic", acoustic), ("variance", variance), ("vocoder", vocoder))
        },
    }
    return {**made, "identity": sha256_hex(made)}


def kept(made: dict[str, Any], identity: Any, samples: bytes) -> dict[str, Any]:
    """The row the work keeps for a line the page sang: ``made`` is the request made again from the files as they are
    now (``request``), ``identity`` the one the page sang and ``samples`` what it sent. Refused (SUNG_LINE_CHANGED)
    when the request is not the one sung, and (BAD_SAMPLES) when the samples are not one finite float32 for each of the
    line's frames' samples. The row's own identity is its samples' SHA-256, apart from the request's."""
    if identity != made["identity"]:
        raise BandroomError("SUNG_LINE_CHANGED", f"The lyrics {made['lyrics']}, or the files they are sung with, changed while they were sung", where="lyrics",
                            hint="Nothing was kept. Sing them again.")
    rate, hop = made["rate"], made["hop"]  # whole numbers above zero (``_settings``)
    count = made["frames"] * hop
    if len(samples) != count * SAMPLE_BYTES:
        raise BandroomError("BAD_SAMPLES", f"The line has {count} samples, and {len(samples)} bytes were sent", where="samples",
                            hint=f"Send its samples as float32, little-endian ({count * SAMPLE_BYTES} bytes). Nothing was kept.")
    if not all(math.isfinite(x) for (x,) in struct.iter_unpack("<f", samples)):
        raise BandroomError("BAD_SAMPLES", "A sample sent is not a finite number", where="samples", hint="Nothing was kept.")
    return {
        "lyrics": made["lyrics"], "track": made["track"], "input": made["input"], "identity": made["identity"],
        "rate": rate, "hop": hop, "start": made["start"], "frames": made["frames"], "sha256": hashlib.sha256(samples).hexdigest(),
        "provenance": provenance(made),
    }


def provenance(made: dict[str, Any]) -> dict[str, Any]:
    """What a line was made with, as its row keeps it: the engine, the voice and vocoder named, and every model and file
    read, by SHA-256."""
    return {key: made[key] for key in ("engine", "voice", "vocoder", "models", "read")}


# Each config a line is read from (``configs``), by the choice of the lyrics it is read for.
CHOSEN_BY = {"acoustic": "voice", "variance": "voice", "vocoder": "vocoder"}


def changed_from(made: dict[str, Any], current: dict[str, Any] | None, lines: tuple[dict[str, Any], ...]) -> list[dict[str, Any]] | None:
    """What the request ``made`` would be sung with that the part's own lines show its voice and its vocoder, as the
    lyrics name them now, were sung with before (``current``: the line the part plays, ``lines``: every line the work
    keeps for the part, ``core.vocals.Vocal``). Each choice is judged on its own evidence (``CHOSEN_BY``): the part's
    line made with that very voice (or vocoder), the one it plays when it is such a line, else the newest of them,
    whatever else was chosen and sung for the part since (another voice tried and undone) and whether or not its line
    is stale. A choice no line of the part was made with has nothing to compare: a voice or vocoder named for the first
    time is the lyrics' new choice and is not told. For each line used: each model of its choice by name, each config's
    file read by role and name, and the engine, where they differ. [{render, files}] by render, None when nothing
    differs. A line made from other files is told, never taken silently for the one kept; the kept line is not judged
    stale by it, and which line plays is not decided here."""
    now = provenance(made)
    evidence: dict[int, tuple[dict[str, Any], set[str]]] = {}
    for choice in sorted(set(CHOSEN_BY.values())):
        same = [line for line in lines if line["provenance"][choice] == now[choice]]
        found = current if current is not None and current in same else max(same, key=lambda line: line["id"], default=None)
        if found is not None:
            evidence.setdefault(found["id"], (found, set()))[1].add(choice)
    told = []
    for render, (line, choices) in sorted(evidence.items()):
        was, roles = line["provenance"], sorted(role for role, choice in CHOSEN_BY.items() if choice in choices)
        files = [name for name in sorted(now["models"]) if MODELS[name][0] in roles and was["models"].get(name) != now["models"][name]]
        files += [f"{role} {key}" for role in roles for key in sorted(now["read"][role]) if was["read"][role].get(key) != now["read"][role][key]]
        files += ["engine"] * (was["engine"] != now["engine"])
        if files:
            told.append({"render": render, "files": files})
    return told or None
