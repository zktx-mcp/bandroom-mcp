"""Voicebanks and vocoders in the project's ``Resources/`` folder, judged once from what the server's reader
observed (``engine.observe_resources``, which runs ``engine/resources.mjs``). The list of them (``voices_view``, the
``get_voices`` tool) and what is known of the voice and vocoder a lyrics names (``chosen``, in ``detail="lyrics"``)
both read this judgement.

What the reader observed:

- ``resources``: how ``Resources/`` itself stands, "folder" or a problem;
- ``unexamined``: each place under it that was not looked into, as [path, problem];
- ``configs``: each ``dsconfig.yaml`` and ``vocoder.yaml`` found, by its folder (``path``, inside ``Resources/``) and
  ``file``. Each has its ``content`` (the YAML mapping, as JSON), ``files`` (how each file it names stands, "file" or
  a problem) and, when the language table it names was read, ``language_ids`` (that JSON object's keys). A config that
  could not be read as a mapping, or a name of one held by something other than a file, has a ``problem`` instead;
- ``requested``: how each folder asked about (a lyrics' voice and vocoder) stands, "folder" or a problem, looked at
  part by part from ``Resources/`` as a config's files are.

The problems, as observed:

- "missing": not there, in a folder that was looked into;
- "link": a link, not followed, so what it leads to was not looked at;
- "outside": a path that is absolute or leaves ``Resources/``, not looked at;
- "not_file", "not_folder": something else is there, or a part on the way is not a folder;
- "unreadable": there, but this computer did not let it be read or listed;
- "invalid": read, but not YAML or JSON of the shape it must be.

Only "missing" says a thing is not there.

The judgement:

- A voicebank is the folder of a ``dsconfig.yaml`` that declares an acoustic model (``acoustic``, text). Any other
  ``dsconfig.yaml`` is not a voicebank (``NOT_ACOUSTIC``); a duration or pitch model has one. Each config is judged by
  its own content, so a folder inside a voicebank can be another voicebank.
- A vocoder is the folder of a ``vocoder.yaml``. A voicebank's own vocoder (``BUNDLED``) is one only when its config
  was read; a refused one is a problem at that place, as anywhere.
- Why there is no voicebank or vocoder in a folder (``Resources.problem``) is decided once for every place: its
  config's problem; else the first place on the way, ``Resources/`` itself included, that was not looked into; else
  how the folder itself stands; else "missing".
- What a voicebank says of its languages is kept by where it is said, as observed, and none of it is taken for
  another (``_claims``): ``language_ids`` (the keys of the table its ``languages`` names) and ``dictionaries`` (the
  keys of its ``dictionaries``), with ``num_lang`` and ``use_lang_id`` as written. Whether a language is among them is
  by exact text, with no case, region or other equivalence. None of it says the voicebank sings that language, or how
  well.
- A voicebank and a vocoder agree (``compare``) when each of the ``SETTINGS`` is written in both, as a number (text
  for ``mel_scale``), and equal, and both their models are files that are there. A setting not written in one of them
  is unknown, never equal. Agreement is what was compared; it does not promise that a singing engine renders the pair.
- Only folders a lyrics' voice or vocoder can name (``is_visible_path``) are listed.
"""

from __future__ import annotations

from typing import Any

from bandroom.core.sounds import is_visible_path

DSCONFIG, VOCODER_CONFIG = "dsconfig.yaml", "vocoder.yaml"
BUNDLED = "dsvocoder"  # the folder in which a voicebank keeps a vocoder of its own (as an OpenUtau DiffSinger singer does)
FOLDER, FILE, MISSING = "folder", "file", "missing"
NOT_ACOUSTIC = "not_acoustic"  # a dsconfig.yaml that declares no acoustic model: not a voicebank
# What a voicebank and a vocoder must both write, alike, for the vocoder to turn the voicebank's output into sound.
SETTINGS = ("sample_rate", "hop_size", "win_size", "fft_size", "num_mel_bins", "mel_fmin", "mel_fmax", "mel_scale")
_TEXT_SETTINGS = frozenset({"mel_scale"})
_AS_WRITTEN = (("num_lang", "num_lang"), ("use_lang_id", "use_lang_id"), ("vocoder", "vocoder_name"))  # config key, answer key


def _setting(content: dict[str, Any], name: str) -> Any:
    """A setting as a config writes it, or None when it does not (or not as a number, or text for ``mel_scale``)."""
    value = content.get(name)
    if name in _TEXT_SETTINGS:
        return value if isinstance(value, str) else None
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _claims(config: dict[str, Any]) -> dict[str, list[str] | None]:
    """The languages a voicebank's config names, by where it names them: the keys of its language table
    (``language_ids``) and of its ``dictionaries``; None where they are not known (not written, or not read)."""
    dictionaries = config["content"].get("dictionaries")
    return {"language_ids": config.get("language_ids"), "dictionaries": list(dictionaries) if isinstance(dictionaries, dict) else None}


class Resources:
    """What ``Resources/`` holds for singing, judged from one observation."""

    def __init__(self, observed: dict[str, Any]) -> None:
        self.folder: str = observed["resources"]
        self.unexamined: dict[str, str] = {path: problem for path, problem in observed["unexamined"]}
        self.requested: dict[str, str] = observed["requested"]
        self.voices: dict[str, dict[str, Any]] = {}
        self.vocoders: dict[str, dict[str, Any]] = {}
        self.refused: dict[tuple[str, str], str] = {}  # (folder, file): why it is no voicebank or vocoder
        for config in observed["configs"]:
            where = (config["path"], config["file"])
            if "problem" in config:
                self.refused[where] = config["problem"]
            elif config["file"] == VOCODER_CONFIG:
                self.vocoders[config["path"]] = config
            elif isinstance(config["content"].get("acoustic"), str):
                self.voices[config["path"]] = config
            else:
                self.refused[where] = NOT_ACOUSTIC

    def problem(self, path: str, file: str) -> str | None:
        """Why there is no voicebank (``file``: ``DSCONFIG``) or vocoder (``VOCODER_CONFIG``) in the folder ``path``,
        or None when there is one: its config's problem (``NOT_ACOUSTIC`` included); else the problem of the first
        place on the way that was not looked into, from ``Resources/`` itself (``""``) to the folder; else how the
        folder stands when it was asked about (``requested``: a file there is "not_folder"); else ``MISSING``."""
        if path in (self.voices if file == DSCONFIG else self.vocoders):
            return None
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

    def voice(self, path: str) -> dict[str, Any]:
        """What is known of the voicebank in ``path``: whether its acoustic model is there (``acoustic``), the
        languages it names by where (``_claims``; ``*_problem`` when the table or the dictionaries could not be read),
        ``num_lang``, ``use_lang_id`` and the vocoder it names (``vocoder_name``) as written, its own vocoder
        (``bundled_vocoder``) and every vocoder it agrees with (``matching_vocoders``)."""
        config = self.voices[path]
        content, files = config["content"], config["files"]
        out: dict[str, Any] = {"acoustic": files["acoustic"]}
        claims = _claims(config)
        if isinstance(content.get("languages"), str):
            out.update({"language_ids": claims["language_ids"]} if claims["language_ids"] is not None else {"language_ids_problem": files["languages"]})
        if "dictionaries" in content:
            out.update({"dictionaries": claims["dictionaries"]} if claims["dictionaries"] is not None else {"dictionaries_problem": "invalid"})
        out.update({said: content[key] for key, said in _AS_WRITTEN if key in content})
        bundled = f"{path}/{BUNDLED}"
        if bundled in self.vocoders:
            out["bundled_vocoder"] = bundled
        out["matching_vocoders"] = [vocoder for vocoder in _listed(self.vocoders) if self.compare(path, vocoder)["agrees"]]
        return out

    def vocoder(self, path: str) -> dict[str, Any]:
        """What is known of the vocoder in ``path``: whether its model is there (``model``; null when its config names
        none)."""
        return {"model": self.vocoders[path]["files"].get("model")}

    def compare(self, voice: str, vocoder: str) -> dict[str, Any]:
        """How the voicebank in ``voice`` and the vocoder in ``vocoder`` compare: the ``SETTINGS`` both write alike
        (``settings_matched``), those they write differently, each as [the voicebank's, the vocoder's]
        (``settings_differ``), and those one of them does not write (``settings_unknown``); ``agrees`` when every setting
        matched and both models are there."""
        ours, theirs = self.voices[voice], self.vocoders[vocoder]
        settings = settings_compared(ours["content"], theirs["content"])
        agrees = not settings["settings_differ"] and not settings["settings_unknown"] and ours["files"]["acoustic"] == FILE and theirs["files"].get("model") == FILE
        return {"agrees": agrees, **settings}


def settings_compared(voice: dict[str, Any], vocoder: dict[str, Any]) -> dict[str, Any]:
    """How a voicebank's config content and a vocoder's write the ``SETTINGS``: alike (``settings_matched``),
    differently, each as [the voicebank's, the vocoder's] (``settings_differ``), or not in one of them
    (``settings_unknown``)."""
    matched: list[str] = []
    differ: dict[str, list[Any]] = {}
    unknown: list[str] = []
    for name in SETTINGS:
        a, b = _setting(voice, name), _setting(vocoder, name)
        if a is None or b is None:
            unknown.append(name)
        elif a == b:
            matched.append(name)
        else:
            differ[name] = [a, b]
    return {"settings_matched": matched, "settings_differ": differ, "settings_unknown": unknown}


def _listed(found: dict[str, Any]) -> list[str]:
    """The folders a lyrics' voice or vocoder can name, in order."""
    return sorted(path for path in found if is_visible_path(path))


def voices_view(observed: dict[str, Any]) -> dict[str, Any]:
    """Every voicebank and vocoder ``Resources/`` holds, with what is known of each, and what could not be read or was
    not looked into (``problems``), each by its path inside ``Resources/``."""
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
    ``vocoder`` in ``Resources``) or why there is none there (``problem``), with how the two compare when both are
    there; and, with a voice, whether each language the record holds is among each of the voicebank's claims (true or
    false, null where that claim is not known)."""
    found = Resources(observed)
    out: dict[str, Any] = {}
    voice, vocoder = record.get("voice"), record.get("vocoder")
    voice_problem = found.problem(voice, DSCONFIG) if voice is not None else None
    if voice is not None:
        out["voice"] = {"problem": voice_problem} if voice_problem else found.voice(voice)
    if vocoder is not None:
        problem = found.problem(vocoder, VOCODER_CONFIG)
        if problem:
            out["vocoder"] = {"problem": problem}
        else:
            out["vocoder"] = found.vocoder(vocoder)
            if voice is not None and not voice_problem:
                out["vocoder"].update(found.compare(voice, vocoder))
    languages = _authored_languages(record)
    if voice is not None and languages:
        claims = _claims(found.voices[voice]) if not voice_problem else {"language_ids": None, "dictionaries": None}
        out["languages"] = [{"language": tag, **{claim: None if keys is None else tag in keys for claim, keys in claims.items()}} for tag in languages]
    return out
