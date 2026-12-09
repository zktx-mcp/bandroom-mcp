"""The soundfont a song plays with: a file in the project folder's ``soundfonts/``.

``bandroom init`` downloads the default soundfont, MuseScore_General (MIT),
and its license file from MuseScore's distribution server straight into the
new project folder. Each file must match a fixed size and SHA-256 hash, or it is
not kept. ``bandroom connect`` downloads it again when the folder has no
soundfont. These are the only times Bandroom connects to the internet.

The person may replace the soundfont or add others there, also in folders
of their own (``soundfonts/piano/Salamander.sf2``). A track may play a sound
from any of them; a track that names none plays from the default soundfont:
the first ``.sf2`` or ``.sf3`` file, in alphabetical order, directly in
``soundfonts/``. Soundfonts are named by their path inside ``soundfonts/``.
Hidden files and folders (names starting with a dot, such as the ``._`` files
macOS leaves on some drives) are skipped.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Callable
from typing import IO, TypeVar

from bandroom.core.sounds import PRESET_BANK_AT, PRESET_RECORD, Sound, parse_presets
from bandroom.errors import BandroomError
from bandroom.workspace import Workspace

T = TypeVar("T")

SUFFIXES = (".sf2", ".sf3")
TIMEOUT_S = 60
CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Download:
    name: str
    url: str
    size: int
    sha256: str


_SERVER = "https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/"
# The default soundfont and the license that must travel with it (MuseScore_General 0.2).
DEFAULT: tuple[Download, ...] = (
    Download("MuseScore_General.sf3", _SERVER + "MuseScore_General.sf3", 39_900_972, "5b85b6c2c61d10b2b91cddd41efcce7b25cd31c8271d511c73afafbef20b6fa3"),
    Download("MuseScore_General_License.md", _SERVER + "MuseScore_General_License.md", 3_419, "5ad8d737e13c7f01f5b9674872a82a92b4ba253603e8ed14b9db12293550b4b9"),
)


def fetch(url: str) -> IO[bytes]:
    return urllib.request.urlopen(url, timeout=TIMEOUT_S)  # noqa: S310 (fixed https addresses above)


def default_soundfont(ws: Workspace) -> Path | None:
    """The default soundfont, which a track plays from when it names none: the first soundfont, in alphabetical
    order, directly in ``soundfonts/``. None when there is none there."""
    folder = ws.soundfonts_dir
    if not folder.is_dir():
        return None
    return min((p for p in folder.iterdir() if _is_soundfont(folder, p)), default=None)


def all_soundfonts(ws: Workspace) -> list[Path]:
    """Every soundfont under ``soundfonts/``, folders included: the default first, then by path."""
    folder = ws.soundfonts_dir
    if not folder.is_dir():
        return []
    default = default_soundfont(ws)
    return sorted((p for p in folder.rglob("*") if _is_soundfont(folder, p)), key=lambda p: (p != default, soundfont_name(ws, p).lower()))


def _is_soundfont(folder: Path, path: Path) -> bool:
    """A soundfont file under ``folder``: .sf2 or .sf3, and neither it nor a folder on its way hidden."""
    return path.is_file() and path.suffix.lower() in SUFFIXES and not any(part.startswith(".") for part in path.relative_to(folder).parts)


def soundfont_name(ws: Workspace, path: Path) -> str:
    """How a soundfont is named everywhere: its path inside ``soundfonts/``, with '/' between folders."""
    return path.relative_to(ws.soundfonts_dir).as_posix()


def soundfont_path(ws: Workspace, name: str) -> Path:
    """A soundfont by its path inside ``soundfonts/``; refused if it is not one of them."""
    known = {soundfont_name(ws, p): p for p in all_soundfonts(ws)}
    if name not in known:
        raise BandroomError("SOUNDFONT_MISSING", f"No soundfont {name!r} in soundfonts/", where="soundfont", hint=_listing(ws))
    return known[name]


def chosen_soundfont(ws: Workspace, name: str | None) -> Path:
    """A soundfont by its path inside ``soundfonts/``, or the default one without a name. Refused when there is none,
    with the soundfonts there are."""
    if name:
        return soundfont_path(ws, name)
    default = default_soundfont(ws)
    if default is not None:
        return default
    if all_soundfonts(ws):  # only in folders, so none is the default
        raise BandroomError(
            "NO_SOUNDFONT",
            "No soundfont directly in soundfonts/, so none is the default one",
            where="soundfont",
            hint=f"{_listing(ws)} Name one as the soundfont, or move one directly into soundfonts/ to make it the default.",
        )
    raise BandroomError("NO_SOUNDFONT", f"No .sf2 or .sf3 soundfont in {ws.soundfonts_dir}", where="soundfont", hint=missing_hint(ws))


def _listing(ws: Workspace, *, besides: Path | None = None) -> str:
    """The soundfonts there are, by path, for a hint."""
    paths = [soundfont_name(ws, p) for p in all_soundfonts(ws) if p != besides]
    return f"Soundfonts: {', '.join(paths[:20]) or 'none'}. get_sounds lists them."


def install_default(ws: Workspace) -> list[Path]:
    """Download the default soundfont and its license into the project folder. Files already there are kept."""
    ws.soundfonts_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for item in DEFAULT:
        target = ws.soundfonts_dir / item.name
        if not target.exists():
            _download(item, target)
            written.append(target)
    return written


def download_if_missing(ws: Workspace) -> list[Path]:
    """Download the default soundfont again when the project folder has no soundfont at all."""
    return [] if default_soundfont(ws) else install_default(ws)


def missing_hint(ws: Workspace) -> str:
    return (
        f"Put a .sf2 or .sf3 soundfont in {ws.soundfonts_dir}, "
        "or run `bandroom connect` in the project folder to download the default one again."
    )


def _download(item: Download, target: Path) -> None:
    """Fetch one file into a temporary name beside the target; keep it only if its size and hash match."""
    partial = target.with_name(f".{target.name}.part")
    digest = hashlib.sha256()
    size = 0
    try:
        with fetch(item.url) as source, open(partial, "wb") as out:
            while chunk := source.read(CHUNK):
                size += len(chunk)
                if size > item.size:
                    break
                digest.update(chunk)
                out.write(chunk)
        if size != item.size or digest.hexdigest() != item.sha256:
            raise BandroomError(
                "SOUNDFONT_MISMATCH",
                f"{item.name} from {item.url} is not the expected file ({size} bytes)",
                where=str(target),
                hint="The file on the server changed or the download was cut off. Try `bandroom connect` again later, or put a soundfont in the folder yourself.",
            )
        os.replace(partial, target)
    except (OSError, http.client.HTTPException) as exc:  # HTTPException: the connection broke off mid-file
        raise BandroomError(
            "SOUNDFONT_DOWNLOAD",
            f"Could not download {item.name} from {item.url}: {getattr(exc, 'reason', None) or exc}",
            where=str(target),
            hint="Check the internet connection, then run `bandroom connect` in the project folder. You can also put a .sf2 or .sf3 soundfont in soundfonts/ yourself.",
        ) from exc
    finally:
        partial.unlink(missing_ok=True)


# --- what a soundfont offers -----------------------------------------------


def read_presets(path: Path) -> bytes:
    """The data of the soundfont's ``phdr`` chunk (its preset list), found without reading the samples."""
    return _read_lists(path)[1]


def soundfont_bytes(ws: Workspace, soundfont: str | None, bank_lsb: int = 0) -> tuple[str, bytes]:
    """A soundfont's path inside ``soundfonts/`` and its file (the default one unless named), with every preset moved
    to bank LSB ``bank_lsb`` (the high byte of its bank number, as the studio's synthesizer reads it) so several
    soundfonts can play side by side. 0 leaves the file as it is."""
    return _read(ws, soundfont, lambda path: _moved_to_bank_lsb(path, bank_lsb))


def _moved_to_bank_lsb(path: Path, bank_lsb: int) -> bytes:
    data = path.read_bytes()
    if not bank_lsb:
        return data
    _, phdr, at = _read_lists(path)
    out = bytearray(data)
    for i in range(at, at + len(phdr) - PRESET_RECORD.size, PRESET_RECORD.size):  # each record but the end marker
        out[i + PRESET_BANK_AT + 1] = bank_lsb  # the bank's high byte
    return bytes(out)


_INFO_KEYS = {b"INAM": "name", b"ICOP": "copyright"}  # what the soundfont list shows of its own description


def _read_lists(path: Path) -> tuple[dict[str, str], bytes, int]:
    """Walk the soundfont's RIFF chunks: its INFO list, its preset list and where that list starts in the file,
    skipping the samples."""
    info: dict[str, str] = {}
    with path.open("rb") as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
            raise BandroomError("BAD_SOUNDFONT", f"{path.name} is not a soundfont", hint="Use an .sf2 or .sf3 file.")
        end = 8 + int.from_bytes(head[4:8], "little")
        while f.tell() + 8 <= end:
            chunk = f.read(8)
            size = int.from_bytes(chunk[4:8], "little")
            if chunk[:4] != b"LIST":
                f.seek(size + (size & 1), os.SEEK_CUR)
                continue
            kind = f.read(4)
            stop = f.tell() + size - 4
            if kind not in (b"INFO", b"pdta"):
                f.seek(stop + (size & 1))
                continue
            while f.tell() + 8 <= stop:
                sub = f.read(8)
                sub_size = int.from_bytes(sub[4:8], "little")
                if kind == b"pdta" and sub[:4] == b"phdr":
                    at = f.tell()
                    return info, f.read(sub_size), at
                if kind == b"INFO" and sub[:4] in _INFO_KEYS:
                    info[_INFO_KEYS[sub[:4]]] = f.read(sub_size).split(b"\0", 1)[0].decode("latin-1").strip()
                    f.seek(sub_size & 1, os.SEEK_CUR)
                else:
                    f.seek(sub_size + (sub_size & 1), os.SEEK_CUR)
            f.seek(stop + (size & 1))
    raise BandroomError("BAD_SOUNDFONT", f"{path.name} has no preset list", hint="Use another .sf2 or .sf3 file.")


def soundfont_sounds(ws: Workspace, soundfont: str | None = None) -> tuple[str, list[Sound]]:
    """A soundfont's path inside ``soundfonts/`` and the sounds it offers: the default one unless named."""
    return _read(ws, soundfont, lambda path: parse_presets(read_presets(path)))


def _read(ws: Workspace, soundfont: str | None, read: Callable[[Path], T]) -> tuple[str, T]:
    """Read the chosen soundfont (``chosen_soundfont``). Refused, with the other soundfonts, when it is missing or
    cannot be read."""
    path = chosen_soundfont(ws, soundfont)
    try:
        return soundfont_name(ws, path), read(path)
    except BandroomError as exc:
        raise BandroomError(exc.code, exc.message, where="soundfont", hint=f"{exc.hint} {_listing(ws, besides=path)}") from exc


def studio_bank_lsb(ws: Workspace) -> dict[str, int]:
    """The bank LSB the studio gives each soundfont but the default one (which keeps 0): 1, 2, ... in list order."""
    default = default_soundfont(ws)
    others = [soundfont_name(ws, p) for p in all_soundfonts(ws) if p != default]
    return {name: n for n, name in enumerate(others[:127], start=1)}


def soundfont_list(ws: Workspace) -> list[dict[str, object]]:
    """Every soundfont under ``soundfonts/`` as the tools and the studio show it: path, folder, its own name,
    size, how many sounds and drum kits, and which one is the default. One that cannot be read says so."""
    out: list[dict[str, object]] = []
    default = default_soundfont(ws)
    for path in all_soundfonts(ws):
        relative = path.relative_to(ws.soundfonts_dir)
        row: dict[str, object] = {"soundfont": relative.as_posix(), "folder": relative.parent.as_posix() if relative.parent.parts else "", "size": path.stat().st_size}
        if path == default:
            row["default"] = True
        try:
            info, phdr, _ = _read_lists(path)
            sounds = parse_presets(phdr)
            row.update({"name": info.get("name") or path.stem, "sounds": sum(1 for s in sounds if not s.drums), "drum_kits": sum(1 for s in sounds if s.drums)})
            if info.get("copyright"):
                row["copyright"] = info["copyright"]
        except BandroomError as exc:
            row.update({"name": path.stem, "error": exc.message})
        out.append(row)
    return out
