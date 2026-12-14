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
import io
import os
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from collections.abc import Callable, Iterable, Iterator
from typing import IO, TypeVar

from bandroom.core.sounds import PRESET_BANK_AT, Sound, is_soundfont_name, parse_presets, preset_records, soundfont_text
from bandroom.errors import BandroomError
from bandroom.midi.numbers import DATA_BYTE_MAX
from bandroom.workspace import Workspace

T = TypeVar("T")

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
    """The default soundfont, which a track plays from when it names none (``_default_of``). None when there is none
    there."""
    folder = ws.soundfonts_dir
    return _default_of(ws, [p for p in folder.iterdir() if _is_soundfont(ws, p)]) if folder.is_dir() else None


def _default_of(ws: Workspace, soundfonts: Iterable[Path]) -> Path | None:
    """The default soundfont among ``soundfonts`` (files already found to be soundfonts, ``_is_soundfont``): the
    first, in alphabetical order, directly in ``soundfonts/``."""
    return min((p for p in soundfonts if p.parent == ws.soundfonts_dir), default=None)


@dataclass(frozen=True)
class FileLists:
    """A soundfont's own description (INFO) and preset list, read without its samples, and the state of its file
    (``_file_state``) they were read from: or why the file cannot be read as a soundfont (BAD_SOUNDFONT)."""

    state: tuple[int, ...]
    info: dict[str, str]
    sounds: list[Sound]
    error: BandroomError | None = None


@dataclass(frozen=True)
class Folder:
    """What ``soundfonts/`` holds, seen once for one request: every soundfont by its name there (``soundfont_name``),
    folders included, the default first, then by path; which one is the default (``_default_of``); and what the
    request read of each file's own lists (``_lists_of``), read once. What one request decides from the folder (the
    default, the order, the bank LSBs, the listing, a soundfont found by its name, its sounds and the content its
    digest names) is decided from the same files and, for each file, from one state of it. A file the request found
    gone or changed (``failed``) stays so for the whole request, by whatever name it is asked for again
    (``_observed``): it is never read again as another choice."""

    paths: dict[str, Path]
    default: Path | None
    lists: dict[Path, FileLists] = field(default_factory=dict, compare=False, repr=False)
    failed: dict[Path, BandroomError] = field(default_factory=dict, compare=False, repr=False)


def soundfont_folder(ws: Workspace) -> Folder:
    """One look at ``soundfonts/`` (``Folder``)."""
    folder = ws.soundfonts_dir
    if not folder.is_dir():
        return Folder({}, None)
    found = [p for p in folder.rglob("*") if _is_soundfont(ws, p)]
    default = _default_of(ws, found)
    ordered = sorted(found, key=lambda p: (p != default, soundfont_name(ws, p).lower()))
    return Folder({soundfont_name(ws, p): p for p in ordered}, default)


def request_sounds(ws: Workspace) -> Callable[[str | None], tuple[str, list[Sound]]]:
    """What a write reads of the soundfonts, for one request (``core.tracks.Soundfonts``): a soundfont's path and its
    sounds (the default one without a name, ``soundfont_sounds``), all from one look at the folder, taken when first
    needed, and each file read once."""
    seen = cache(lambda: soundfont_folder(ws))
    return lambda soundfont=None: soundfont_sounds(ws, soundfont, seen())


def _seen(ws: Workspace, folder: Folder | None) -> Folder:
    """The look at ``soundfonts/`` a caller took already, or one taken now."""
    return soundfont_folder(ws) if folder is None else folder


def all_soundfonts(ws: Workspace) -> list[Path]:
    """Every soundfont under ``soundfonts/``, folders included: the default first, then by path."""
    return list(soundfont_folder(ws).paths.values())


def _is_soundfont(ws: Workspace, path: Path) -> bool:
    """A soundfont file under ``soundfonts/``: a file whose name there, as it is offered and looked up
    (``soundfont_name``), is a soundfont's path (``is_soundfont_name``)."""
    return path.is_file() and is_soundfont_name(soundfont_name(ws, path))


def soundfont_name(ws: Workspace, path: Path) -> str:
    """How a soundfont is named everywhere: its path inside ``soundfonts/``, with '/' between folders."""
    return path.relative_to(ws.soundfonts_dir).as_posix()


def soundfont_path(ws: Workspace, name: str, folder: Folder | None = None) -> Path:
    """A soundfont by its path inside ``soundfonts/`` (as ``folder`` saw it, when given); refused if it is not one of
    them."""
    known = _seen(ws, folder).paths
    if name not in known:
        raise _missing(ws, name)
    return known[name]


def _missing(ws: Workspace, name: str) -> BandroomError:
    """SOUNDFONT_MISSING: ``soundfonts/`` has no soundfont ``name``, whether none was there when it was looked for or
    the one found there was moved or deleted before it was read (``_present``). The request is refused; nothing is
    put in its place."""
    return BandroomError("SOUNDFONT_MISSING", f"No soundfont {name!r} in soundfonts/", where="soundfont", hint=_listing(ws))


@contextmanager
def _present(ws: Workspace, path: Path) -> Iterator[None]:
    """Reading a soundfont found in ``soundfonts/``: a file no longer there when it is read (moved or deleted after the
    folder was seen) refuses the request as one not there at all (``_missing``). Every read of a found soundfont's
    file goes through here. Any other failure to read it is left as it is."""
    try:
        yield
    except FileNotFoundError as exc:
        raise _missing(ws, soundfont_name(ws, path)) from exc


def _changed(ws: Workspace, path: Path) -> BandroomError:
    """SOUNDFONT_CHANGED: a soundfont's file changed while one request read it, so what it read is not of one file."""
    return BandroomError("SOUNDFONT_CHANGED", f"Soundfont {soundfont_name(ws, path)} changed while it was read", where="soundfont",
                         hint="Ask again: the soundfont is read as it is then.")


def _lists_of(ws: Workspace, folder: Folder, path: Path) -> FileLists:
    """A found soundfont's own lists (``FileLists``), read once for the request that took ``folder``: what its listing
    row, its sounds and its digest (``soundfont_digest``) are all of. SOUNDFONT_MISSING when the file is gone,
    SOUNDFONT_CHANGED when it changed while they were read; and so again whenever the request asks for it after that
    (``_observed``)."""
    found = folder.lists.get(path)
    if found is None:
        with _observed(ws, folder, path):
            state = _file_state(path)
            try:
                info, phdr, _ = _read_lists(path)
                found = FileLists(state, info, parse_presets(phdr))
            except BandroomError as exc:
                found = FileLists(state, {}, [], exc)
            if _file_state(path) != state:
                raise _changed(ws, path)
        folder.lists[path] = found
    return found


@contextmanager
def _observed(ws: Workspace, folder: Folder, path: Path) -> Iterator[None]:
    """Reading a found soundfont's file for ``folder``'s request (``_present``): a file the request already found gone
    or changed is refused again with that same error, not read again; one found so now is kept as found
    (``Folder.failed``)."""
    if path in folder.failed:
        raise folder.failed[path]
    try:
        with _present(ws, path):
            yield
    except BandroomError as exc:
        if exc.code in _OBSERVED_LOSS:
            folder.failed[path] = exc
        raise


# What one read can find of a file that was there when the folder was seen: it is gone, or it changed.
_OBSERVED_LOSS = frozenset({"SOUNDFONT_MISSING", "SOUNDFONT_CHANGED"})


def chosen_soundfont(ws: Workspace, name: str | None, folder: Folder | None = None) -> Path:
    """A soundfont by its path inside ``soundfonts/``, or the default one without a name (as ``folder`` saw them,
    when given). Refused when there is none, with the soundfonts there are."""
    if name:
        return soundfont_path(ws, name, folder)
    default = default_soundfont(ws) if folder is None else folder.default
    if default is not None:
        return default
    if _seen(ws, folder).paths:  # only in folders, so none is the default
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


# --- what a soundfont is known by -------------------------------------------------
# A soundfont is known by its content: its SHA-256, never its name, size or times. The hash is taken once for each
# state of the file. On the systems Bandroom runs on (macOS, Linux) a write to a file, a file put in its place and a
# change of its times each give it a new status-change time (``st_ctime_ns``), which no program can set back; so a
# hash is used again only while the file's identity, size and times are all those it was taken under.

_HASHES: dict[Path, tuple[tuple[int, ...], str]] = {}


def _file_state(path: Path) -> tuple[int, ...]:
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def soundfont_digest(ws: Workspace, folder: Folder, name: str) -> str:
    """The SHA-256 of soundfont ``name`` as ``folder``'s request read it: of the same state of the file as its
    listing row and its sounds (``_lists_of``), never of another one. SOUNDFONT_MISSING when it is gone before that
    content is read, SOUNDFONT_CHANGED when the file is no longer in that state."""
    path = soundfont_path(ws, name, folder)
    state = _lists_of(ws, folder, path).state
    known = _HASHES.get(path)
    if known is not None and known[0] == state:
        return known[1]
    digest = hashlib.sha256()
    with _observed(ws, folder, path):
        if _file_state(path) != state:
            raise _changed(ws, path)
        with path.open("rb") as f:
            while chunk := f.read(CHUNK):
                digest.update(chunk)
        if _file_state(path) != state:
            raise _changed(ws, path)
    _HASHES[path] = (state, digest.hexdigest())
    return digest.hexdigest()


def soundfont_bytes(ws: Workspace, soundfont: str | None, bank_lsb: int = 0) -> tuple[str, bytes, str]:
    """A soundfont's path inside ``soundfonts/``, its file (the default one unless named) with every preset moved
    to bank LSB ``bank_lsb`` (the high byte of its bank number, as the studio's synthesizer reads it) so several
    soundfonts can play side by side (0 leaves the file as it is), and the SHA-256 of the file as it was read for
    them: what those bytes are of."""
    name, (data, digest) = _read(ws, soundfont, lambda path: _moved_to_bank_lsb(path, bank_lsb))
    return name, data, digest


def _content(path: Path) -> tuple[bytes, str]:
    """One read of a soundfont: its bytes and their SHA-256. Every answer about the content it read (moved bytes,
    preset list, hash) is made from these bytes, never from another read of the path."""
    data = path.read_bytes()
    return data, hashlib.sha256(data).hexdigest()


def _moved_to_bank_lsb(path: Path, bank_lsb: int) -> tuple[bytes, str]:
    data, digest = _content(path)
    if not bank_lsb:
        return data, digest
    _, phdr, at = _lists(io.BytesIO(data), path.name)  # where the presets are in the bytes read, not in the file now
    out = bytearray(data)
    for record, _ in preset_records(phdr):
        out[at + record + PRESET_BANK_AT + 1] = bank_lsb  # the bank's high byte
    return bytes(out), digest


_INFO_KEYS = {b"INAM": "name", b"ICOP": "copyright"}  # what the soundfont list shows of its own description


def _read_lists(path: Path) -> tuple[dict[str, str], bytes, int]:
    """Walk the soundfont file's RIFF chunks (``_lists``), skipping the samples."""
    with path.open("rb") as f:
        return _lists(f, path.name)


def _lists(f: IO[bytes], name: str) -> tuple[dict[str, str], bytes, int]:
    """Walk a soundfont's RIFF chunks: its INFO list, its preset list and where that list starts, skipping the
    samples."""
    info: dict[str, str] = {}
    head = f.read(12)
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
        raise BandroomError("BAD_SOUNDFONT", f"{name} is not a soundfont", hint="Use an .sf2 or .sf3 file.")
    for chunk, size, at in _chunks(f, 8 + int.from_bytes(head[4:8], "little")):
        if chunk != b"LIST":
            continue
        kind = f.read(4)
        if kind not in (b"INFO", b"pdta"):
            continue
        for sub, sub_size, sub_at in _chunks(f, at + size):
            if kind == b"pdta" and sub == b"phdr":
                return info, f.read(sub_size), sub_at
            if kind == b"INFO" and sub in _INFO_KEYS:
                info[_INFO_KEYS[sub]] = soundfont_text(f.read(sub_size))
    raise BandroomError("BAD_SOUNDFONT", f"{name} has no preset list", hint="Use another .sf2 or .sf3 file.")


def _chunks(f: IO[bytes], end: int) -> Iterator[tuple[bytes, int, int]]:
    """The RIFF chunks from where ``f`` stands up to ``end``: each one's id, size and where its data starts. After
    each, ``f`` moves past it (its data and the pad byte an odd size has), whatever was read of it."""
    while f.tell() + 8 <= end:
        head = f.read(8)
        size = int.from_bytes(head[4:8], "little")
        at = f.tell()
        yield head[:4], size, at
        f.seek(at + size + (size & 1))


def soundfont_sounds(ws: Workspace, soundfont: str | None = None, folder: Folder | None = None) -> tuple[str, list[Sound]]:
    """A soundfont's path inside ``soundfonts/`` and the sounds it offers: the default one unless named. Read once for
    ``folder``'s request (``_lists_of``): its listing row says the same of it."""
    seen = _seen(ws, folder)
    path = chosen_soundfont(ws, soundfont, seen)
    lists = _lists_of(ws, seen, path)
    if lists.error is not None:
        raise _unreadable(ws, path, lists.error)
    return soundfont_name(ws, path), lists.sounds


def soundfont_offer(ws: Workspace, soundfont: str | None = None, folder: Folder | None = None) -> tuple[str, list[Sound], str]:
    """``soundfont_sounds`` with what they are of: the path, the sounds, and the SHA-256 of the content they were
    read from, all from one read (``_content``)."""
    def offer(path: Path) -> tuple[list[Sound], str]:
        data, digest = _content(path)
        return parse_presets(_lists(io.BytesIO(data), path.name)[1]), digest

    name, (sounds, digest) = _read(ws, soundfont, offer, folder)
    return name, sounds, digest


def _read(ws: Workspace, soundfont: str | None, read: Callable[[Path], T], folder: Folder | None = None) -> tuple[str, T]:
    """Read the chosen soundfont (``chosen_soundfont``). Refused, with the other soundfonts, when it is missing (also
    when it is gone by the time it is read: ``_present``) or cannot be read."""
    path = chosen_soundfont(ws, soundfont, folder)
    with _present(ws, path):
        try:
            return soundfont_name(ws, path), read(path)
        except BandroomError as exc:
            raise _unreadable(ws, path, exc) from exc


def _unreadable(ws: Workspace, path: Path, exc: BandroomError) -> BandroomError:
    """A chosen soundfont that cannot be read as one (BAD_SOUNDFONT), refused with the other soundfonts."""
    return BandroomError(exc.code, exc.message, where="soundfont", hint=f"{exc.hint} {_listing(ws, besides=path)}")


def studio_bank_lsb(ws: Workspace, folder: Folder | None = None) -> dict[str, int]:
    """The bank LSB the studio gives each soundfont (as ``folder`` saw them, when given): the default one 0, the others
    1, 2, ... in list order up to 127. A soundfont past the 127th other one has none: it is left out, never given 0,
    which is the default one's. The one assignment: the studio's MIDI, the banks the page loads, the picker's lists
    and the engine run all take it from here."""
    seen = _seen(ws, folder)
    others = [name for name, p in seen.paths.items() if p != seen.default]
    default = {soundfont_name(ws, seen.default): 0} if seen.default is not None else {}
    return {**default, **{name: n for n, name in enumerate(others[:DATA_BYTE_MAX], start=1)}}  # bank LSBs 1 to 127


def soundfont_list(ws: Workspace, folder: Folder | None = None) -> list[dict[str, object]]:
    """Every soundfont under ``soundfonts/`` (as ``folder`` saw them, when given) as the tools and the studio show
    it: path, folder, its own name, size, how many sounds and drum kits, and which one is the default, each row of
    one state of its file (``_lists_of``). One that cannot be read says so; one gone by the time it is read refuses
    the list (SOUNDFONT_MISSING), as does one that changed while it was read (SOUNDFONT_CHANGED)."""
    out: list[dict[str, object]] = []
    seen = _seen(ws, folder)
    for name, path in seen.paths.items():
        lists = _lists_of(ws, seen, path)
        row: dict[str, object] = {"soundfont": name, "folder": name.rpartition("/")[0], "size": lists.state[2]}
        if path == seen.default:
            row["default"] = True
        if lists.error is None:
            sounds = lists.sounds
            row.update({"name": lists.info.get("name") or path.stem, "sounds": sum(1 for s in sounds if not s.drums), "drum_kits": sum(1 for s in sounds if s.drums)})
            if lists.info.get("copyright"):
                row["copyright"] = lists.info["copyright"]
        else:
            row.update({"name": path.stem, "error": lists.error.message})
        out.append(row)
    return out
