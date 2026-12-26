"""A vocal track rendered whole by its voicebank: what the voicebank's models are given, decided once, here.

The studio's page renders a vocal track when the person presses Sing (or chooses to render before Play), or when a
sing request of an agent it claimed asks (``studio/static/singing.js``): it runs the voicebank's models with ONNX
Runtime Web in the browser (``ENGINE``), phrase by phrase (``core.phrases``: the phrases are how the models are run,
not what is kept), and sends the waveforms they give back. The server makes the track's request again from the song
and the files as they are then, at every step the page takes (``staged``) and when the waveforms come back (``kept``),
and keeps the render only when its identity is the one the page rendered and each phrase's samples are what that phrase
gives: one waveform of the whole track, its rests silent, from its first sound to its last note's end, with the work in
the project database (``engine/work.mjs``), in place of the one the track kept. The render a vocal track keeps is the
one it plays (``core.vocals``), whatever changes after it; Play and the common audio output an AI listens to mix it
there, and the MIDI file does not have it.

What is rendered (``line``): a vocal track's words fitted to its guide's melody as it is now (``core.lyrics``:
current), naming a voice and a vocoder, with their phrases and the input they are rendered from
(``core.phrases.line_input``). Every render asked for is made, the same input as the kept render's included: the
person decides when to render again (``marked``).

What it is sung with: the files the server's Node reader reads for it (``inputs``, ``engine.singing_inputs``,
``engine/singing.mjs``): the voicebank's ``dsconfig.yaml`` (the acoustic model); the ``dsconfig.yaml`` of its
``dsvariance`` folder (the linguistic and variance models), of its ``dsdur`` folder (the duration models) and of its
``dspitch`` folder (the pitch models), each only when there (``PREDICTORS``); the vocoder's ``vocoder.yaml``; the
voicebank's phoneme dictionary of each language its words are written in (``dsdur/dsdict-<language>.yaml``), when
there; and the lexicon the track names for a language (``core.lyrics``: ``lexicons``). Nothing else is looked for or
guessed. The settings taken as values from a voicebank's configs (each one's sample rate and hop size, the acoustic
config's other ``core.resources.SETTINGS``, ``hidden_size``, ``max_depth``, ``use_lang_id``, ``use_note_rest``) are
what ``core.resources.voice_setting`` says each config holds: as written, or for one left out the format's own value
where one has been checked (``core.resources.DSCONFIG_DEFAULTS``). The rest is taken as written: the files a config
names, and the variance flags (``use_<parameter>_embed``, ``predict_dur``, ``predict_<parameter>``), which count only
when written true.

How a spoken span (``core.phrases``: a word, or the run of its syllables that is sung) is said, by the first of these
that says it (``_said``):

- its word's hint, when the span is the whole word (a hint says all of its word: a span that is part of it is refused):
  phoneme keys of the voicebank separated by white space, each as its tables write it, with its language (``ko/a``:
  ``ko``) or with none (``SP``); a key's language is the one the word is written in, when one is written;
- the lexicon the track names for its language: the span's first pronunciation there (``_variants``: as written, in
  lower, upper or folded case, a typographic apostrophe read as ``'``), each unit without the digits that end it, in
  lower case, taken to the phonemes the voicebank's dictionary of that language gives that spelling (a lexicon is plain
  text read by ``engine/singing.mjs``: a spelling and its units on each line, separated by white space, further
  pronunciations ``spelling(2)`` left out, ``#`` beginning a comment). Whether it has the span or not, it is one of the
  files the part is rendered with;
- the voicebank's dictionary of its language, for the whole span, then for each piece of it a sung syllable sings.

A span none of these says is not rendered, and the lyrics are refused naming every such span and why (CANNOT_SING),
with what the project can supply: a hint, a written language, or a lexicon in ``Resources/`` (Bandroom supplies no
language's data). A span sung over several syllables gives each one vowel (the dictionary's symbol types tell vowels),
the consonants before a vowel going with it and those after the last with the last; another count of vowels than of
its sung syllables is refused, as a fit that does not match it. A syllable's onset is its first vowel, or the glide
before it after a consonant (types ``semivowel``, ``liquid``); its note starts there, and what comes before it (its first
sounds) is sung before the note, in a gap or in the end of the note before. A syllable split by a gap (``core.phrases``)
is sung with its onset first, its vowel in between, its end last.

Where each number comes from, on one grid of frames of ``hop_size`` samples at ``sample_rate`` from the song's start (a
time is on the frame nearest it, a half rounding up):

- the phonemes: by their ids in the phoneme table of the config of each model given them and, when that config's
  models take language ids (``use_lang_id``), their language's id in its language table (a key with no language: 0);
  a phrase is given with ``SP`` before and after it, ``PAD_FRAMES`` frames each;
- durations: each onset on its note's start frame. Within a phrase, the frames from one onset to the next, and from
  the last to the end of its last note, go to the phonemes from the one to the next: when more than one, as the
  voicebank's duration model (``dsdur``) shares them, scaled to those frames with the rounding carried over, a frame
  each at least. It is given the phrase's groups (``word_div``) with their frames (``word_dur``), the first group ``SP``
  and the phonemes before the first onset with ``LEAD_SECONDS`` of frames (``context``). Those phonemes want what it
  predicts, at most that context and a frame each at least. A phrase that needs it, with no duration model, is refused;
- the first sounds of a phrase (those before its first onset) are sung right before that onset, in the gap after the
  phrase before. As far as the gap is too short for them they are sung in the time of that phrase's last onset, which
  then ends sooner, as a consonant between notes that touch takes its time from the note before. Before the song's
  first phrase the gap is the time from the song's start, and as far as that is too short they are sung in the time of
  the phrase's own first onset, which is then late by that much. No other onset moves, and no note's end is later than
  written: a gap longer than the sounds in it is silent for the rest;
- the sounds sung in one onset's time, its own and those that have no room before the next (``_sung_in``), keep what they
  want when they all fit; otherwise the longest give way, down to one length, a frame for each phoneme at least
  (``_give_way``). So a note gives another's first sounds all they lack until its own longest sound would be shorter than
  what they take; then they give way too. Decided once for the whole track, when every phrase's durations are predicted
  and before any pitch (``_timed``);
- pitch: what the voicebank's pitch model (``dspitch``) predicts, in MIDI numbers, given the phrase's notes and their
  frames, all of it retaken from MIDI ``PITCH_START``, expression 1, ``PITCH_STEPS`` steps. Each note is where it is
  written, whatever is sung in it, and ends with the phrase where that ends sooner; one the phrase ends before is not
  given. The frames before the first note (the ``SP`` and the sounds before it) and the ``SP`` after the last go with
  those notes, or, for a pitch model that takes note rests (``use_note_rest``), are given as rests of their own, each at
  the pitch of the note beside it. With no pitch model, each frame's note, as ``plan`` says (``predict``). In Hz for the
  acoustic model and the vocoder (equal temperament, A4 = 440 Hz);
- breathiness and tension: what the voicebank's variance model (``dsvariance``) predicts, given zeros where it takes
  them and asked to predict both (``retake``) over the whole phrase. A voicebank with none gives none; one whose
  acoustic config writes any of the variance parameters' ``use_<parameter>_embed`` true and has no variance model is
  refused;
- the rest, as OpenUtau's DiffSinger renderer gives them: the variance model's ``steps`` (``VARIANCE_STEPS``), the
  acoustic model's ``steps`` (``ACOUSTIC_STEPS``), gender 0, velocity 1, and ``depth`` full (``FULL_DEPTH``) as far as
  the voicebank's ``max_depth`` allows.

Each phrase's waveform is cut to its sounds (``crop``): the ``SP`` frames before and after them are context, not kept,
and nothing is moved. No two phrases sound in the same frame, as their times are decided. The render is those cuts in
their places, silence between them: one waveform from the first phrase's first sound to the last phrase's end.

What else a phrase must be, refused otherwise (CANNOT_SING): its notes do not overlap and none lasts less than a frame;
each onset's time has a frame for every phoneme sung in it (``_fits``); the voicebank and the vocoder hold the
``core.resources.SETTINGS`` alike (``core.resources.settings_compared``), and every model config holds the same
sample rate and hop size; the variance model, when there, takes phoneme durations (``predict_dur`` not written true)
and predicts breathiness and tension, nothing more (``predict_<parameter>`` written true for those two only); each
config names one speaker at most, as long as the ``hidden_size`` it holds.

A render's identity (``identity``) covers the input it is made from, every file it is made with by SHA-256 (each
dictionary and lexicon its spans were looked up in included) and every number decided before a model predicts; not the
part's name, its track or where a phrase or syllable is in it. A render whose identity changed while it was made is not
kept. What it was made with is kept with it (``provenance``), with the phonemes, frames, pitch and cut each phrase was
rendered with (``evidence``; ``core.vocals.given`` tells them), and for its part apart from it (``known``: each fact of
the files of each voice, vocoder and lexicon the part was rendered with, the newest value of each, kept when another
render takes this one's place). The files a new render would be made with that the part was rendered with otherwise,
with the voice, vocoder or lexicon the track names now, a predictor the voicebank no longer has, and one it has now
that it was made without, are said before it is made (``changed_from``), so a render made with other files never
silently takes the place of one the person chose: the person confirms first.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import re
import struct
import unicodedata
from dataclasses import dataclass
from typing import Any

from bandroom.core.lyrics import CURRENT, fitted, is_language, vocal_named
from bandroom.core.phrases import FIRST, MIDDLE, WHOLE, Phrase, Said, Segment, Word, line_input, phrases
from bandroom.core.resources import DSCONFIG, VOCODER_CONFIG, settings_compared, voice_setting
from bandroom.dsl.parse import Grid, format_position
from bandroom.errors import BandroomError
from bandroom.export.smf import sending
from bandroom.export.tempo import TimeMap, time_map
from bandroom.jsonutil import canonical_json, sha256_hex

# What runs the models: part of a request's identity, so a phrase sung by another engine is another phrase.
ENGINE = "onnxruntime-web 1.31.1"
SAMPLE_BYTES = 4  # a sample of a sung phrase as the page sends it and the work keeps it: float32, little-endian
# The folders in which a voicebank keeps its variance, duration and pitch models (as an OpenUtau DiffSinger singer does)
VARIANCE, DURATION, PITCH = "dsvariance", "dsdur", "dspitch"
DICTIONARY = "dsdict-{}.yaml"  # a voicebank's phoneme dictionary of a language, in its duration folder
VARIANCE_STEPS = 40
ACOUSTIC_STEPS = 20
PITCH_STEPS = 10
PITCH_START = 60  # the MIDI number the pitch model starts from where it retakes everything
FULL_DEPTH = 1.0
PAD_FRAMES = 8  # the SP frames given before and after a phrase: context, cut away
LEAD_SECONDS = 0.5  # the context a phrase's duration model is given before its first onset, and the most its first sounds want
A4, A4_HZ = 69, 440.0
# What a variance model can predict, in the order it takes them (``retake``), and what a phrase takes from it.
VARIANCE_PARAMETERS = ("energy", "breathiness", "voicing", "tension")
PREDICTED = ("breathiness", "tension")
# The models a phrase is sung with, in the order they run: each by the role of the config that names it and its key there.
MODELS = {
    "duration_linguistic": ("duration", "linguistic"), "duration": ("duration", "dur"),
    "pitch_linguistic": ("pitch", "linguistic"), "pitch": ("pitch", "pitch"),
    "linguistic": ("variance", "linguistic"), "variance": ("variance", "variance"), "acoustic": ("acoustic", "acoustic"), "vocoder": ("vocoder", "model"),
}
PREDICTORS = ("variance", "duration", "pitch")  # the roles a voicebank may have or not
PHONEMES, LANGUAGES, SPEAKERS = "phonemes", "languages", "speakers"
LANGUAGE_MARK = "/"  # between a phoneme key's language and the phoneme (``ko/a``)
SILENCE = "SP"
VOWEL, GLIDES = "vowel", ("semivowel", "liquid")  # symbol types of a voicebank's dictionary
FILE = "file"  # the one file of a dictionary or lexicon, as ``read`` keeps it
_ENDING_DIGITS = re.compile("[0-9]+$")


@dataclass(frozen=True)
class Line:
    """A vocal track to render: its name as the song keeps it, what it holds, its id (what the render is kept by), its
    phrases, the identity of what they are rendered from (``core.phrases.line_input``), and the song's time and bars."""

    name: str
    record: dict[str, Any]
    track: int
    phrases: tuple[Phrase, ...]
    input: str
    times: TimeMap
    bars: Grid


def cannot(message: str, *, where: str | None = None, hint: str | None = None) -> BandroomError:
    return BandroomError("CANNOT_SING", message, where=where, hint=hint or "Nothing was sung. The lyrics and their fit are as written.")


def line(state: dict[str, Any], given: Any) -> Line:
    """The vocal track ``given`` names, to sing: its words fitted to its guide's melody as it is now, naming a voice
    and a vocoder, with a note sung."""
    name, record = vocal_named(state, given)
    decided = sending(state)  # one decision for the fit and the time map
    lyrics = next(found for found in fitted(state, decided) if found.name == name)
    if "text" not in record:
        raise cannot(f"{name} has no lyrics", where="text", hint="Ask your AI to write its lyrics and fit them to the melody it follows.")
    if lyrics.state != CURRENT:
        raise cannot(f"The lyrics of {name} are not fitted to their guide's melody as it is now", where="fit", hint="Ask your AI to fit them.")
    for key in ("voice", "vocoder"):
        if key not in record:
            raise cannot(f"{name} names no {key}", where=key, hint=f"Ask your AI to name the {key} it is sung with (get_voices lists them).")
    times = time_map(state, decided.layout)
    found = phrases(lyrics, times)
    if not found:
        raise cannot("No syllable of these lyrics is sung: none has notes", where="fit.syllables")
    return Line(name, record, record["id"], tuple(found), line_input(record, found), times, decided.layout.song_grid)


def configs(record: dict[str, Any]) -> dict[str, list[str]]:
    """The configurations a vocal track's voice and vocoder give, by role: [folder inside Resources/, file name]."""
    voice, vocoder = record["voice"], record["vocoder"]
    return {
        "acoustic": [voice, DSCONFIG], "variance": [f"{voice}/{VARIANCE}", DSCONFIG], "duration": [f"{voice}/{DURATION}", DSCONFIG],
        "pitch": [f"{voice}/{PITCH}", DSCONFIG], "vocoder": [vocoder, VOCODER_CONFIG],
    }


def _variants(text: str) -> list[str]:
    """The spellings a word is looked up by, in order: as written (NFC), in lower, upper and folded case, each also with
    a typographic apostrophe (U+2019, U+02BC) read as U+0027."""
    written = unicodedata.normalize("NFC", text)
    plain = written.replace("’", "'").replace("ʼ", "'")
    return list(dict.fromkeys(form for base in (written, plain) for form in (base, base.lower(), base.upper(), base.casefold())))


def _hinted(word: Word) -> list[str]:
    """A hinted word's languages, as its keys write them."""
    keys = (word.hint or "").split()
    return [key.partition(LANGUAGE_MARK)[0] for key in keys if LANGUAGE_MARK in key]


def inputs(line: Line) -> dict[str, Any]:
    """What the Node reader is asked to read for ``line`` (``engine.singing_inputs``): the configs, the voicebank's
    dictionary of each language its spans and hints are written in, the lexicon named for each such language, and the
    spellings of the spans looked up in it."""
    record = line.record
    words = [said.span for phrase in line.phrases for segment in phrase.segments for said in segment.said]
    languages = [language for language in dict.fromkeys([w.language for w in words] + [lang for w in words for lang in _hinted(w)]) if is_language(language)]
    lexicons = record.get("lexicons", {})
    looked: dict[str, dict[str, None]] = {}
    for word in words:
        if word.hint is None and word.language in lexicons:
            looked.setdefault(word.language, {}).update(dict.fromkeys(_variants(word.text)))
    return {
        "configs": configs(record),
        "dictionaries": {language: [f"{record['voice']}/{DURATION}", DICTIONARY.format(language)] for language in languages},
        "lexicons": {language: lexicons[language] for language in languages if language in lexicons},
        "words": {language: list(spellings) for language, spellings in looked.items()},
    }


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


def _held(config: dict[str, Any], key: str) -> str:
    """How a config holds ``key`` (``core.resources.voice_setting``), as a refusal says it: as written, or left out and
    what the format gives then."""
    content = config["content"]
    if key in content:
        return f"{key} {content[key]!r}"
    value = voice_setting(content, key)
    return f"no {key}" if value is None else f"no {key} (the format's own: {value})"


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
    if len(speaker["vector"]) != voice_setting(config["content"], "hidden_size"):
        raise BandroomError("VOICE_UNAVAILABLE", f"The speaker {speaker['path']} has {len(speaker['vector'])} numbers; {where} gives {_held(config, 'hidden_size')}",
                            where=SPEAKERS, hint="Nothing was sung.")
    return speaker


def _language_ids(config: dict[str, Any]) -> bool:
    """Whether a config's models take language ids (``use_lang_id``, as it holds: not when left out). Only then is its
    language table one of the files it is sung with."""
    return voice_setting(config["content"], "use_lang_id") is True


def _ids(config: dict[str, Any], keys: list[str]) -> dict[str, list[int] | None]:
    """Phoneme keys' ids in a config's phoneme table and, when its models take language ids (``_language_ids``), their
    languages' ids in its language table (a key with no language: 0); None for those when they take none."""
    table = _table(config, PHONEMES)
    languages = _table(config, LANGUAGES) if _language_ids(config) else None
    tokens, ids = [], []
    for key in keys:
        if key not in table:
            raise cannot(f"{key} is not a phoneme of {_named(config, PHONEMES)['path']}", where="voice")
        tokens.append(table[key])
        if languages is None:
            continue
        language, mark, _ = key.partition(LANGUAGE_MARK)
        if mark and language not in languages:
            raise cannot(f"{language} ({key}) is not a language of {_named(config, LANGUAGES)['path']}", where="voice")
        ids.append(languages[language] if mark else 0)
    return {"tokens": tokens, "languages": None if languages is None else ids}


# --- how the words are said ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sound:
    """A phoneme as sung: its key in the voicebank's tables, and its type as a dictionary's symbols give it (None when
    none does)."""

    key: str
    type: str | None


def _dictionary(observed: dict[str, Any], language: str | None) -> dict[str, Any] | None:
    """The voicebank's dictionary of ``language`` as read; None when it has none or it cannot be read."""
    found = observed.get("dictionaries", {}).get(language) if language else None
    return None if found is None or "problem" in found else found


def _standing(observed: dict[str, Any], language: str) -> str:
    """How the voicebank's dictionary of ``language`` stands, to say why it was not used."""
    found = observed.get("dictionaries", {}).get(language)
    return "not read" if found is None else found.get("problem", "read")


def _sounds(found: dict[str, Any], phonemes: list[str]) -> list[Sound]:
    return [Sound(key, found["symbols"].get(key)) for key in phonemes]


def _looked_up(table: dict[str, Any], text: str) -> Any:
    """What ``table`` gives the first of ``text``'s spellings it has (``_variants``); None when it has none."""
    return next((table[form] for form in _variants(text) if form in table), None)


def _shared(sounds: list[Sound], count: int) -> tuple[list[list[Sound]] | None, str | None]:
    """A word's phonemes shared among the ``count`` sung syllables it reaches (one vowel each, the consonants before a
    vowel with it, those after the last with the last), or why they cannot be."""
    if count == 1:
        return [sounds], None
    said = " ".join(s.key for s in sounds)
    if any(s.type is None for s in sounds):
        return None, f"it is sung over {count} syllables, and no dictionary of the voicebank types every phoneme of {said} to share them"
    vowels = [i for i, s in enumerate(sounds) if s.type == VOWEL]
    if len(vowels) != count:
        return None, f"it is sung over {count} syllables and has {len(vowels)} vowels ({said}): its fit does not match it"
    cuts = [0, *(v + 1 for v in vowels[:-1]), len(sounds)]
    return [sounds[a:b] for a, b in zip(cuts, cuts[1:])], None


def _said(observed: dict[str, Any], line: Line, said: Said, used: set[str]) -> tuple[list[list[Sound]] | None, str | None]:
    """How a spoken span of ``line`` is said, shared among its sung pieces (the module's rules), or why it is not; each
    dictionary and lexicon it was looked up in is added to ``used`` ("dictionary <language>", "lexicon <language>")."""
    record = line.record
    word, pieces = said.span, said.pieces
    language = word.language
    if word.hint is not None:
        if not said.whole:
            return None, (f"its hint says all of {said.word.text!r}, and only {word.text!r} of it is sung: mark what is sung with a hint of its own, "
                          "or sing the whole word")
        sounds = []
        for key in word.hint.split():
            written, mark, phoneme = key.partition(LANGUAGE_MARK)
            if mark and (not written or not phoneme):
                return None, f"its hint has {key!r}, which is not a phoneme key such as ko/a"
            if mark and language is not None and written != language:
                return None, f"its hint has {key!r}, a phoneme of {written}, and it is written in {language}"
            typed_by = written if mark else language
            found = _dictionary(observed, typed_by)
            if found is not None:
                used.add(f"dictionary {typed_by}")
            sounds.append(Sound(key, found["symbols"].get(key) if found else None))
        if not sounds:
            return None, "its hint says no phoneme"
        return _shared(sounds, len(pieces))
    if language is None:
        return None, "no language is written for it, and it has no hint"
    found = _dictionary(observed, language)
    named = record.get("lexicons", {})
    dictionary = f"{record['voice']}/{DURATION}/{DICTIONARY.format(language)}"
    if language in named:
        lexicon = observed.get("lexicons", {}).get(language, {"problem": "not read"})
        if "problem" in lexicon:
            raise cannot(f"The lexicon {named[language]} that {line.name} names for {language} cannot be read: {lexicon['problem']}", where=f"lexicons.{language}",
                         hint="Nothing was sung. Name a lexicon file that is inside Resources/, or none.")
        used.add(f"lexicon {language}")  # looked up: what it has, or lacks, decides how the span is said
        units = _looked_up(lexicon["entries"], word.text)
        if units is not None:
            if found is None:
                return None, f"{named[language]} says {' '.join(units)}, and the voicebank has no {dictionary} to take that to its phonemes ({_standing(observed, language)})"
            used.add(f"dictionary {language}")
            phonemes: list[str] = []
            for unit in units:
                spelled = _ENDING_DIGITS.sub("", unit).lower()
                if spelled not in found["entries"]:
                    return None, f"{named[language]} says {' '.join(units)}, and {dictionary} has no {spelled!r}"
                phonemes += found["entries"][spelled]
            return _shared(_sounds(found, phonemes), len(pieces))
    looked = f"{named[language]} does not have it, and " if language in named else ""
    if found is None:
        return None, f"{looked}the voicebank has no {dictionary} ({_standing(observed, language)})"
    used.add(f"dictionary {language}")
    phonemes_found = _looked_up(found["entries"], word.text)
    if phonemes_found is not None:
        return _shared(_sounds(found, phonemes_found), len(pieces))
    by_piece = [_looked_up(found["entries"], piece) for piece in pieces]
    if all(p is not None for p in by_piece):
        return [_sounds(found, p) for p in by_piece], None
    return None, f"{looked}{dictionary} has neither it nor each piece a syllable sings of it ({', '.join(repr(p) for p in pieces)})"


def _pronounced(line: Line, observed: dict[str, Any]) -> tuple[dict[int, list[Sound]], dict[int, set[str]]]:
    """What each sung syllable of ``line`` says, by its number, and the dictionaries and lexicons it was said with; or
    refused naming every span that cannot be said and why, then a sung syllable that says nothing."""
    sounds: dict[int, list[Sound]] = {}
    used: dict[int, set[str]] = {}
    done: dict[int, tuple[list[list[Sound]] | None, set[str]]] = {}  # by the span's place: each span said once
    missing: list[str] = []
    for phrase in line.phrases:
        for segment in phrase.segments:
            if segment.syllable in sounds:
                continue  # a syllable split by a gap: said once
            here: list[Sound] = []
            sources: set[str] = set()
            for said in segment.said:
                if said.span.start not in done:
                    word_used: set[str] = set()
                    shares, why = _said(observed, line, said, word_used)
                    done[said.span.start] = (shares, word_used)
                    if why is not None:
                        missing.append(f"{said.span.text!r} ({said.span.language or 'no language'}): {why}")
                shares, word_used = done[said.span.start]
                if shares is not None:
                    here += shares[said.at]
                    sources |= word_used
            sounds[segment.syllable], used[segment.syllable] = here, sources
    if missing:
        raise cannot(f"Words of {line.name}'s lyrics that cannot be said: {'; '.join(missing)}", where="text",
                     hint="Nothing was rendered. Give such a word a hint (the voicebank's phoneme keys), write its language, or name a lexicon for its "
                          "language (lexicons: a pronunciation file the person puts in Resources/; Bandroom brings none); get_voices says what the "
                          "voicebank has.")
    for number, here in sounds.items():
        if not here:
            raise cannot(f"Syllable {number} is sung and says nothing: no word is in it", where=f"fit.syllables[{number - 1}]")
    return sounds, used


def _onset(sounds: list[Sound], number: int) -> tuple[int, int]:
    """Where a syllable's note starts among its phonemes (its first vowel, or the glide before it after a consonant),
    and its vowel; the first phoneme for both when it has no vowel."""
    if len(sounds) == 1:
        return 0, 0
    if any(s.type is None for s in sounds):
        raise cannot(f"Syllable {number} says {' '.join(s.key for s in sounds)}, and no dictionary of the voicebank types them all, so where its note "
                     "starts among them is not known", where=f"fit.syllables[{number - 1}]")
    vowel = next((i for i, s in enumerate(sounds) if s.type == VOWEL), None)
    if vowel is None:
        return 0, 0
    glide = vowel >= 2 and sounds[vowel - 1].type in GLIDES and sounds[vowel - 2].type != VOWEL
    return (vowel - 1 if glide else vowel), vowel


def _part(sounds: list[Sound], role: str, number: int) -> tuple[list[Sound], int]:
    """What a syllable's part in a phrase says (``core.phrases``: its role), and where its onset is in it."""
    onset, vowel = _onset(sounds, number)
    if role == WHOLE:
        return sounds, onset
    if role == FIRST:
        return sounds[: vowel + 1], onset
    if role == MIDDLE:
        return [sounds[vowel]], 0
    return sounds[vowel:], 0


def _settings(acoustic: dict[str, Any], vocoder: dict[str, Any]) -> tuple[int, int]:
    """The sample rate and hop size the voicebank and the vocoder hold alike (``core.resources.settings_compared``),
    each a whole number above zero."""
    compared = settings_compared(acoustic["content"], vocoder["content"])
    if compared["settings_differ"] or compared["settings_unknown"]:
        defaulted = f"; the voicebank leaves out {compared['settings_defaulted']}, which hold the format's own values" if compared["settings_defaulted"] else ""
        raise cannot(f"The voicebank {acoustic['path']} and the vocoder {vocoder['path']} do not hold their settings alike: "
                     f"different {compared['settings_differ']}, not known {compared['settings_unknown']}{defaulted}", where="vocoder")
    rate, hop = (voice_setting(acoustic["content"], key) for key in ("sample_rate", "hop_size"))
    # before any number is made from them: frames are counted in whole samples, and a line is kept so
    if not all(isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n) and float(n).is_integer() and n > 0 for n in (rate, hop)):
        raise cannot(f"A line is sung at a whole sample rate and hop size above zero, and {acoustic['path']} gives {_held(acoustic, 'sample_rate')} "
                     f"and {_held(acoustic, 'hop_size')}", where="voice")
    return int(rate), int(hop)


def _asked(acoustic: dict[str, Any]) -> list[str]:
    """The variance parameters a voicebank's acoustic model says it takes (``use_<parameter>_embed`` written true)."""
    return [name for name in VARIANCE_PARAMETERS if acoustic["content"].get(f"use_{name}_embed") is True]


def _variance(config: dict[str, Any]) -> int:
    """How many parameters the variance model predicts (``retake``), as its config writes them true: breathiness and
    tension, from phoneme durations (``predict_dur`` not written true)."""
    where = f"{config['path']}/{config['file']}"
    if config["content"].get("predict_dur") is True:
        raise cannot(f"{where} predicts durations, and its models then take words; this line gives each phoneme's frames", where="voice")
    predicted = tuple(name for name in VARIANCE_PARAMETERS if config["content"].get(f"predict_{name}") is True)
    if predicted != PREDICTED:
        raise cannot(f"{where} predicts {', '.join(predicted) or 'nothing'}; this line is sung with breathiness and tension predicted, and nothing more", where="voice")
    return len(predicted)


# --- the phrases' numbers -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Voice:
    """The configs a vocal track is sung with, as judged: by role (``variance``, ``duration`` and ``pitch`` only when
    the voicebank has them), why each of those it lacks is not there, the sample rate and hop size, how many parameters
    the variance model retakes (None with none), and each config's speaker."""

    configs: dict[str, dict[str, Any]]
    missing: dict[str, str]
    rate: int
    hop: int
    retake: int | None
    speakers: dict[str, dict[str, Any] | None]


def _voice(observed: dict[str, Any]) -> _Voice:
    acoustic, vocoder = _config(observed, "acoustic"), _config(observed, "vocoder")
    rate, hop = _settings(acoustic, vocoder)
    found = {"acoustic": acoustic, "vocoder": vocoder}
    missing = {}
    for role in PREDICTORS:
        config = observed["configs"][role]
        # the voicebank has none: one that is there and cannot be read is refused, and so is a missing variance model
        # whose parameters the acoustic model says it takes
        if config.get("problem") == "missing" and not (role == "variance" and _asked(acoustic)):
            missing[role] = f"{config['path']}/{config['file']} is missing"
            continue
        config = _config(observed, role)
        if tuple(voice_setting(config["content"], key) for key in ("sample_rate", "hop_size")) != (rate, hop):
            raise cannot(f"{config['path']}/{config['file']} gives {_held(config, 'sample_rate')} and {_held(config, 'hop_size')}, and the voicebank is "
                         f"sung at sample rate {rate} and hop size {hop}", where="voice")
        found[role] = config
    retake = _variance(found["variance"]) if "variance" in found else None
    return _Voice(found, missing, rate, hop, retake, {role: _speaker(config) for role, config in found.items() if role != "vocoder"})


def _rests(voice: _Voice) -> bool:
    """Whether the voicebank's pitch model takes note rests (``use_note_rest``, as it holds: not when left out)."""
    return voice_setting(voice.configs["pitch"]["content"], "use_note_rest") is True


def _frame(seconds: float, rate: int, hop: int) -> int:
    """The frame nearest a time (a half rounds up)."""
    return math.floor(seconds * rate / hop + 0.5)


def _read(config: dict[str, Any], speaker: dict[str, Any] | None) -> dict[str, str]:
    """A config's files read, by SHA-256: itself, its phoneme table, its language table when its models take language
    ids (``_language_ids``), and its speaker."""
    tables = (PHONEMES, LANGUAGES) if _language_ids(config) else (PHONEMES,)
    return {"config": config["sha256"], **{key: config["files"][key]["sha256"] for key in tables if "sha256" in config["files"].get(key, {})},
            **({SPEAKERS: speaker["sha256"]} if speaker else {})}


def _phrase(phrase: Phrase, sounds: dict[int, list[Sound]], voice: _Voice) -> tuple[dict[str, Any], list[str]]:
    """Everything decided for one phrase before a model predicts (nothing of where it is in the part: its number and
    its syllables' are not what it is made from), and the roles of the configs it is rendered with."""
    rate, hop = voice.rate, voice.hop
    notes = [(segment, note) for segment in phrase.segments for note in segment.notes]
    for (_, a), (after, b) in zip(notes, notes[1:]):
        if b[0] < a[1]:
            raise cannot(f"A note of syllable {after.syllable} starts at tick {b[0]}, before the note before it ends (tick {a[1]}): lyrics are sung one note "
                         "at a time", where=f"fit.syllables[{after.syllable - 1}]")
    starts = [_frame(note[3], rate, hop) for _, note in notes]
    end = _frame(phrase.end, rate, hop)
    lengths = [b - a for a, b in zip(starts, [*starts[1:], end])]
    keys: list[Sound] = []
    owners: list[Any] = []
    onsets = []
    for segment in phrase.segments:
        part, onset = _part(sounds[segment.syllable], segment.role, segment.syllable)
        onsets.append(len(keys) + onset)
        keys += part
        owners += [segment] * len(part)
    lead = onsets[0]  # the phonemes before the first onset
    groups = [b - a for a, b in zip(onsets, [*onsets[1:], len(keys)])]
    onset_frames = [_frame(segment.notes[0][3], rate, hop) for segment in phrase.segments]
    intervals = [b - a for a, b in zip(onset_frames, [*onset_frames[1:], end])]
    timed = lead > 0 or any(size > 1 for size in groups)
    if timed and "duration" not in voice.configs:
        raise cannot(f"Phrase {phrase.number} says more than one phoneme on a note, or before its first ({' '.join(s.key for s in keys)}), and the voicebank has "
                     f"no duration model to time them: {voice.missing['duration']}", where="voice")
    roles = ["acoustic", *(role for role in PREDICTORS if role in voice.configs and (role != "duration" or timed)), "vocoder"]
    sung = [SILENCE, *(s.key for s in keys), SILENCE]
    first = phrase.segments[0].notes[0][2]
    max_depth = voice_setting(voice.configs["acoustic"]["content"], "max_depth")
    context = _frame(LEAD_SECONDS, rate, hop)
    made: dict[str, Any] = {
        "onset": onset_frames[0], "end": end, "context": context,
        "phonemes": [s.key for s in keys], "lead": lead, "groups": groups, "intervals": intervals,
        "notes": [[note[2], length] for (_, note), length in zip(notes, lengths)],
        "duration": {
            **_ids(voice.configs["duration"], sung[:-1]), "word_div": [1 + lead, *groups], "word_dur": [context, *intervals],
            "ph_midi": [first, *(owner.notes[0][2] for owner in owners)],
        } if timed else None,
        "pitch": {**_ids(voice.configs["pitch"], sung), "steps": PITCH_STEPS, "start": PITCH_START, "expr": 1.0,
                  **({"rests": True} if _rests(voice) else {})} if "pitch" in voice.configs else None,
        "variance": {**_ids(voice.configs["variance"], sung), "steps": VARIANCE_STEPS, "retake": voice.retake} if "variance" in voice.configs else None,
        "acoustic": {**_ids(voice.configs["acoustic"], sung), "steps": ACOUSTIC_STEPS, "gender": 0, "velocity": 1,
                     "depth": None if max_depth is None else min(FULL_DEPTH, max_depth)},
    }
    return made, roles


def _gaps(phrases_made: list[dict[str, Any]]) -> list[int]:
    """The frames free before each phrase's first onset: from the end of the phrase before it, or from the song's start."""
    return [made["onset"] - end for made, end in zip(phrases_made, [0, *(made["end"] for made in phrases_made)])]


def _sung_in(phrases_made: list[dict[str, Any]]) -> dict[tuple[int, int], list[int]]:
    """In which onset's time (its phrase, its place in it) each phrase's first sounds are sung as far as the gap before
    them is too short (the module's rules), with the phrases whose sounds they are: the last onset of the phrase before,
    or for the song's first phrase its own first onset."""
    found: dict[tuple[int, int], list[int]] = {}
    for n in range(len(phrases_made)):
        found.setdefault((n - 1, len(phrases_made[n - 1]["groups"]) - 1) if n else (0, 0), []).append(n)
    return found


@dataclass(frozen=True)
class _Stretch:
    """A time of the song, from one tick to another, with the sounds sung in it ([syllable's number, key] each; none for a
    note's own time) and the first tick it may end at for them to have a frame each, or the note one (``least``: ``end``
    itself when that is enough). It starts with a note, or for the song's first syllable, with the sounds before its
    onset, at the song's start (``first``)."""

    start: int
    end: int
    said: list[tuple[int, str]]
    least: int
    first: bool

    @property
    def short(self) -> bool:
        return self.least > self.end


def _fits(line: Line, sounds: dict[int, list[Sound]], voice: _Voice) -> None:
    """Refused when a note, as written, has less than a frame, or an onset's time less than one for each phoneme sung in
    it. The melody sets two ends to that time, each apart from the other: where the last of the syllable's notes that touch
    ends, for its sounds there, and where the next sung note starts, for these and that one's sounds before its onset. For
    the song's first syllable both are counted from the song's start too, with the sounds before its onset. So the first
    sounds of a phrase that have no room in the gap have it there (``_sung_in``)."""
    def room(start: int, end: int) -> int:
        """The frames from one tick to another."""
        return _frame(line.times.seconds(end), voice.rate, voice.hop) - _frame(line.times.seconds(start), voice.rate, voice.hop)

    def named(segment: Segment, sounds: list[Sound]) -> list[tuple[int, str]]:
        return [(segment.syllable, s.key) for s in sounds]

    def until(end: int, froms: list[tuple[int, list[tuple[int, str]], bool]]) -> _Stretch:
        """Of the stretches to tick ``end`` ([start, sounds, whether from the song's start] each), the one that asks the most of it."""
        return max((_Stretch(start, end, said, next(tick for tick in itertools.count(end) if room(start, tick) >= max(1, len(said))), first)
                    for start, said, first in froms), key=lambda stretch: stretch.least)

    parts = [(segment, *_part(sounds[segment.syllable], segment.role, segment.syllable)) for phrase in line.phrases for segment in phrase.segments]
    for n, (segment, said, onset) in enumerate(parts):
        then, next_said, next_onset = parts[n + 1] if n + 1 < len(parts) else (None, [], 0)
        begins, own, after = segment.notes[0][0], named(segment, said[onset:]), named(then, next_said[:next_onset])
        froms = [(begins, own, False), *([(0, named(segment, said), True)] if n == 0 and onset else [])]
        for at, note in enumerate(segment.notes):
            last = at == len(segment.notes) - 1
            following = segment.notes[at + 1] if not last else then.notes[0] if then else None
            to_end = until(note[1], [*(froms if last else []), (note[0], [], False)])
            to_next = until(following[0], [(start, says + after, first) for start, says, first in froms]) if last and after else None
            if to_end.short or to_next and to_next.short:
                # the song's first note may be moved later as it is instead, when the next one leaves it all its room there
                later = to_end.least - to_end.end
                enough = (to_end.first and len(segment.notes) == 1 and room(begins + later, to_end.least) >= len(own) and not (to_next and to_next.short)
                          and (following is None or to_end.least <= following[0] and room(begins + later, following[0]) >= len(own) + len(after)))
                raise _too_short(line, segment, note, then, following, to_end, to_next, later if enough else 0)


def _too_short(line: Line, segment: Segment, note: tuple, then: Segment | None, following: tuple | None,
               to_end: _Stretch, to_next: _Stretch | None, moved: int) -> BandroomError:
    """The refusal of a syllable's part ``segment`` at its ``note`` (``_fits``), in the song's ticks: each stretch too short
    for its sounds, with what it has and what it needs, and a change of the melody that gives them room: where the note
    has to end, where the one ``following`` it (of the part ``then``, when it is the last) has to start (after that end,
    too), or both; or, when that alone is enough, the note ``moved`` later."""
    def place(tick: int) -> str:
        return format_position(tick, line.bars)

    def named(part: Segment) -> str:
        return f'syllable {part.syllable} ("{" ".join(said.pieces[said.at] for said in part.said)}")'

    def ticks(count: int) -> str:
        return f"{count} tick{'' if count == 1 else 's'}"

    def told(stretch: _Stretch, to: str) -> str:
        def long(end: int) -> str:
            return f"{ticks(end - stretch.start)} ({1000 * (line.times.seconds(end) - line.times.seconds(stretch.start)):.1f} ms)"

        sounds = [f"{' '.join(key for _, key in said)} of syllable {number}" for number, said in itertools.groupby(stretch.said, key=lambda one: one[0])]
        whole = stretch is to_end and stretch.start == note[0]  # one note, from its start to its end
        start = "the song's start" if stretch.first else "the start" if whole else f"the start of its note at {place(stretch.start)}"
        return f"{long(stretch.end)} from {start} to {to}, and at least {long(stretch.least)} needed for {' and '.join(sounds) or 'a note'}"

    short = [told(to_end, f"the end of its note at {place(note[0])}")] if to_end.short else []
    if to_next and to_next.short:
        short.append(told(to_next, f"the note of {named(then)} at {place(following[0])}"))
    starts = max(to_end.least, to_next.least if to_next else 0)  # the first tick the next note may start at
    edits = ["add a bar at the end of the song"] if max(to_end.least, starts + 1 if following else 0) > line.times.end else []
    if to_end.short:
        edits.append(f"give the note at {place(note[0])} a length of {ticks(to_end.least - note[0])}")
    if following and following[0] < starts:
        edits.append(f"start the note at {place(following[0])} {ticks(starts - following[0])} later{', ending where it does now' if starts < following[1] else ''}")
    return cannot(f"There is too little time for {named(segment)}: {'; '.join(short)}", where=f"fit.syllables[{segment.syllable - 1}]",
                  hint=f"Nothing was sung. In the melody the lyrics are fitted to, {' and '.join(edits)}{f', or move it {ticks(moved)} later' if moved else ''}.")


def plan(line: Line, observed: dict[str, Any]) -> dict[str, Any]:
    """Everything the page needs to render ``line`` with the files ``observed`` (``engine.singing_inputs``, as
    ``inputs`` asks), or why it cannot be rendered now (CANNOT_SING, VOICE_UNAVAILABLE): the request (each phrase's
    numbers before any prediction, ``_phrase``; the input; every model and file it is made with) and its ``identity``;
    apart from them, the part's name and track, each phrase's number, what each config's speaker is, what the voicebank
    predicts (``predict``), and the predictors this request would be given if the voicebank had them and it lacks now
    (``lost``, which ``changed_from`` tells)."""
    voice = _voice(observed)
    sounds, used = _pronounced(line, observed)
    record = line.record
    made, roles, sources = [], [], set()
    for phrase in line.phrases:
        one, its = _phrase(phrase, sounds, voice)
        made.append(one)
        roles += its
        sources |= set().union(*(used[segment.syllable] for segment in phrase.segments))
    _fits(line, sounds, voice)
    roles = list(dict.fromkeys(role for role in ("acoustic", *PREDICTORS, "vocoder") if role in roles))
    read = {role: _read(voice.configs[role], voice.speakers.get(role)) for role in roles}
    for source in sorted(sources):
        kind, language = source.split(" ", 1)
        read[source] = {FILE: observed[f"{kind}s" if kind == "lexicon" else "dictionaries"][language]["sha256"]}
    request: dict[str, Any] = {
        "engine": ENGINE, "voice": record["voice"], "vocoder": record["vocoder"],
        "lexicons": {source.split(" ", 1)[1]: record["lexicons"][source.split(" ", 1)[1]] for source in sorted(sources) if source.startswith("lexicon ")},
        "input": line.input, "rate": voice.rate, "hop": voice.hop, "pad": PAD_FRAMES, "phrases": made,
        "models": {name: _named(voice.configs[role], key) for name, (role, key) in MODELS.items() if role in roles},  # each {path, sha256, size}
        "read": read,
    }
    would = {"variance", "pitch", *(["duration"] if any(one["duration"] for one in made) else [])}  # given to it whenever the voicebank has them
    return {
        **request, "identity": sha256_hex(request), "name": line.name, "track": line.track,
        "phrases": [{**one, "phrase": phrase.number} for one, phrase in zip(made, line.phrases)],
        "speakers": {role: speaker and speaker["vector"] for role, speaker in voice.speakers.items()},
        "predict": {
            "variance": "the voicebank's variance model: breathiness, tension" if "variance" in voice.configs
                        else f"none: {voice.missing['variance']}, and its acoustic model asks for none of {', '.join(VARIANCE_PARAMETERS)}",
            "duration": "the voicebank's duration model, where a note says more than one phoneme" if "duration" in voice.configs
                        else f"none: {voice.missing['duration']}, so each note says one phoneme",
            "pitch": "the voicebank's pitch model" if "pitch" in voice.configs else f"none: {voice.missing['pitch']}, so the notes' own pitch is sung",
        },
        "lost": sorted(would & set(voice.missing)),
    }


def hertz(pitch: float) -> float:
    """A MIDI note number's frequency, in equal temperament with A4 at 440 Hz."""
    return A4_HZ * 2 ** ((pitch - A4) / 12)


def _bad(what: str, why: str) -> BandroomError:
    return BandroomError("BAD_PREDICTION", f"The {what} sent for this phrase: {why}", where=what, hint="Nothing was kept. Sing again.")


def _numbers(given: Any, count: int, what: str) -> list[float]:
    if not (isinstance(given, list) and len(given) == count
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in given)):
        raise _bad(what, f"not {count} finite numbers")
    return [float(x) for x in given]


def _spread(total: int, weights: list[float]) -> list[int]:
    """``total`` frames shared by ``weights``: a frame each, and the rest as the weights share it, the rounding carried
    over from one to the next (``total`` is at least their count)."""
    shares = [max(w, 0.0) for w in weights]
    whole = 0.0
    for share in shares:
        whole += share
    if whole <= 0:
        shares, whole = [1.0] * len(shares), float(len(shares))
    rest, out, placed, carried = total - len(shares), [], 0, 0.0
    for i, share in enumerate(shares):
        carried += share
        to = rest if i == len(shares) - 1 else math.floor(carried / whole * rest + 0.5)
        out.append(1 + to - placed)
        placed = to
    return out


def _give_way(frames: int, wanted: list[int], least: list[int]) -> list[int]:
    """``frames`` shared by sounds that want ``wanted`` frames each and are given ``least`` in any case (``frames`` holds
    those): each what it wants when they all fit; otherwise the longest give way, down to one length above their least
    (where it does not come out even, the later of them a frame longer), and the shorter ones keep what they want."""
    out, left = list(least), frames - sum(least)
    order = sorted(range(len(wanted)), key=lambda i: wanted[i] - least[i])
    for done, i in enumerate(order):
        more = min(wanted[i] - least[i], left // (len(order) - done))
        out[i] += more
        left -= more
    return out


def _wanted(made: dict[str, Any], durations: Any) -> list[list[int]]:
    """The frames a phrase's phonemes want, from the durations the duration model predicted for it (the module's rules):
    those before its first onset, then those of each onset, which fill the time to the next one or to the phrase's end
    as written."""
    lead, groups, intervals = made["lead"], made["groups"], made["intervals"]
    if made["duration"] is None:
        if durations is not None:
            raise _bad("durations", "this phrase's durations are not predicted")
        return [[], *([frames] for frames in intervals)]
    predicted = _numbers(durations, 1 + lead + sum(groups), "durations")
    before = max(lead, min(math.floor(sum(predicted[1 : 1 + lead]) + 0.5), made["context"]))
    out, at = [_spread(before, predicted[1 : 1 + lead])], 1 + lead
    for size, frames in zip(groups, intervals):
        out.append(_spread(frames, predicted[at : at + size]))
        at += size
    return out


def _timed(phrases_made: list[dict[str, Any]], durations: list[Any]) -> list[tuple[int, list[int]]]:
    """When every phrase of the track is sung, decided once for all of them (the module's rules): the frame each
    phrase's first sound starts on, from the song's start, and its phonemes' frames, one after another from there. No
    phrase starts before the one before it ends."""
    sounds = [_wanted(made, given) for made, given in zip(phrases_made, durations)]
    gaps = _gaps(phrases_made)
    inside = [0] * len(sounds)  # of each phrase's first sounds, the frames sung in an onset's time (``_sung_in``)
    for (n, at), others in _sung_in(phrases_made).items():
        own = sounds[n][1 + at]
        shared = _give_way(sum(own), [*own, *(max(0, sum(sounds[k][0]) - gaps[k]) for k in others)],
                         [*(1 for _ in own), *(max(0, len(sounds[k][0]) - gaps[k]) for k in others)])
        sounds[n][1 + at] = shared[: len(own)]
        for k, frames in zip(others, shared[len(own) :]):
            inside[k] = frames
    out = []
    for n, (made, (first, *rest)) in enumerate(zip(phrases_made, sounds)):
        before = min(sum(first), gaps[n] + inside[n])
        onset = made["onset"] + (inside[n] if n == 0 else 0)  # only the song's first onset is late
        out.append((onset - before, [*_give_way(before, first, [1] * len(first)), *(frames for part in rest for frames in part)]))
    return out


def staged(phrases_made: list[dict[str, Any]], predicted: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each phrase's next step from what the page's models predicted for the track (``phrases_made``: its request's
    phrases, made again now; ``predicted``: for each, {durations, pitch}, one a model has not predicted yet or does not
    predict left out). With no pitch yet and a pitch model, what the pitch model is given (``next`` "pitch": each token's
    frames, the frames in all, each note's MIDI number and frames, and for a model that takes note rests which notes are
    rests: ``note_rest``); otherwise what the variance and acoustic models and the vocoder are given (``next`` "final":
    each token's frames, each frame's pitch in MIDI numbers and Hz, the frame the kept waveform starts at, and the cut:
    from which frame of the waveform, for how many: its sounds, without the ``SP`` around them). Every phrase's times are
    those of ``_timed``. BAD_PREDICTION when what was sent is not what a phrase takes."""
    timed = _timed(phrases_made, [given.get("durations") for given in predicted])
    return [_step(made, start, sounds, given.get("pitch")) for made, (start, sounds), given in zip(phrases_made, timed, predicted)]


def _step(made: dict[str, Any], start: int, sounds: list[int], pitch: Any) -> dict[str, Any]:
    """A phrase's next step (``staged``), sung from the frame ``start`` with its phonemes' frames ``sounds``."""
    length = sum(sounds)
    durations, frames = [PAD_FRAMES, *sounds, PAD_FRAMES], PAD_FRAMES + length + PAD_FRAMES
    before = made["onset"] - start  # what is sung before the first note as written
    notes, at = [], before
    for midi, count in made["notes"]:  # as written, as far as the phrase is sung
        if at < length:
            notes.append([midi, min(count, length - at)])
        at += count
    rests = made["pitch"] is not None and made["pitch"].get("rests") is True
    sung = len(notes)
    if rests:  # the frames before the first note and after the last, as rests at the pitch of the note beside each
        notes = [[notes[0][0], PAD_FRAMES + before], *notes, [notes[-1][0], PAD_FRAMES]]
    else:
        notes[0][1] += PAD_FRAMES + before
        notes[-1][1] += PAD_FRAMES
    if made["pitch"] is not None and pitch is None:
        return {"next": "pitch", "durations": durations, "frames": frames, "note_midi": [float(p) for p, _ in notes], "note_dur": [n for _, n in notes],
                **({"note_rest": [True, *([False] * sung), True]} if rests else {})}
    if made["pitch"] is None:
        if pitch is not None:
            raise _bad("pitch", "this phrase's pitch is not predicted")
        curve = [float(p) for p, n in notes for _ in range(n)]
    else:
        curve = _numbers(pitch, frames, "pitch")
    return {"next": "final", "durations": durations, "frames": frames, "pitch": curve, "f0": [hertz(p) for p in curve],
            "start": start, "crop": {"offset": PAD_FRAMES, "frames": length}}


def rendering(made: dict[str, Any], identity: Any) -> dict[str, Any]:
    """The request made now (``plan``), while it is the one the page is rendering (``identity``): SUNG_LINE_CHANGED
    when the lyrics, or the files they are rendered with, changed since; nothing of an older request is taken."""
    if identity != made["identity"]:
        raise BandroomError("SUNG_LINE_CHANGED", f"{made['name']}, or the files it is rendered with, changed while it was rendered",
                            where="track", hint="Nothing was kept. Render it again.")
    return made


def kept(made: dict[str, Any], identity: Any, predicted: list[dict[str, Any]], samples: list[bytes]) -> tuple[dict[str, Any], bytes]:
    """The render the work keeps for a part the page rendered, and its waveform: ``made`` is its request made again
    from the song and the files as they are now (``plan``), ``identity`` the one the page rendered, and for each phrase
    in order what its models predicted ({durations, pitch}) and the cut waveform the page sent. Refused
    (SUNG_LINE_CHANGED) when the request is not the one rendered, (BAD_PREDICTION) as ``staged`` says, and
    (BAD_SAMPLES) when a phrase's samples are not one finite float32 for each of its cut's frames' samples. The
    waveform is each phrase's cut at its own frame, silence between (the module's rules); the render's own identity is
    its SHA-256, apart from the request's; its evidence what each phrase was rendered with; ``known`` what the part was
    rendered with, kept for it apart from the render (``known``)."""
    rendering(made, identity)
    phrases_made = made["phrases"]
    if len(predicted) != len(phrases_made) or len(samples) != len(phrases_made):
        raise _bad("phrases", f"not the {len(phrases_made)} phrases of the track")
    hop = made["hop"]  # a whole number above zero (``_settings``)
    finals = staged(phrases_made, predicted)
    for phrase, final, data in zip(phrases_made, finals, samples):
        if final["next"] != "final":
            raise _bad("pitch", f"none was sent for phrase {phrase['phrase']}, and the voicebank predicts it")
        count = final["crop"]["frames"] * hop
        if len(data) != count * SAMPLE_BYTES:
            raise BandroomError("BAD_SAMPLES", f"Phrase {phrase['phrase']} has {count} samples, and {len(data)} bytes were sent", where="samples",
                                hint=f"Send its samples as float32, little-endian ({count * SAMPLE_BYTES} bytes). Nothing was kept.")
        if not all(math.isfinite(x) for (x,) in struct.iter_unpack("<f", data)):
            raise BandroomError("BAD_SAMPLES", f"A sample sent for phrase {phrase['phrase']} is not a finite number", where="samples", hint="Nothing was kept.")
    start = finals[0]["start"]
    frames = phrases_made[-1]["end"] - start
    waveform = bytearray(frames * hop * SAMPLE_BYTES)  # zeros: silence where no phrase is
    for final, data in zip(finals, samples):
        at = (final["start"] - start) * hop * SAMPLE_BYTES
        waveform[at : at + len(data)] = data
    made_with = provenance(made)
    row = {
        "track": made["track"], "input": made["input"], "identity": made["identity"],
        "rate": made["rate"], "hop": hop, "start": start, "frames": frames, "sha256": hashlib.sha256(waveform).hexdigest(),
        "provenance": made_with, "known": known(made_with),
        "evidence": {"phrases": [{
            "phonemes": [SILENCE, *phrase["phonemes"], SILENCE], "durations": final["durations"], "pitch": final["pitch"],
            "predicted": {"duration": phrase["duration"] is not None, "pitch": phrase["pitch"] is not None},
            "render": {"start": final["start"] - final["crop"]["offset"], "frames": final["frames"]}, "crop": final["crop"],
        } for phrase, final in zip(phrases_made, finals)]},
    }
    return row, bytes(waveform)


def provenance(made: dict[str, Any]) -> dict[str, Any]:
    """What a render was made with, as it keeps it: the engine, the voice, vocoder and lexicons named, every model and
    file read, by SHA-256, and the predictors it would have been given and the voicebank lacked (``lost``, ``plan``)."""
    return {key: made[key] for key in ("engine", "voice", "vocoder", "lexicons", "models", "read", "lost")}


def _choice(role: str) -> str:
    """The choice of the vocal track a file read is read for: a lexicon its own, the vocoder's config the vocoder, the rest
    (the voicebank's configs and dictionaries) the voice."""
    return role if role.startswith("lexicon ") else "vocoder" if role == "vocoder" else "voice"


def _chosen(provenance: dict[str, Any], choice: str) -> Any:
    if choice.startswith("lexicon "):
        return provenance.get("lexicons", {}).get(choice.split(" ", 1)[1])
    return provenance[choice]


PREDICTOR = "predictor"  # a fact of ``known``: whether the voicebank's variance, duration or pitch model was there (``_presence``)


def _presence(provenance: dict[str, Any], role: str) -> bool | None:
    """Whether a render, or a new render's request, was made with the voicebank's predictor ``role`` (True), is known to
    have been made without it (False: it would have been given it, and the voicebank lacked it: ``lost``), or neither
    (None: a duration model no phrase of the music needed)."""
    if role in provenance.get("read", {}):
        return True
    return False if role in provenance.get("lost", ()) else None


def _facts(provenance: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Each fact of what a render, or a new render's request, was made with (``provenance``): (its name: the choice it
    is read for, as ``_choice`` gives it, what the track named for that choice and where the fact is, as canonical
    JSON; its value, as canonical JSON; what it is called when it changed). The facts: each model (by name) and file
    (by role, a config's by role and name) read, the engine (of the voice), and whether each predictor of the voicebank
    was there (``_presence``), told both ways: one it was made with and the voicebank lacks now (``<role> (missing
    now)``), and one it was made without and the voicebank has now (``<role> (missing before)``)."""
    facts = [(_choice(MODELS[name][0]), ("models", name), model, name) for name, model in sorted(provenance["models"].items())]
    facts += [(_choice(role), ("read", role, key), sha, role if key == FILE else f"{role} {key}")
              for role in sorted(provenance["read"]) for key, sha in sorted(provenance["read"][role].items())]
    facts += [("voice", (PREDICTOR, role), present, f"{role} (missing {'before' if present else 'now'})")
              for role in PREDICTORS if (present := _presence(provenance, role)) is not None]
    facts.append(("voice", ("engine",), provenance["engine"], "engine"))
    return [(canonical_json([choice, _chosen(provenance, choice), *path]), canonical_json(value), called) for choice, path, value, called in facts]


def known(provenance: dict[str, Any]) -> dict[str, str]:
    """What a render was made with (``provenance``), as the work keeps it for its vocal track apart from the render
    (``engine/work.mjs`` store: each fact in place of the part's fact of that name, so the part keeps the newest value
    of each fact of every choice it was rendered with): each fact's value by its name (``_facts``)."""
    return {name: value for name, value, _ in _facts(provenance)}


def changed_from(now: dict[str, Any], was: dict[str, str]) -> list[str] | None:
    """What a new render would be made with (``now``: its ``provenance``) that the part was rendered with otherwise
    (``was``: ``core.vocals.Vocal.known``, whatever render it keeps now, played or not): the facts (``_facts``) the
    part keeps for the same choice, as the track names it now, with another value. A choice the part was never rendered
    with, or a fact never read with it, has nothing to compare: one named anew is the track's new choice and is not
    told. What each changed fact is called, None when nothing differs. Which render plays is not decided here."""
    files = [called for name, value, called in _facts(now) if was.get(name, value) != value]
    return files or None


def marked(made: dict[str, Any], part: Any) -> dict[str, Any]:
    """A plan (``plan``) with how the vocal track (``core.vocals.Vocal``) stands to it: the render it plays (``render``:
    its id, or None) and what a new render would be made with that the track was rendered with otherwise
    (``changed_from``), which only the person confirms. A render is made each time one is asked for, the same input as
    the kept render's included."""
    current = part.current
    return {**made, "render": current["id"] if current else None, "changed_from": changed_from(provenance(made), part.known)}
