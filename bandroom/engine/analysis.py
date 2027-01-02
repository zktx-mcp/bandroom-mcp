"""Local audio.cpp transcription and stem separation. Analysis and source listening are independent project operations."""

from __future__ import annotations

import hashlib
import io
import logging
import secrets
import struct
from dataclasses import dataclass
from pathlib import PurePosixPath

from bandroom import host
from bandroom.engine import _engine_file
from bandroom.errors import BandroomError, require
from bandroom.listening import Output
from bandroom.midi.read import read_midi
from bandroom.midi.score import score
from bandroom.soundfont import chunks
from bandroom.workspace import Workspace, gate, own_cache, staged_bytes

ENGINE = "audio.cpp v0.9.9"
MODELS = {"transcription": "Dettato F16", "separation": "HTDemucs Q8"}
STEMS = ("vocals", "drums", "bass", "other")
STEM_RATE = 44100
# Upstream sources of the local CLI and the GGUF models.
COMMIT = "488cdc6f4b2e16ce01f000c5d93e717e70c0ff76"
WEIGHTS = "6cfb9fb92f11caa4c99665eff95f9ed44daad818"
HOPS = (2, 4)
_WHY = {
    "not_downloaded": "missing",
    "not_built": "this checkout lacks the verified local file",
    "unsupported": "no distribution for this system",
    "downloading": "downloading, keep the server running",
    "incomplete": "incomplete or changed, restore the pinned file or move its cache folder aside",
    "inaccessible": "check cache file permissions",
    "storage": "check space and cache permissions",
    "network": "download failed, check the connection",
    "mismatch": "download discarded because it did not match the package",
}
_LOG = logging.getLogger(__name__)


def _unavailable(task, message, hint):
    return BandroomError("SEPARATION_NOT_READY" if task == "separation" else "TRANSCRIPTION_NOT_READY",
                         message, where="engine", hint=hint)


def readiness(task, parts=None):
    parts = host.analysis(task=task) if parts is None else parts
    labels = {"cli": ENGINE, "weights": MODELS[task]}
    missing = {k: part for k, part in parts.items() if part["unready"]}
    result = {"engine": ENGINE, "model": MODELS[task], "system": parts["cli"]["system"], "engine_ready": not missing}
    if not missing:
        return result
    why = ". ".join(f"{labels[k]}: {_WHY[p['unready']]}" for k, p in missing.items())
    hint = f"Only new {task} runs need these files. Check get_{task} again before running."
    if all("download_size" in p for p in missing.values()):
        names = " and ".join(labels[k] for k in missing)
        size = sum(p["download_size"] for p in missing.values())
        # When only the CLI is missing, the two tasks would otherwise have identical offers.
        result["download_offer"] = task + ":" + "+".join(p["archive_sha256"] for p in missing.values())
        terms = "HTDemucs uses MIT" if task == "separation" else "Dettato uses Apache-2.0"
        hint = (f"Download {names} ({size:,} bytes total) for {result['system']} from Bandroom’s GitHub release "
                f"for local {task}. Projects share the verified files in your user cache. "
                f"audio.cpp uses Apache-2.0 and {terms}. Other components have their own terms. See the package notices and licenses. "
                f"Agree in conversation or choose Download {task} in Studio status. A retry needs fresh consent.")
    result["engine_unavailable"] = _unavailable(task, why, hint).to_dict()
    if any(p["unready"] in ("network", "storage", "mismatch", "incomplete", "inaccessible") for p in missing.values()):
        result["engine_warning"] = True
    return result


def download(task, consent):
    offer = readiness(task).get("download_offer")
    require(offer and consent == offer, "BAD_ARGUMENT", f"Consent must match the current {task} download.", where="consent",
            hint=f"Nothing started here. Check get_{task} before asking about a missing component.")
    try:
        host.download_analysis(task, offer.partition(":")[2].split("+"))
    except (OSError, host.DbError, host.HostError) as exc:
        _LOG.exception("Starting %s download", task)
        raise _unavailable(task, "Could not start all downloads.",
                           f"Check get_{task} and cache access before approving a retry.") from exc
    return readiness(task)


@dataclass(frozen=True)
class _Wave:
    fmt: bytes
    rate: int
    channels: int
    block: int
    offset: int
    frames: int
    floating: bool

    def source(self, path, data):
        return {"path": str(path), "sha256": hashlib.sha256(data).hexdigest(),
                "rate": self.rate, "channels": self.channels, "seconds": self.frames / self.rate}


def _source(ws: Workspace, path: str):
    """Use the same checked bytes for identity, analysis and frame selection. Never follow a path out of the project."""
    source = ws.root / PurePosixPath(path)
    try:
        require(source.suffix.lower() == ".wav" and ".." not in source.parts and ws.contains(source),
                "BAD_WAV", "Choose a WAV in this project.", where="path")
        info = host.lstat(source)
        require(info and info.kind == "file", "BAD_WAV", "The WAV is missing or not a regular file.", where="path")
        data = host.read_bytes(source, nofollow=True)
    except OSError as exc:
        _LOG.exception("Reading source WAV")
        raise BandroomError("BAD_WAV", "Could not read the WAV.", where="path", hint="Check the path and file permissions.") from exc
    wav = _inspect(io.BytesIO(data), len(data))
    return wav, data, wav.source(source, data)


def _inspect(stream, size) -> _Wave:
    """Read the same WAV facts from a snapshot or just the headers of a large engine output."""
    data = stream.read(12)
    require(data[:4] == b"RIFF" and data[8:12] == b"WAVE", "BAD_WAV", "Expected a RIFF/WAVE file.", where="path")
    end = int.from_bytes(data[4:8], "little") + 8
    fmt = b""
    samples = None
    try:
        for kind, length, at in chunks(stream, end, size, "WAV"):
            if kind == b"fmt " and not fmt:
                fmt = stream.read(min(length, 40))
            elif kind == b"data" and samples is None:
                samples = at, length
    except BandroomError as exc:
        raise BandroomError("BAD_WAV", "A WAV chunk is cut short.", where="path") from exc
    require(end <= size and len(fmt) >= 16 and samples, "BAD_WAV", "Missing or incomplete WAV format or samples.", where="path")
    at, length = samples
    tag, channels, rate, _, block, bits = struct.unpack_from("<HHIIHH", fmt)
    if tag == 0xfffe:  # WAVEFORMATEXTENSIBLE with the standard PCM or IEEE float subtype
        require(len(fmt) == 40 and fmt[16:18] == b"\x16\x00" and fmt[28:] == bytes.fromhex("00001000800000aa00389b71"),
                "BAD_WAV", "Unsupported extended WAV format.", where="path")
        tag = int.from_bytes(fmt[24:28], "little")
    else:
        fmt = fmt[:16] + (b"\0\0" if tag == 3 else b"")
    require((tag == 1 and bits in (8, 16, 24, 32) or tag == 3 and bits in (32, 64))
            and channels and rate and block * 8 == channels * bits and length and not length % block,
            "BAD_WAV", "Expected whole, uncompressed PCM or floating-point WAV frames.", where="path")
    return _Wave(fmt, rate, channels, block, at, length // block, tag == 3)


def _chunk(kind, data):
    return kind + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")


class _Excerpt(Output):
    """A source belongs to a project, independently of any selected work."""

    def release(self, answer):
        self.store.project_here()
        return answer()


def excerpt(ws, store, path, start, end):
    with gate(ws):
        wav, data, source = _source(ws, path)
    require(0 <= start < end <= wav.frames / wav.rate, "BAD_ARGUMENT",
            f"Choose start and end inside the WAV (0 to {wav.frames / wav.rate} seconds).", where="start")
    first, stop = round(start * wav.rate), round(end * wav.rate)
    require(first < stop, "BAD_ARGUMENT", "Choose at least one frame.", where="end")
    raw = data[wav.offset + first * wav.block:wav.offset + stop * wav.block]
    fact = _chunk(b"fact", struct.pack("<I", stop - first)) if wav.floating else b""
    audio = _chunk(b"RIFF", b"WAVE" + _chunk(b"fmt ", wav.fmt) + fact + _chunk(b"data", raw))
    return _Excerpt(store, {"source": source, "seconds": [first / wav.rate, stop / wav.rate],
                          "frames": stop - first, "bytes": len(audio)}, audio)


def _basename(source, suffix=""):
    # Leave room for the part and separation id even after the WAV is used as a draft’s source.
    stem = PurePosixPath(source["path"]).stem
    return stem.encode("utf-8")[:180 - len(suffix)].decode("utf-8", "ignore") + suffix


def _check_wave(path, run):
    info = host.lstat(path)
    require(info and info.kind == "file", "BAD_WAV", "An expected WAV was missing.")
    with host.File(path) as stream:
        wav = _inspect(stream, stream.size)
    require(wav.floating and wav.block == 4 * wav.channels and wav.channels == run["source"]["channels"]
            and wav.frames == run["frames"] and wav.rate == STEM_RATE,
            "BAD_WAV", "The WAV format, channels or timing were unexpected.")


class Analysis:
    """One active analysis on this connection. Keep each task's latest reply so a stem can lead to a draft."""

    def __init__(self, ws: Workspace):
        self.ws = ws
        self.runs = {}
        self.task = None
        self.scratch = None

    def start(self, task, path, hop=None):
        if self.task:
            raise BandroomError("SEPARATION_RUNNING" if self.task == "separation" else "TRANSCRIPTION_RUNNING",
                                f"This connection is already running {self.task}.",
                                hint=f"Nothing was queued. Check get_{self.task} for that run.")
        parts = self._components(task)
        self.task = task
        try:
            with gate(self.ws):
                wav, data, source = _source(self.ws, path)
                token = secrets.token_hex(12)
                run = {"id": token, "state": "running", "source": source}
                if task == "separation":
                    require(wav.channels in (1, 2), "BAD_WAV", "For separation, choose a mono or stereo WAV.", where="path")
                    frames = round(wav.frames * STEM_RATE / wav.rate)
                    require(frames and frames * wav.channels * 4 + 50 <= 0xffffffff, "BAD_WAV",
                            "This duration cannot be represented in a 44.1 kHz float32 WAV.", where="path")
                    run.update(rate=STEM_RATE, frames=frames)
                else:
                    run["requested"] = {"window_hop_sec": hop}
                cache = own_cache(self.ws)
                host.make_dir(cache, parents=True)
                folder = cache / f"{task}-{token}"
                host.make_dir(folder)
                self.scratch = (folder, host.lstat(folder).identity)
                self.converting = task == "separation" and wav.rate != STEM_RATE
                original = staged_bytes(folder, "source", data)
                host.rename(original, folder / ("input.wav" if self.converting else "source.wav"))
            if self.converting:
                argv = [host.node(), _engine_file("resample.mjs"), str(wav.rate), str(wav.channels), str(wav.frames),
                        str(STEM_RATE), str(run["frames"])]
                self._launch(folder, argv, 30 + source["seconds"])
            else:
                self._infer(folder, run, parts)
        except Exception as exc:
            warning = self._clean()
            if isinstance(exc, BandroomError):
                if warning:
                    exc.message += " " + warning
                raise
            _LOG.exception("Preparing %s", task)
            raise BandroomError(f"{task.upper()}_FAILED", f"Could not start {task}." + (" " + warning if warning else ""),
                                hint="Check the recording and project permissions.") from exc
        self.runs[task] = run
        return run

    @staticmethod
    def _components(task):
        parts = host.analysis(task=task)
        status = readiness(task, parts)
        if not status["engine_ready"]:
            raise BandroomError(**status["engine_unavailable"])
        return parts

    @staticmethod
    def _launch(folder, argv, timeout):
        host.start_analysis(argv, cwd=folder, env={k: str(folder) for k in ("HOME", "TMPDIR", "TEMP", "TMP")}, timeout=timeout)

    def _infer(self, folder, run, parts):
        argv = [parts["cli"]["program"], "--model", parts["weights"]["program"], "--mode", "offline",
                "--backend", "cpu", "--threads", "4", "--audio", "source.wav"]
        if self.task == "separation":
            argv += ["--family", "htdemucs", "--task", "sep", "--out-dir", "stems", "--out-format", "float32"]
        else:
            hop = run["requested"]["window_hop_sec"]
            argv += ["--family", "dettato", "--task", "midi", "--session-option", f"dettato.window_hop_sec={hop}",
                     "--out", "draft.mid"]
        self._launch(folder, argv, 300 + 10 * run["source"]["seconds"])

    def _folder(self):
        folder, identity = self.scratch
        here = host.lstat(folder)
        require(here is not None and here.identity == identity and self.ws.contains(folder), f"{self.task.upper()}_FAILED",
                "The analysis folder was moved or replaced.")
        return folder

    def _clean(self):
        try:
            if self.scratch is not None:
                host.remove_tree(self._folder())
        except Exception:
            _LOG.exception("Removing analysis scratch")
            return "A temporary analysis folder could not be removed."
        finally:
            self.task = self.scratch = None

    def finish(self, reply, stopping):
        """One child completed between tool calls. Only a successful conversion keeps the run active."""
        task = self.task
        if task is None:
            return
        run = self.runs[task]
        stage = "Sample rate conversion" if self.converting else task.capitalize()
        code = f"{task.upper()}_FAILED"
        placed = None
        try:
            require(not stopping.aborted, code, f"The connection closed before {task} results were saved.")
            try:
                child = host.analysis_result(reply)
            except (OSError, host.HostError) as exc:
                _LOG.exception("Launching %s", stage)
                raise BandroomError(code, f"{stage} could not start.", hint="Check component readiness and permissions.") from exc
            if child.stderr:
                _LOG.info("%s diagnostics: %s", stage, child.stderr)
            require(not child.timed_out, code, f"{stage} timed out.", hint="No result was saved.")
            require(child.status == 0, code, f"{stage} did not finish.",
                    hint="Check the WAV encoding and available resources. No result was saved.")
            with gate(self.ws):
                folder = self._folder()
                if self.converting:
                    _check_wave(folder / "source.wav", run)
                else:
                    require(self.ws.contains(self.ws.exports_dir), "OUTSIDE_PROJECT", "The export folder is outside this project.", where="path")
                    host.make_dir(self.ws.exports_dir, parents=True)
                    if task == "separation":
                        result, placed = self._stems(folder, run)
                    else:
                        result, placed = self._draft(folder, run, child.stderr)
            if self.converting:
                self.converting = False
                stage = task.capitalize()
                self._infer(folder, run, self._components(task))
                return
            run.update(state="succeeded", engine=ENGINE, commit=COMMIT, model=MODELS[task], weights=WEIGHTS, **result)
        except Exception as exc:
            if placed or not isinstance(exc, BandroomError):
                _LOG.exception("Completing %s", stage)
                exc = BandroomError(code, f"Result placed at {placed}, but completion was not confirmed."
                                    if placed else f"{stage} could not be confirmed in this project.",
                                    hint="Check the project and exports folder before retrying.")
            elif exc.code == "BAD_WAV":
                exc = BandroomError(code, f"{stage} failed. {exc.message} No result was saved.")
            run.update(state="failed", error=exc.to_dict())
        if warning := self._clean():
            run.setdefault("warnings", []).append(warning)

    def _stems(self, folder, run):
        stems = folder / "stems"
        info = host.lstat(stems)
        require(info and info.kind == "dir" and set(host.list_dir(stems)) == {(f"{p}.wav", "file") for p in STEMS},
                "SEPARATION_FAILED", "The engine did not return the four expected WAV files.")
        target = self.ws.exports_dir / f"separation-{run['id']}"
        paths = {}
        for part in STEMS:
            original = stems / f"{part}.wav"
            _check_wave(original, run)
            name = _basename(run["source"], f".{part}.{run['id']}") + ".wav"
            host.rename(original, stems / name)
            paths[part] = str(target / name)
        # Publish all four at once, only to a new run-specific folder.
        if host.lstat(target):
            raise FileExistsError(target)
        host.rename(stems, target)
        return {"stems": paths, "warnings": ["These parts are estimates. Sounds may leak into other parts or be missing."]}, target

    def _draft(self, folder, run, diagnostics):
        draft = host.read_bytes(folder / "draft.mid", nofollow=True)
        try:
            decoded = score(read_midi(draft))
        except BandroomError as exc:
            _LOG.exception("Transcription result could not be read")
            raise BandroomError("TRANSCRIPTION_FAILED", "The engine returned unreadable MIDI. No draft was saved.") from exc
        notes = sum(len(c["notes"]) for t in decoded["tracks"] for c in t["clips"])
        warnings = ["Parts and instruments are estimates. Pitched velocities reflect confidence. File tempo is a clock, not measured tempo."]
        if not notes:
            warnings.append("No paired notes detected.")
        if "falling back to linear resampling" in diagnostics:
            warnings.append("The engine used linear resampling, which can change detection.")
        source = run["source"]
        if source["rate"] < 40000:
            warnings.append("Drum detection needs at least 40 kHz at the model input.")
        target = self.ws.exports_dir / f"{_basename(source)}.transcription-{run['id']}.mid"
        result = {"draft": str(target), "sha256": hashlib.sha256(draft).hexdigest(), "notes": notes, "warnings": warnings}
        host.link(folder / "draft.mid", target)
        return result, target
