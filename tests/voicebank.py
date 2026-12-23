"""The test voicebank and vocoder, as files in Resources/ (``put_bank``) and as the Node reader tells them
(``observed``), and the settings a voicebank and a vocoder must hold alike (``ALIKE``). Needs nothing of pytest: the
pytest tests and the checks that wait on the host (``tests/waiting``) share it."""

from __future__ import annotations

import copy
import hashlib
import json
import struct
from pathlib import Path
from typing import Any

# The eight settings a voicebank and a vocoder must hold alike, each written, as a real bank writes them.
ALIKE = {"sample_rate": 44100, "hop_size": 512, "win_size": 2048, "fft_size": 2048, "num_mel_bins": 128, "mel_fmin": 40, "mel_fmax": 16000, "mel_scale": "slaney"}

# A voicebank as an OpenUtau DiffSinger singer keeps one, each config with tables and a speaker of its own; its
# variance models and their tables in a folder beside its variance config.
VARIANCE_PHONEMES = {"SP": 0, "AP": 1, "en/aa": 2, "en/iy": 3, "en/uw": 4, "en/s": 5, "en/ah": 6, "en/n": 7, "ko/a": 8}
ACOUSTIC_PHONEMES = {"SP": 0, "en/aa": 10, "en/iy": 11, "en/uw": 12, "en/s": 13, "en/ah": 14, "en/n": 15, "ko/a": 16}
SPEAKERS = {"singer/lead.emb": [0.5, -1.0, 0.25, 2.0], "singer/dsvariance/lead.emb": [1.0, 2.0, 3.0, 4.0]}
CONFIGS = {
    "singer/dsconfig.yaml": {"acoustic": "acoustic.onnx", "phonemes": "phonemes.json", "languages": "languages.json", "speakers": ["lead"],
                             "hidden_size": 4, "max_depth": 0.3, "use_lang_id": True, **ALIKE},
    "singer/dsvariance/dsconfig.yaml": {"linguistic": "../files/linguistic.onnx", "variance": "../files/variance.onnx", "phonemes": "../files/phonemes.json",
                                        "languages": "../files/languages.json", "speakers": ["lead"], "hidden_size": 4, "sample_rate": 44100, "hop_size": 512,
                                        "use_lang_id": True, "predict_dur": False, "predict_breathiness": True, "predict_tension": True},
    "vocoder/vocoder.yaml": {"model": "model.onnx", **ALIKE},
}  # fmt: skip
TABLES = {"singer/phonemes.json": ACOUSTIC_PHONEMES, "singer/languages.json": {"en": 3, "ko": 4}, "singer/files/phonemes.json": VARIANCE_PHONEMES,
          "singer/files/languages.json": {"en": 1, "ja": 2, "ko": 3}}
MODELS = {"singer/files/linguistic.onnx": b"linguistic model", "singer/files/variance.onnx": b"variance model", "singer/acoustic.onnx": b"acoustic model",
          "vocoder/model.onnx": b"vocoder model"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def put_bank(root: Path) -> None:
    """The voicebank and vocoder in Resources/, as files (a config's YAML written as JSON, which YAML reads)."""
    files: dict[str, bytes] = {path: "".join(f"{key}: {json.dumps(value)}\n" for key, value in content.items()).encode() for path, content in CONFIGS.items()}
    files |= {path: json.dumps(table).encode() for path, table in TABLES.items()} | MODELS
    files |= {path: struct.pack(f"<{len(vector)}f", *vector) for path, vector in SPEAKERS.items()}
    for path, data in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)


def observed() -> dict[str, Any]:
    """The same files as the Node reader tells them (``engine.singing_inputs``)."""

    def read(path: str, folder: str) -> dict[str, Any]:
        content = CONFIGS[path]
        files: dict[str, Any] = {}
        def at(name: str) -> str:  # where a name the config gives leads, as the reader tells it
            return str(Path(folder, name)).replace("singer/dsvariance/../", "singer/")

        for key in ("acoustic", "linguistic", "variance", "model"):
            if key in content:
                files[key] = {"path": at(content[key]), "sha256": sha(MODELS[at(content[key])]), "size": len(MODELS[at(content[key])])}
        for key in ("phonemes", "languages"):
            if key in content:
                files[key] = {"path": at(content[key]), "sha256": sha(json.dumps(TABLES[at(content[key])]).encode()), "table": TABLES[at(content[key])]}
        if "speakers" in content:
            files["speakers"] = [{"path": f"{folder}/lead.emb", "sha256": "0" * 64, "vector": SPEAKERS[f"{folder}/lead.emb"]}]
        return {"path": folder, "file": path.rsplit("/", 1)[1], "sha256": "1" * 64, "content": copy.deepcopy(content), "files": files}

    # the voicebank has no duration or pitch model: each note says one phoneme, at the notes' own pitch
    missing = {role: {"path": f"singer/{folder}", "file": "dsconfig.yaml", "problem": "missing"} for role, folder in (("duration", "dsdur"), ("pitch", "dspitch"))}
    return {"configs": {"acoustic": read("singer/dsconfig.yaml", "singer"), "variance": read("singer/dsvariance/dsconfig.yaml", "singer/dsvariance"),
                        "vocoder": read("vocoder/vocoder.yaml", "vocoder"), **missing},
            "dictionaries": {}, "lexicons": {}}
