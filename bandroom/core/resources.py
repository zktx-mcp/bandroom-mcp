"""Voicebanks and vocoders in the project's ``resources/`` folder, judged once from what the server's reader
observed (``engine.observe_resources``, which runs ``engine/resources.mjs``). The list of them (``voices_view``, the
``get_voices`` tool) and what is known of the voice and vocoder a lyrics names (``chosen``, in ``detail="lyrics"``)
both read this judgement.

What the reader observed:

- ``resources``: how ``resources/`` itself stands, "folder" or a problem;
- ``unexamined``: each place under it that was not looked into, as [path, problem];
- ``configs``: each ``dsconfig.yaml`` and ``vocoder.yaml`` found, by its folder (``path``, inside ``resources/``) and
  ``file``. Each has its ``content`` (the YAML mapping, as JSON), ``files`` (how each file it names stands, "file" or
  a problem, with the vocoder's model by the engine's own name for it where the config leaves it out) and, when the
  language table it names was read, ``language_ids`` (that JSON object's keys); one that could not be read as a mapping,
  or a name of one held by something other than a file, has a ``problem`` instead;
- ``banks``: each folder with a ``character.txt`` (``path``): how that stands (``character``), what the
  ``character.yaml`` beside it says it is (``singer_type``, when it does), whether an ``enuconfig.yaml`` is there
  (``enuconfig``), the voice colors its subbanks name (``colors``; ``suffixes``: the suffix each is given there) and its
  prefix maps do (``map_colors``), in the engine's order, and ``yaml_problem`` when the ``character.yaml`` could not be
  read;
- ``requested``: how each folder asked about (a lyrics' voice and vocoder) stands, "folder" or a problem, looked at
  part by part from ``resources/`` as a config's files are;
- ``engine``: what the singing engine says of itself (``engine.vocal.about``), ready to sing or not, or None where nothing says it: what it takes a
  config to hold where a key is left out is only known from there.

The problems, as observed:

- "missing": not there, in a folder that was looked into;
- "link": a link, not followed, so what it leads to was not looked at;
- "outside": a path that is absolute or leaves ``resources/``, not looked at;
- "not_file", "not_folder": something else is there, or a part on the way is not a folder;
- "unreadable": there, but this computer did not let it be read or listed;
- "invalid": read, but not YAML or JSON of the shape it must be.

Only "missing" says a thing is not there.

The judgement:

- A voicebank is a folder with a ``character.txt``, as OpenUtau finds one, and its ``type`` is what OpenUtau takes it to
  be (``_type``): ``CLASSIC``, sung from its recordings, or ``DIFFSINGER``, sung by its models. One of another type is
  not one the engine sings (``OTHER_TYPE``).
- A DiffSinger voicebank's ``dsconfig.yaml`` declares an acoustic model (``acoustic``, text); a folder with such a config
  and no ``character.txt`` is told as one too, with its ``character`` missing: the engine takes it only with one. Any
  other ``dsconfig.yaml`` is not a voicebank (``NOT_ACOUSTIC``); a duration or pitch model has one. Each folder is judged
  by its own files, so a folder inside a voicebank can be another voicebank.
- A vocoder is the folder of a ``vocoder.yaml``. A DiffSinger voicebank is sung with one, and a Classic one with none. A
  voicebank's own vocoder (``BUNDLED``) is one only when its config was read; a refused one is a problem at that place,
  as anywhere.
- Why there is no voicebank or vocoder in a folder (``Resources.problem``) is decided once for every place: its own
  files' problem; else the first place on the way, ``resources/`` itself included, that was not looked into; else
  how the folder itself stands; else "missing".
- What a voicebank says of its languages is kept by where it is said, as observed, and none of it is taken for
  another (``_claims``): ``language_ids`` (the keys of the table its ``languages`` names) and ``dictionaries`` (the
  keys of its ``dictionaries``), with ``num_lang`` and ``use_lang_id`` as written. Whether a language is among them is
  by exact text, with no case, region or other equivalence. None of it says the voicebank sings that language, or how
  well.
- What a config holds for one of the ``SETTINGS`` (``_setting``) is what it writes; for one it leaves out, what the engine
  takes it to hold, told apart from what is written (``settings_defaulted``); not known for one left out where there is no
  engine to say, or written as something else than its kind. No key is read as another (``fmin`` is not ``mel_fmin``).
- A DiffSinger voicebank and a vocoder agree (``compare``) as OpenUtau's renderer decides it (DiffSingerRenderer.cs,
  InvokeDiffsinger): each setting is one it takes on both sides and the same on both, but for ``mel_base``, which it
  converts; and both their models are files that are there. A setting not known on either side is unknown, never equal.
  Agreement is what was compared; it does not promise how the pair sounds.
- Which expression a voice takes (``Resources.expression``) is the engine's own table of its controls (``expressions``:
  each control with the types of voice whose renderer takes it, whether it needs voice colors, and for a DiffSinger one
  the switch of a config that says a model has the input for it: ``{file, key}``, off where it is left out), held against
  the configs read here. A DiffSinger voice has a color by the speaker its ``dsconfig.yaml`` names for the suffix the
  color is given (``_spoken``): without one there is none to mix in or sing with. One the engine takes is given to the
  voice; how much is heard of it is the voice's own.
- Only folders a lyrics' voice or vocoder can name (``is_visible_path``) are listed.
"""

from __future__ import annotations

from typing import Any

from bandroom.core.sounds import is_visible_path

DSCONFIG, VOCODER_CONFIG, CHARACTER = "dsconfig.yaml", "vocoder.yaml", "character.txt"
VOICE_FILES, VOCODER_FILES = (CHARACTER, DSCONFIG), (VOCODER_CONFIG,)  # what makes a folder a voicebank, or a vocoder
CLASSIC, DIFFSINGER = "utau", "diffsinger"  # the types of voice the engine sings, by OpenUtau's names of them
_TYPES = frozenset({CLASSIC, "enunu", DIFFSINGER, "voicevox"})  # every one a character.yaml can say (SingerTypeUtils)
BUNDLED = "dsvocoder"  # the folder in which a voicebank keeps a vocoder of its own (as an OpenUtau DiffSinger singer does)
FOLDER, FILE, MISSING = "folder", "file", "missing"
NOT_ACOUSTIC = "not_acoustic"  # a dsconfig.yaml that declares no acoustic model: not a voicebank
OTHER_TYPE = "other_type"  # a voicebank of a type the engine does not sing
NONE_NAMED = "none_named"  # a DiffSinger voice and no vocoder: the track cannot be sung
# What the engine compares of a voicebank and a vocoder.
SETTINGS = ("sample_rate", "hop_size", "win_size", "fft_size", "num_mel_bins", "mel_fmin", "mel_fmax", "mel_scale", "mel_base")
_CONVERTED = "mel_base"  # the one the engine converts from the voicebank's to the vocoder's
_NEAR = 1e-5  # how far apart it takes two frequencies for the same
_TAKEN = {"num_mel_bins": lambda bins: 1 <= bins <= 255, "mel_scale": ("slaney", "htk").__contains__, "mel_base": ("10", "e").__contains__}
_TEXT_SETTINGS = frozenset({"mel_scale", "mel_base"})
_AS_WRITTEN = (("num_lang", "num_lang"), ("use_lang_id", "use_lang_id"), ("vocoder", "vocoder_name"))  # config key, answer key


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _setting(content: dict[str, Any], name: str, defaults: dict[str, Any]) -> Any:
    """One of the ``SETTINGS`` as a config holds it: as written; where it is left out, the engine's own value
    (``defaults``); None when neither is known, or it is written otherwise than as its kind: text for ``mel_scale`` and
    ``mel_base`` (10 is written as a number too), a number for the rest."""
    value = content[name] if name in content else defaults.get(name)
    if name in _TEXT_SETTINGS:
        return str(value) if isinstance(value, str) or (name == "mel_base" and _is_number(value)) else None
    return value if _is_number(value) else None


def _defaulted(content: dict[str, Any], defaults: dict[str, Any]) -> dict[str, list[str]]:
    """The ``SETTINGS`` a config leaves out and holds by the engine's own value (``settings_defaulted``), when any."""
    names = [name for name in SETTINGS if name not in content and name in defaults]
    return {"settings_defaulted": names} if names else {}


def _claims(config: dict[str, Any] | None) -> dict[str, list[str] | None]:
    """The languages a voicebank's config names, by where it names them: the keys of its language table
    (``language_ids``) and of its ``dictionaries``; None where they are not known (not written, or not read)."""
    dictionaries = config["content"].get("dictionaries") if config is not None else None
    return {"language_ids": config.get("language_ids") if config is not None else None,
            "dictionaries": list(dictionaries) if isinstance(dictionaries, dict) else None}


def _type(bank: dict[str, Any], has_dsconfig: bool) -> str:
    """The type OpenUtau takes a voicebank for (VoicebankLoader.LoadInfo): what its ``character.yaml`` says, else by the
    configuration beside it."""
    said = bank.get("singer_type")
    if said in _TYPES:
        return said
    return "enunu" if bank["enuconfig"] else DIFFSINGER if has_dsconfig else CLASSIC


def voice_type(observed: dict[str, Any] | None) -> str | None:
    """The type of the one voicebank ``engine/resources.mjs voice`` observed; None when none is there."""
    return None if observed is None else _type(observed, observed["dsconfig"])


def _colors(found: dict[str, Any]) -> list[str]:
    """The colors a voice can be sung in, as the engine takes them: its subbanks', and a Classic one's without any, its
    prefix maps' (VoicebankLoader.LoadSubbanks; a DiffSinger voice is loaded without them)."""
    bank = found["bank"]
    return [] if bank is None else bank["colors"] or (bank["map_colors"] if found["type"] == CLASSIC else [])


def _spoken(found: dict[str, Any]) -> list[str]:
    """The colors of a DiffSinger voice whose suffix is a speaker its config names, by its whole name or the last parts of
    its path (DiffSingerSpeakerEmbedManager.getSpeakerIndexBySuffix): for another the engine takes the first speaker."""
    speakers = found["config"]["content"].get("speakers")
    named = [f"/{name}".replace("\\", "/") for name in speakers] if isinstance(speakers, list) else []
    return [color for color in _colors(found) if any(name.endswith(f"/{found['bank']['suffixes'][color]}".replace("\\", "/")) for name in named)]


def _uncolored(found: dict[str, Any]) -> str | None:
    """Why a voice has no color to sing in, or None when it has one."""
    if not any(_colors(found)):
        return "the voicebank names no voice colors"
    if found["type"] == DIFFSINGER and not _spoken(found):
        return f"its {DSCONFIG} names no speaker for any of its voice colors"
    return None


class Resources:
    """What ``resources/`` holds for singing, judged from one observation."""

    def __init__(self, observed: dict[str, Any]) -> None:
        self.folder: str = observed["resources"]
        self.unexamined: dict[str, str] = {path: problem for path, problem in observed["unexamined"]}
        self.requested: dict[str, str] = observed["requested"]
        self.engine: dict[str, Any] = observed["engine"] or {"dsconfig": {}, "vocoder": {}, "expressions": {}}
        self.voices: dict[str, dict[str, Any]] = {}  # {type, bank: None without a character.txt, config: a DiffSinger one's}
        self.vocoders: dict[str, dict[str, Any]] = {}
        self.refused: dict[tuple[str, str], str] = {}  # (folder, file): why it is no voicebank or vocoder
        self.configs = configs = {(config["path"], config["file"]): config for config in observed["configs"]}
        banks = {bank["path"]: bank for bank in observed["banks"]}
        for path, bank in banks.items():
            kind = _type(bank, (path, DSCONFIG) in configs)
            if kind not in (CLASSIC, DIFFSINGER):
                self.refused[(path, CHARACTER)] = OTHER_TYPE
            elif kind == DIFFSINGER and (path, DSCONFIG) not in configs:
                self.refused[(path, DSCONFIG)] = MISSING
            elif kind == CLASSIC and bank["character"] != FILE:
                self.refused[(path, CHARACTER)] = bank["character"]
            elif kind == CLASSIC:
                self.voices[path] = {"type": CLASSIC, "bank": bank, "config": None}
        for where, config in configs.items():
            path, file = where
            if path in self.voices and file == DSCONFIG or (path, CHARACTER) in self.refused and file == DSCONFIG:
                continue  # the folder's type is another
            if "problem" in config:
                self.refused[where] = config["problem"]
            elif file == VOCODER_CONFIG:
                self.vocoders[path] = config
            elif isinstance(config["content"].get("acoustic"), str):
                self.voices[path] = {"type": DIFFSINGER, "bank": banks.get(path), "config": config}
            else:
                self.refused[where] = NOT_ACOUSTIC

    def problem(self, path: str, files: tuple[str, ...]) -> str | None:
        """Why there is no voicebank (``files``: ``VOICE_FILES``) or vocoder (``VOCODER_FILES``) in the folder ``path``,
        or None when there is one: its own files' problem (``NOT_ACOUSTIC`` and ``OTHER_TYPE`` included); else the
        problem of the first place on the way that was not looked into, from ``resources/`` itself (``""``) to the
        folder; else how the folder stands when it was asked about (``requested``: a file there is "not_folder"); else
        ``MISSING``."""
        if path in (self.voices if files == VOICE_FILES else self.vocoders):
            return None
        for file in files:
            if (path, file) in self.refused:
                return self.refused[(path, file)]
        parts = path.split("/")
        for place in ("/".join(parts[:n]) for n in range(len(parts) + 1)):
            if place == "" and self.folder != FOLDER:
                return self.folder
            if place in self.unexamined:
                return self.unexamined[place]
        standing = self.requested.get(path, FOLDER)
        return standing if standing != FOLDER else MISSING

    def expression(self, path: str, vocoder: str | None) -> dict[str, Any]:
        """What the voicebank in ``path`` takes of the expression a vocal track can be written with, as far as its files
        and those of ``vocoder`` say (None: none is named): the controls it takes (``taken``), those it does not and why
        (``not_taken``), and those that cannot be told and why (``not_known``)."""
        found = self.voices[path]
        kind, uncolored = found["type"], _uncolored(found)
        taken: list[str] = []
        not_taken: dict[str, str] = {}
        not_known: dict[str, str] = {}
        for name, control in self.engine["expressions"].items():
            needs = control.get("needs") if kind == DIFFSINGER else None
            if not control[kind]:
                not_taken[name] = f"no {kind} voice takes it"
            elif control.get("colors") and "yaml_problem" in (found["bank"] or {}):
                not_known[name] = "its character.yaml, which names its voice colors, could not be read"
            elif control.get("colors") and uncolored is not None:
                not_taken[name] = uncolored
            elif needs is None:
                taken.append(name)
            elif needs["file"] == VOCODER_CONFIG and vocoder is None:
                not_known[name] = f"it depends on the vocoder ({needs['key']} in its {VOCODER_CONFIG})"
            else:
                folder, _, file = needs["file"].rpartition("/")
                at = vocoder if file == VOCODER_CONFIG else f"{path}/{folder}" if folder else path
                config = self.configs.get((at, file), {})
                if "content" in config:
                    if config["content"].get(needs["key"]) is True:
                        taken.append(name)
                    else:
                        not_taken[name] = f"{needs['key']} is not on in {at}/{file}"
                elif "problem" in config or at in self.unexamined:
                    not_known[name] = f"{at}/{file} could not be read"
                else:
                    not_taken[name] = f"there is no {at}/{file}"
        return {"taken": taken, **({"not_taken": not_taken} if not_taken else {}), **({"not_known": not_known} if not_known else {})}

    def voice(self, path: str, vocoder: str | None = None) -> dict[str, Any]:
        """What is known of the voicebank in ``path``: its ``type``, how its ``character.txt`` stands (``character``),
        the expression it takes, sung with ``vocoder`` when one is named (``expression``, when the engine can say), and
        its voice colors when it names any (``voice_colors``; ``voice_colors_without_speaker``: those a DiffSinger one has
        no speaker for, when any; ``character_yaml_problem`` when its ``character.yaml`` could not be read). Of a
        DiffSinger one also whether its acoustic model is there (``acoustic``), the languages it
        names by where (``_claims``; ``*_problem`` when the table or the dictionaries could not be read), ``num_lang``,
        ``use_lang_id`` and the vocoder it names (``vocoder_name``) as written, the settings it leaves to the engine's
        own values (``settings_defaulted``, when any), its own vocoder (``bundled_vocoder``) and every vocoder it agrees
        with (``matching_vocoders``)."""
        found = self.voices[path]
        bank, config = found["bank"], found["config"]
        out: dict[str, Any] = {"type": found["type"], "character": bank["character"] if bank is not None else MISSING}
        if any(colors := _colors(found)):
            out["voice_colors"] = colors
            if config is not None and (without := [color for color in colors if color not in _spoken(found)]):
                out["voice_colors_without_speaker"] = without
        if bank is not None and "yaml_problem" in bank:
            out["character_yaml_problem"] = bank["yaml_problem"]
        if self.engine["expressions"]:
            out["expression"] = self.expression(path, vocoder)
        if config is None:
            return out
        content, files, claims = config["content"], config["files"], _claims(config)
        out["acoustic"] = files["acoustic"]
        if isinstance(content.get("languages"), str):
            out.update({"language_ids": claims["language_ids"]} if claims["language_ids"] is not None else {"language_ids_problem": files["languages"]})
        if "dictionaries" in content:
            out.update({"dictionaries": claims["dictionaries"]} if claims["dictionaries"] is not None else {"dictionaries_problem": "invalid"})
        out.update({said: content[key] for key, said in _AS_WRITTEN if key in content})
        out.update(_defaulted(content, self.engine["dsconfig"]))
        bundled = f"{path}/{BUNDLED}"
        if bundled in self.vocoders:
            out["bundled_vocoder"] = bundled
        out["matching_vocoders"] = [vocoder for vocoder in _listed(self.vocoders) if self.compare(path, vocoder)["agrees"]]
        return out

    def vocoder(self, path: str) -> dict[str, Any]:
        """What is known of the vocoder in ``path``: whether its model is there (``model``; null when none is known to be
        named) and the settings it leaves to the engine's own values (``settings_defaulted``, when any)."""
        config = self.vocoders[path]
        return {"model": config["files"].get("model"), **_defaulted(config["content"], self.engine["vocoder"])}

    def compare(self, voice: str, vocoder: str) -> dict[str, Any]:
        """How the DiffSinger voicebank in ``voice`` and the vocoder in ``vocoder`` compare: the ``SETTINGS`` alike
        (``settings_matched``), different, each as [the voicebank's, the vocoder's] (``settings_differ``; one the engine
        converts is in ``settings_converted``), held by one of them as a value the engine does not take
        (``settings_not_taken``, as they are) or not known in one of them (``settings_unknown``); ``agrees`` when none is
        different, not taken or unknown and both models are there."""
        ours, theirs = self.voices[voice]["config"], self.vocoders[vocoder]
        matched: list[str] = []
        differ: dict[str, list[Any]] = {}
        converted: dict[str, list[Any]] = {}
        not_taken: dict[str, list[Any]] = {}
        unknown: list[str] = []
        for name in SETTINGS:
            a, b = _setting(ours["content"], name, self.engine["dsconfig"]), _setting(theirs["content"], name, self.engine["vocoder"])
            taken = _TAKEN.get(name, lambda value: True)
            if a is None or b is None:
                unknown.append(name)
            elif not (taken(a) and taken(b)):
                not_taken[name] = [a, b]
            elif a == b or name in ("mel_fmin", "mel_fmax") and abs(a - b) <= _NEAR:
                matched.append(name)
            else:
                (converted if name == _CONVERTED else differ)[name] = [a, b]
        agrees = not differ and not not_taken and not unknown and ours["files"]["acoustic"] == FILE and theirs["files"].get("model") == FILE
        return {"agrees": agrees, "settings_matched": matched, "settings_differ": differ, "settings_unknown": unknown,
                **({"settings_converted": converted} if converted else {}), **({"settings_not_taken": not_taken} if not_taken else {})}


def _listed(found: dict[str, Any]) -> list[str]:
    """The folders a lyrics' voice or vocoder can name, in order."""
    return sorted(path for path in found if is_visible_path(path))


def voices_view(observed: dict[str, Any]) -> dict[str, Any]:
    """Every voicebank and vocoder ``resources/`` holds, with what is known of each, and what could not be read or was
    not looked into (``problems``), each by its path inside ``resources/``."""
    found = Resources(observed)
    problems = [{"path": f"{path}/{file}" if path else file, "problem": why}
                for (path, file), why in sorted(found.refused.items()) if why != NOT_ACOUSTIC and (path == "" or is_visible_path(path))]
    problems += [{"path": path, "problem": why} for path, why in sorted(found.unexamined.items()) if path == "" or is_visible_path(path)]
    return {
        "resources": found.folder,
        "voices": [{"voice": path, **found.voice(path)} for path in _listed(found.voices)],
        "vocoders": [{"vocoder": path, **found.vocoder(path)} for path in _listed(found.vocoders)],
        **({"problems": problems} if problems else {}),
    }


def _authored_languages(record: dict[str, Any]) -> list[str]:
    """The language tags a lyrics record holds, the whole text's first and then each mark's, each once."""
    tags = [record.get("language"), *(mark.get("language") for mark in record.get("marks", []))]
    return list(dict.fromkeys(tag for tag in tags if tag is not None))


def chosen(record: dict[str, Any], observed: dict[str, Any]) -> dict[str, Any]:
    """What is known of the voice and vocoder a lyrics record names: for each, what is known of it (``voice``,
    ``vocoder`` in ``Resources``) or why there is none there (``problem``). With a DiffSinger voice, how the two compare
    when both are there (``NONE_NAMED`` when the record names no vocoder), and whether each language the record holds is
    among each of the voicebank's claims (true or false, null where that claim is not known). With a Classic voice the
    vocoder is not ``used``."""
    found = Resources(observed)
    out: dict[str, Any] = {}
    voice, vocoder = record.get("voice"), record.get("vocoder")
    voice_problem = found.problem(voice, VOICE_FILES) if voice is not None else None
    if voice is not None:
        out["voice"] = {"problem": voice_problem} if voice_problem else found.voice(voice, vocoder)
    kind = found.voices[voice]["type"] if voice is not None and not voice_problem else None
    if vocoder is not None:
        problem = found.problem(vocoder, VOCODER_FILES)
        out["vocoder"] = {"problem": problem} if problem else found.vocoder(vocoder)
        if kind == CLASSIC:
            out["vocoder"]["used"] = False
        elif kind == DIFFSINGER and not problem:
            out["vocoder"].update(found.compare(voice, vocoder))
    elif kind == DIFFSINGER:
        out["vocoder"] = {"problem": NONE_NAMED}
    languages = _authored_languages(record)
    if voice is not None and kind != CLASSIC and languages:
        claims = _claims(found.voices[voice]["config"] if kind is not None else None)
        out["languages"] = [{"language": tag, **{claim: None if keys is None else tag in keys for claim, keys in claims.items()}} for tag in languages]
    return out
