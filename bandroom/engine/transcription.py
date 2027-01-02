"""The one local audio.cpp / Dettato pairing. Analysis and source listening are independent project operations."""

from __future__ import annotations

import hashlib
import io
import logging
import secrets
import struct
from dataclasses import dataclass
from pathlib import PurePosixPath

from bandroom import host
from bandroom.errors import BandroomError, require
from bandroom.listening import Output
from bandroom.midi.read import read_midi
from bandroom.midi.score import score
from bandroom.soundfont import chunks
from bandroom.workspace import Workspace, gate, own_cache, staged_bytes

ENGINE = "audio.cpp v0.9.9"
MODEL = "Dettato F16"
# Upstream sources of the local CLI and the four checkpoints supplied together in the GGUF.
COMMIT = "488cdc6f4b2e16ce01f000c5d93e717e70c0ff76"
WEIGHTS = "6cfb9fb92f11caa4c99665eff95f9ed44daad818"
HOPS = (2, 4)
_NAMES = {"cli": ENGINE, "weights": MODEL}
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


def readiness(parts=None):
    parts = host.transcription() if parts is None else parts
    missing = {k: part for k, part in parts.items() if part["unready"]}
    result = {"engine": ENGINE, "model": MODEL, "system": parts["cli"]["system"], "engine_ready": not missing}
    if not missing:
        return result
    why = ". ".join(f"{_NAMES[k]}: {_WHY[p['unready']]}" for k, p in missing.items())
    hint = "Only new transcriptions need these files. Check get_transcription again before running."
    if all("download_size" in p for p in missing.values()):
        names = " and ".join(_NAMES[k] for k in missing)
        size = sum(p["download_size"] for p in missing.values())
        result["download_offer"] = "+".join(p["archive_sha256"] for p in missing.values())
        hint = (f"Download {names} ({size:,} bytes total) for {result['system']} from Bandroom’s GitHub release "
                "to transcribe WAV locally. Projects share the verified files in your user cache. "
                "audio.cpp and Dettato use Apache-2.0. Other components have their own terms. See the package notices and licenses. "
                "Agree in conversation or choose Download transcription in Studio status. A retry needs fresh consent.")
    result["engine_unavailable"] = BandroomError("TRANSCRIPTION_NOT_READY", why, where="engine", hint=hint).to_dict()
    if any(p["unready"] in ("network", "storage", "mismatch", "incomplete", "inaccessible") for p in missing.values()):
        result["engine_warning"] = True
    return result


def download(consent):
    offer = readiness().get("download_offer")
    require(offer and consent == offer, "BAD_ARGUMENT", "Consent must match the current transcription download.", where="consent",
            hint="Nothing started here. Check get_transcription before asking about a missing component.")
    try:
        host.download_transcription(offer.split("+"))
    except (OSError, host.DbError, host.HostError) as exc:
        _LOG.exception("Starting transcription download")
        raise BandroomError("TRANSCRIPTION_NOT_READY", "Could not start all downloads.", where="engine",
                            hint="Check get_transcription and cache access before approving a retry.") from exc
    return readiness()


@dataclass(frozen=True)
class _Wave:
    path: PurePosixPath
    data: bytes
    fmt: bytes
    rate: int
    channels: int
    block: int
    offset: int
    frames: int
    floating: bool

    @property
    def source(self):
        return {"path": str(self.path), "sha256": hashlib.sha256(self.data).hexdigest(),
                "rate": self.rate, "channels": self.channels, "seconds": self.frames / self.rate}


def _source(ws: Workspace, path: str) -> _Wave:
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
    require(data[:4] == b"RIFF" and data[8:12] == b"WAVE", "BAD_WAV", "Expected a RIFF/WAVE file.", where="path")
    end = int.from_bytes(data[4:8], "little") + 8
    stream = io.BytesIO(data)
    stream.seek(12)
    fmt = b""
    samples = None
    try:
        for kind, length, at in chunks(stream, end, len(data), "WAV"):
            if kind == b"fmt " and not fmt:
                fmt = data[at:at + min(length, 40)]
            elif kind == b"data" and samples is None:
                samples = at, length
    except BandroomError as exc:
        raise BandroomError("BAD_WAV", "A WAV chunk is cut short.", where="path") from exc
    require(end <= len(data) and len(fmt) >= 16 and samples, "BAD_WAV", "Missing or incomplete WAV format or samples.", where="path")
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
    return _Wave(source, data, fmt, rate, channels, block, at, length // block, tag == 3)


def _chunk(kind, data):
    return kind + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")


class _Excerpt(Output):
    """A source belongs to a project, independently of any selected work."""

    def release(self, answer):
        self.store.project_here()
        return answer()


def excerpt(ws, store, path, start, end):
    with gate(ws):
        wav = _source(ws, path)
    require(0 <= start < end <= wav.frames / wav.rate, "BAD_ARGUMENT",
            f"Choose start and end inside the WAV (0 to {wav.frames / wav.rate} seconds).", where="start")
    first, stop = round(start * wav.rate), round(end * wav.rate)
    require(first < stop, "BAD_ARGUMENT", "Choose at least one frame.", where="end")
    raw = wav.data[wav.offset + first * wav.block:wav.offset + stop * wav.block]
    fact = _chunk(b"fact", struct.pack("<I", stop - first)) if wav.floating else b""
    audio = _chunk(b"RIFF", b"WAVE" + _chunk(b"fmt ", wav.fmt) + fact + _chunk(b"data", raw))
    return _Excerpt(store, {"source": wav.source, "seconds": [first / wav.rate, stop / wav.rate],
                          "frames": stop - first, "bytes": len(audio)}, audio)


class Transcription:
    """This connection's current or last run. The durable result is the ordinary MIDI file."""

    def __init__(self, ws: Workspace):
        self.ws = ws
        self.run = None
        self.scratch = None

    def start(self, path: str, hop: int):
        require(self.scratch is None, "TRANSCRIPTION_RUNNING", "This connection is already transcribing a recording.",
                hint="Nothing was queued. Check get_transcription for that run.")
        parts = host.transcription()
        status = readiness(parts)
        if not status["engine_ready"]:
            raise BandroomError(**status["engine_unavailable"])
        try:
            with gate(self.ws):
                wav = _source(self.ws, path)
                token = secrets.token_hex(12)
                cache = own_cache(self.ws)
                host.make_dir(cache, parents=True)
                folder = cache / f"transcription-{token}"
                host.make_dir(folder)
                self.scratch = (folder, host.lstat(folder).identity)
                original = staged_bytes(folder, "source", wav.data)
                host.rename(original, folder / "source.wav")
            run = {"id": token, "state": "running", "source": wav.source, "requested": {"window_hop_sec": hop}}
            argv = [parts["cli"]["program"], "--family", "dettato", "--model", parts["weights"]["program"],
                    "--mode", "offline", "--task", "midi", "--backend", "cpu", "--threads", "4",
                    "--session-option", f"dettato.window_hop_sec={hop}", "--audio", "source.wav", "--out", "draft.mid"]
            host.start_transcription(argv, cwd=folder, env={k: str(folder) for k in ("HOME", "TMPDIR", "TEMP", "TMP")},
                                     timeout=300 + 10 * run["source"]["seconds"])
        except Exception as exc:
            warning = self._clean()
            if isinstance(exc, BandroomError):
                if warning:
                    exc.message += " " + warning
                raise
            _LOG.exception("Preparing transcription")
            raise BandroomError("TRANSCRIPTION_FAILED", "Could not start transcription." + (" " + warning if warning else ""),
                                hint="Check the recording and project permissions.") from exc
        self.run = run
        return run

    def _folder(self):
        folder, identity = self.scratch
        here = host.lstat(folder)
        require(here is not None and here.identity == identity, "TRANSCRIPTION_FAILED",
                "The analysis folder was moved or replaced. No draft was saved.")
        return folder

    def _clean(self):
        if self.scratch is not None:
            try:
                host.remove_tree(self._folder())
            except Exception:
                _LOG.exception("Removing transcription scratch")
                return "A temporary transcription folder could not be removed."
            finally:
                self.scratch = None
        return None

    def finish(self, reply, stopping):
        """One native completion, between tool calls. Even a failed read or cleanup must release the next start."""
        if self.scratch is None:
            return
        placed = None
        try:
            require(not stopping.aborted, "TRANSCRIPTION_FAILED", "The connection closed before the draft was saved.")
            try:
                child = host.transcription_result(reply)
            except (OSError, host.HostError) as exc:
                _LOG.exception("Launching transcription")
                raise BandroomError("TRANSCRIPTION_FAILED", "Could not launch the transcription engine.",
                                    hint="Check component readiness and permissions.") from exc
            if child.stderr:
                _LOG.info("Transcription diagnostics: %s", child.stderr)
            require(not child.timed_out, "TRANSCRIPTION_FAILED", "Transcription timed out.", hint="No draft was saved.")
            require(child.status == 0, "TRANSCRIPTION_FAILED", "The local engine did not finish transcription.",
                    hint="Check the WAV encoding and available resources. No draft was saved.")
            with gate(self.ws):
                folder = self._folder()
                draft = host.read_bytes(folder / "draft.mid", nofollow=True)
                result = self._result(draft, child.stderr)
                target = PurePosixPath(result["draft"])
                require(self.ws.contains(target.parent), "OUTSIDE_PROJECT", "The export folder is outside this project.", where="path")
                host.make_dir(target.parent, parents=True)
                host.link(folder / "draft.mid", target)
                placed = target
            self.run = {**self.run, "state": "succeeded", **result}
        except Exception as exc:
            if not isinstance(exc, BandroomError):
                _LOG.exception("Completing transcription")
                exc = BandroomError("TRANSCRIPTION_FAILED", f"Draft placed at {placed}, but completion was not confirmed."
                                    if placed else "Could not confirm a draft in this project.",
                                    hint="Check the project and exports folder before retrying.")
            self.run = {**self.run, "state": "failed", "error": exc.to_dict()}
        finally:
            if warning := self._clean():
                self.run.setdefault("warnings", []).append(warning)

    def _result(self, draft, diagnostics):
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
        source = self.run["source"]
        if source["rate"] < 40000:
            warnings.append("Drum detection needs at least 40 kHz at the model input.")
        stem = PurePosixPath(source["path"]).stem.encode("utf-8")[:180].decode("utf-8", "ignore")
        target = self.ws.exports_dir / f"{stem}.transcription-{self.run['id']}.mid"
        return {"draft": str(target), "sha256": hashlib.sha256(draft).hexdigest(), "notes": notes, "warnings": warnings,
                "engine": ENGINE, "commit": COMMIT, "model": MODEL, "weights": WEIGHTS}
