"""The soundfont a song plays with: a file in the project folder's ``soundfonts/``.

``bandroom init`` downloads the default soundfont, MuseScore_General (MIT),
and its license file from MuseScore's distribution server straight into the
new project folder. Each file must match a fixed size and SHA-256 hash, or it is
not kept. ``bandroom connect`` downloads it again when the folder has no
soundfont. These are the only times Bandroom connects to the internet.

The person may replace the soundfont or add others there. The studio
plays the first ``.sf2`` or ``.sf3`` file in alphabetical order. Hidden files
(names starting with a dot, such as the ``._`` files macOS leaves on some
drives) are not soundfonts.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from bandroom.core.sounds import Sound, parse_presets
from bandroom.errors import BandroomError
from bandroom.workspace import Workspace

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


def song_soundfonts(ws: Workspace) -> list[Path]:
    folder = ws.soundfonts_dir
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUFFIXES and not p.name.startswith("."))


def song_soundfont(ws: Workspace) -> Path | None:
    """The soundfont the song plays with, or None when the folder has none."""
    fonts = song_soundfonts(ws)
    return fonts[0] if fonts else None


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
    return [] if song_soundfont(ws) else install_default(ws)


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
    with path.open("rb") as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
            raise BandroomError("BAD_SOUNDFONT", f"{path.name} is not a soundfont", hint="Use an .sf2 or .sf3 file.")
        end = 8 + int.from_bytes(head[4:8], "little")
        while f.tell() + 8 <= end:
            chunk = f.read(8)
            size = int.from_bytes(chunk[4:8], "little")
            if chunk[:4] == b"LIST" and f.read(4) == b"pdta":
                stop = f.tell() + size - 4
                while f.tell() + 8 <= stop:
                    sub = f.read(8)
                    sub_size = int.from_bytes(sub[4:8], "little")
                    if sub[:4] == b"phdr":
                        return f.read(sub_size)
                    f.seek(sub_size + (sub_size & 1), os.SEEK_CUR)
                break
            f.seek(size + (size & 1) - (4 if chunk[:4] == b"LIST" else 0), os.SEEK_CUR)
    raise BandroomError("BAD_SOUNDFONT", f"{path.name} has no preset list", hint="Use another .sf2 or .sf3 file.")


def project_sounds(ws: Workspace) -> tuple[str | None, list[Sound]]:
    """The name of the soundfont the song plays with and the sounds it offers; no soundfont, no sounds."""
    path = song_soundfont(ws)
    if path is None:
        return None, []
    return path.name, parse_presets(read_presets(path))
