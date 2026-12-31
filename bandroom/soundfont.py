"""The soundfonts a song plays with: files in the project folder's ``resources/``.

``bandroom-mcp init`` downloads the default soundfont, MuseScore_General (MIT), and its license file from MuseScore's
distribution server straight into the new project's ``resources/``. Each file must match a fixed size and SHA-256
hash, or it is not kept, and none is put over a file already there. ``bandroom-mcp connect`` downloads them again when the
folder has no default soundfont, and the license alone when that very soundfont is there without it. Besides these,
Bandroom connects to the internet only for its singing engine, as the MCP server starts (``src/engine.mts``).

The person may replace the soundfont or add others there, also in folders of their own
(``resources/piano/Salamander.sf2``), beside the voicebanks and vocoders. A track may play a sound from any of them; a
sound chosen without naming one is taken from the default soundfont: the first ``.sf2``, ``.sf3`` or ``.dls`` file, in
alphabetical order, directly in ``resources/``. Either way the work keeps the soundfont the sound was taken from, by its
path and content (``core.tracks``), and plays it from that one (``engine.performance``): a file added, renamed or put
in its place never changes a sound chosen before. Soundfonts are named by their path inside ``resources/``. Hidden files and folders (names
starting with a dot, such as the ``._`` files macOS leaves on some drives) are not soundfonts. ``resources/`` is
walked by the one reader of it (``engine/resources.mjs``, ``host.engine_read``), which follows no link: a soundfont
that is a link, or ``resources/`` itself as one, is not read.
"""

from __future__ import annotations

import errno
import hashlib
import io
import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import PurePosixPath
from typing import IO, TypeVar

from bandroom import host
from bandroom.core.sounds import SOUNDFONT_SUFFIXES, Sound, is_soundfont_name, is_visible_path, parse_presets, soundfont_text
from bandroom.errors import BandroomError
from bandroom.host import HostError, NetworkError
from bandroom.workspace import RESOURCES_DIR, Workspace, command, drop, gate, put_new, read_json, write_json

T = TypeVar("T")

CHUNK = 1024 * 1024
SHOWN = f"{RESOURCES_DIR}/"  # how a message names the folder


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


def default_soundfont(ws: Workspace) -> PurePosixPath | None:
    """The default soundfont, which a track plays from when it names none (``_default_of``). None when there is none
    there; refused when ``resources/`` itself cannot be looked into (``Folder.unread``)."""
    seen = soundfont_folder(ws)
    if seen.default is None and (why := seen.unread(ws.resources_dir)) is not None:
        raise why
    return seen.default


def _default_of(ws: Workspace, soundfonts: Iterable[PurePosixPath]) -> PurePosixPath | None:
    """The default soundfont among ``soundfonts`` (the soundfonts found, ``soundfont_folder``): the first, in
    alphabetical order, directly in ``resources/``."""
    return min((p for p in soundfonts if p.parent == ws.resources_dir), default=None)


@dataclass(frozen=True)
class FileLists:
    """A soundfont's own description (INFO) and preset list, read without its samples, and the state of its file
    (``_file_state``) they were read from: or why the file cannot be read as a soundfont (BAD_SOUNDFONT)."""

    state: tuple[object, ...]
    info: dict[str, str]
    sounds: list[Sound]
    error: BandroomError | None = None


@dataclass(frozen=True)
class Folder:
    """What ``resources/`` holds of soundfonts, seen once for one request: every soundfont by its name there
    (``soundfont_name``), folders included, the default first, then by path; which one is the default
    (``_default_of``); and what the request read of each file's own lists (``_lists_of``), read once. What one request
    decides from the folder (the default, the order, the listing, a soundfont found by its name, its sounds and the
    content its digest names) is decided from the same files and, for each file, from one state of it. A file the
    request found gone or changed (``failed``) stays so for the whole request, by whatever name it is asked for again
    (``_observed``): it is never read again as another choice. A folder under it that could not be listed
    (``unlisted``) hides what it holds: a soundfont asked for there is not known to be absent (``unread``). ``listed``:
    the soundfonts and the folders under ``resources/`` that could not be listed, in the one order the folder has (the
    default first, then by path), which ``paths`` keeps for its soundfonts."""

    paths: dict[str, PurePosixPath]
    default: PurePosixPath | None
    lists: dict[PurePosixPath, FileLists] = field(default_factory=dict, compare=False, repr=False)
    failed: dict[PurePosixPath, BandroomError] = field(default_factory=dict, compare=False, repr=False)
    unlisted: dict[PurePosixPath, BandroomError] = field(default_factory=dict, compare=False, repr=False)
    listed: tuple[PurePosixPath, ...] = field(default=(), compare=False, repr=False)

    def unread(self, path: PurePosixPath) -> BandroomError | None:
        """Why ``path``, not found by this look, may still be there: a folder holding it could not be listed."""
        return next((why for where, why in self.unlisted.items() if where == path or where in path.parents), None)


def soundfont_folder(ws: Workspace) -> Folder:
    """One look at the soundfonts in ``resources/`` (``Folder``), by the one walk of it (``engine/resources.mjs``): a
    file there named as a soundfont (``is_soundfont_name``) is one. One that is a link is found with that failure as its
    lists (``_linked``), in its place (the default too, so the next one is not taken in its stead), and a folder the walk
    could not list is kept as unlisted: neither is taken as absent, and neither keeps the others from being found. A
    hidden folder holds no soundfont, so nothing of it is found or failed. ``resources/`` itself as a link is a folder
    not listed; not there, or not a folder, it holds none."""
    root = ws.resources_dir
    try:
        told = host.engine_read("soundfonts", {"root": str(ws.resources_dir), "suffixes": list(SOUNDFONT_SUFFIXES)})
    except (OSError, HostError) as exc:
        logging.getLogger(__name__).error("resources/ could not be walked", exc_info=exc)
        return Folder({}, None, unlisted={root: _unreadable_entry(ws, root)})
    standing = told["resources"]
    if standing == "link":
        return Folder({}, None, unlisted={root: _linked(root)})
    if standing == "unreadable":
        return Folder({}, None, unlisted={root: _unreadable_entry(ws, root)})
    if standing != "folder":
        return Folder({}, None)
    found: list[PurePosixPath] = []
    lists: dict[PurePosixPath, FileLists] = {}
    for entry in told["soundfonts"]:
        if not is_soundfont_name(entry["path"]):
            continue
        path = root / entry["path"]
        found.append(path)
        if entry["state"] == "link":
            lists[path] = FileLists((), {}, [], _linked(path, ws))
    default = _default_of(ws, found)

    def place(path: PurePosixPath) -> tuple[bool, str]:  # the one order: the default first, then by path
        return path != default, soundfont_name(ws, path).lower()

    seen = Folder({soundfont_name(ws, p): p for p in sorted(found, key=place)}, default, lists)
    for where, why in told["unexamined"]:
        if why == "link" or (where and not is_visible_path(where)):
            continue  # a link is not looked into, and a hidden folder holds no soundfont
        path = root / where if where else root
        seen.unlisted[path] = _missing(seen, where) if why == "missing" else _unreadable_entry(ws, path)
    # a folder not listed in its place among them (resources/ itself, when it is the one not listed, holds no place:
    # nothing in it is known)
    return replace(seen, listed=tuple(sorted([*found, *(p for p in seen.unlisted if p != root)], key=place)))


def request_sounds(ws: Workspace) -> Callable[[str | None], tuple[str, list[Sound], str, bool]]:
    """What a write reads of the soundfonts, for one request (``core.tracks.Soundfonts``): a soundfont's path, its
    sounds (the default one without a name, ``soundfont_sounds``), the SHA-256 of the content they were read from
    (``soundfont_digest``) and whether that is a General MIDI soundfont (``general_midi``), all from one look at the
    folder, taken when first needed, and each file read once."""
    seen = cache(lambda: soundfont_folder(ws))

    def sounds(soundfont: str | None = None) -> tuple[str, list[Sound], str, bool]:
        name, listed = soundfont_sounds(ws, soundfont, seen())
        digest = soundfont_digest(ws, seen(), name)
        return name, listed, digest, general_midi(ws, digest) is True

    return sounds


# --- which soundfonts are General MIDI --------------------------------------------
# A soundfont's file has no place that says whether its programs are the General MIDI instruments. The person says it, for
# a soundfont's content (its SHA-256) in this project; Bandroom's own default one is General MIDI until they say
# otherwise, and any other is undecided until they do, which counts as not General MIDI. Its place in the folder, being the
# default and the numbers in it decide nothing. What a sound was chosen under stays with it (its body's ``general_midi``,
# ``core.tracks``): what is said later is for later choices.


def _said(ws: Workspace) -> dict[str, bool]:
    """What the person said, by content."""
    return {} if host.lstat(ws.soundfonts_path) is None else read_json(ws.soundfonts_path)["general_midi"]


def general_midi(ws: Workspace, sha256: str, said: dict[str, bool] | None = None) -> bool | None:
    """Whether the soundfont of that content is a General MIDI one; None while undecided."""
    return (_said(ws) if said is None else said).get(sha256, True if sha256 == DEFAULT[0].sha256 else None)


def set_general_midi(ws: Workspace, soundfont: str | None, is_general_midi: bool) -> dict[str, object]:
    """Keep what the person says of a soundfont (the default one unless named): of the content it has now, wherever that
    file is put."""
    folder = soundfont_folder(ws)
    name, _ = soundfont_sounds(ws, soundfont, folder)
    digest = soundfont_digest(ws, folder, name)
    with gate(ws):
        write_json(ws.soundfonts_path, {"general_midi": {**_said(ws), digest: is_general_midi}})
    return {"soundfont": name, "sha256": digest, "general_midi": is_general_midi}


def _seen(ws: Workspace, folder: Folder | None) -> Folder:
    """The look at ``resources/`` a caller took already, or one taken now."""
    return soundfont_folder(ws) if folder is None else folder


def soundfont_name(ws: Workspace, path: PurePosixPath) -> str:
    """How a soundfont is named everywhere: its path inside ``resources/``, with '/' between folders."""
    return path.relative_to(ws.resources_dir).as_posix()


def soundfont_path(ws: Workspace, name: str, folder: Folder | None = None) -> PurePosixPath:
    """A soundfont by its path inside ``resources/`` (as ``folder`` saw it, when given); refused if it is not one of
    them."""
    seen = _seen(ws, folder)
    if name not in seen.paths:
        raise seen.unread(ws.resources_dir / name) or _missing(seen, name)
    return seen.paths[name]


def _missing(folder: Folder, name: str) -> BandroomError:
    """SOUNDFONT_MISSING: ``resources/`` has no soundfont ``name``, whether none was there when ``folder`` was seen or
    the one found there was moved or deleted before it was read (``_present``). The request is refused; nothing is
    put in its place."""
    return BandroomError("SOUNDFONT_MISSING", f"No soundfont {name!r} in {SHOWN}", where="soundfont", hint=_listing(folder, besides=name))


@contextmanager
def _present(ws: Workspace, folder: Folder, path: PurePosixPath) -> Iterator[None]:
    """Reading a soundfont ``folder`` found in ``resources/``: every read of a found soundfont's file goes through here,
    and a read that fails is refused for what it found (``_read_failure``)."""
    try:
        yield
    except OSError as exc:
        raise _read_failure(ws, folder, path, exc) from exc


def _read_failure(ws: Workspace, folder: Folder, path: PurePosixPath, exc: OSError) -> BandroomError:
    """What a failed look at or read of a found soundfont's file says: one no longer there (moved or deleted after the
    folder was seen) is one not there at all (``_missing``); any other could not be read (``_not_read``)."""
    return _missing(folder, soundfont_name(ws, path)) if isinstance(exc, FileNotFoundError) else _not_read(ws, path, exc)


def _not_read(ws: Workspace, path: PurePosixPath, exc: OSError) -> BandroomError:
    """BAD_SOUNDFONT for a soundfont's file that is there and cannot be read (its permissions, a failing disk, a link put
    in its place), said without this computer's own report, which goes to its log only."""
    logging.getLogger(__name__).error("Soundfont %s could not be read", path, exc_info=exc)
    return _unreadable_entry(ws, path)


def _unreadable_entry(ws: Workspace, path: PurePosixPath) -> BandroomError:
    shown = SHOWN + ("" if path == ws.resources_dir else soundfont_name(ws, path))
    return BandroomError("BAD_SOUNDFONT", f"{shown} cannot be read", where="soundfont",
                         hint="It is there, but this computer did not let Bandroom read it (its permissions, its disk). Tell the person.")


def _linked(path: PurePosixPath, ws: Workspace | None = None) -> BandroomError:
    """BAD_SOUNDFONT for ``resources/`` itself (no ``ws``) or a soundfont in it (``ws``) that is a link: Bandroom
    reads only what is in the project's ``resources/`` itself, and follows no link."""
    shown = SHOWN + ("" if ws is None else soundfont_name(ws, path))
    return BandroomError("BAD_SOUNDFONT", f"{shown} is a link to another place", where="soundfont",
                         hint=f"Bandroom reads only files in the project's {SHOWN} itself, and left the link as it is. Tell the person: "
                              f"a soundfont file put in {SHOWN} itself (not a link to one elsewhere) can be played.")


def _changed(ws: Workspace, path: PurePosixPath) -> BandroomError:
    """SOUNDFONT_CHANGED: a soundfont's file changed while one request read it, so what it read is not of one file."""
    return BandroomError("SOUNDFONT_CHANGED", f"Soundfont {soundfont_name(ws, path)} changed while it was read", where="soundfont",
                         hint="Ask again: the soundfont is read as it is then.")


def _lists_of(ws: Workspace, folder: Folder, path: PurePosixPath) -> FileLists:
    """A found soundfont's own lists (``FileLists``), read once for the request that took ``folder``: what its listing
    row, its sounds and its digest (``soundfont_digest``) are all of. A file there that is not a soundfont, or that
    cannot be looked at or read (``_read_failure``), has lists that say why (one not looked at has no state). SOUNDFONT_MISSING when the file is gone,
    SOUNDFONT_CHANGED when it changed while they were read; and so again whenever the request asks for it after that
    (``_observed``)."""
    found = folder.lists.get(path)
    if found is None:
        with _observed(ws, folder, path):
            state: tuple[object, ...] = ()
            try:
                state = _file_state(path)
                info, sounds = read_lists(path)
                found = FileLists(state, info, sounds)
            except BandroomError as exc:
                found = FileLists(state, {}, [], exc)
            except OSError as exc:
                failure = _read_failure(ws, folder, path, exc)
                if failure.code in _OBSERVED_LOSS:
                    raise failure from exc
                found = FileLists(state, {}, [], failure)
            if state and _file_state(path) != state:
                raise _changed(ws, path)
        folder.lists[path] = found
    return found


@contextmanager
def _observed(ws: Workspace, folder: Folder, path: PurePosixPath) -> Iterator[None]:
    """Reading a found soundfont's file for ``folder``'s request (``_present``): a file the request already found gone
    or changed is refused again with that same error, not read again; one found so now is kept as found
    (``Folder.failed``)."""
    if path in folder.failed:
        raise folder.failed[path]
    try:
        with _present(ws, folder, path):
            yield
    except BandroomError as exc:
        if exc.code in _OBSERVED_LOSS:
            folder.failed[path] = exc
        raise


# What one read can find of a file that was there when the folder was seen: it is gone, or it changed.
_OBSERVED_LOSS = frozenset({"SOUNDFONT_MISSING", "SOUNDFONT_CHANGED"})


def chosen_soundfont(ws: Workspace, name: str | None, folder: Folder | None = None) -> PurePosixPath:
    """A soundfont by its path inside ``resources/``, or the default one without a name (as ``folder`` saw them,
    when given). Refused when there is none, with the soundfonts there are."""
    if name:
        return soundfont_path(ws, name, folder)
    seen = _seen(ws, folder)
    if seen.default is not None:
        return seen.default
    if (why := seen.unread(ws.resources_dir)) is not None:  # resources/ itself could not be listed: not known to have none
        raise why
    if seen.paths:  # only in folders, so none is the default
        raise BandroomError(
            "NO_SOUNDFONT",
            f"No soundfont directly in {SHOWN}, so none is the default one",
            where="soundfont",
            hint=f"{_listing(seen)} Name one as the soundfont, or move one directly into {SHOWN} to make it the default.",
        )
    raise BandroomError("NO_SOUNDFONT", f"No .sf2, .sf3 or .dls soundfont in {ws.resources_dir}", where="soundfont", hint=missing_hint(ws))


def _listing(folder: Folder, *, besides: str | None = None) -> str:
    """The soundfonts to choose from, by path, for a hint: those ``folder``'s request saw, without the refused one
    (``besides``) and any it found gone since."""
    gone = {path for path, why in folder.failed.items() if why.code == "SOUNDFONT_MISSING"}
    names = [name for name, path in folder.paths.items() if name != besides and path not in gone]
    return f"Soundfonts: {', '.join(names[:20]) or 'none'}. get_sounds lists them."


@dataclass(frozen=True)
class Installed:
    """What one download of the default soundfont and its license did in ``resources/``: the files it put there
    (``written``), the names it did not put its file at because one was put there while it was downloaded (``left``,
    left as they are), and why it stopped (``failed``; what was put there before that stays)."""

    written: tuple[PurePosixPath, ...] = ()
    left: tuple[PurePosixPath, ...] = ()
    failed: BandroomError | None = None


async def install_default(ws: Workspace) -> Installed:
    """What ``bandroom-mcp init`` downloads: the default soundfont Bandroom names and its license (``_install``)."""
    return await _install(ws, with_bank=True)


async def download_if_missing(ws: Workspace) -> Installed:
    """What ``bandroom-mcp connect`` downloads again (``_install``): the default soundfont Bandroom names only when the
    project folder has no default soundfont, and its license wherever that soundfont is in the folder's order. A
    folder that cannot be looked into is ``failed``, and nothing is downloaded."""
    try:
        with_bank = default_soundfont(ws) is None
    except BandroomError as exc:
        return Installed(failed=exc)
    return await _install(ws, with_bank=with_bank)


async def _install(ws: Workspace, *, with_bank: bool) -> Installed:
    """Download into the project's ``resources/`` (made when it is not there: ``_bank_folder``) what of the default
    soundfont Bandroom names (``with_bank``) and its license is not there, each decided once by one look at its name
    (``_file_at``): a name that holds a file is there, and nothing is downloaded for it. The license goes only with that
    very soundfont: the one just downloaded, or the file under its name with its fixed size and SHA-256
    (``_designated``, read only when the license is missing), never with a soundfont of the person's own. A look that
    fails is the outcome, never taken for an answer: what was downloaded before it stays in ``written``, and it is why
    the rest stopped (``failed``). A file put at a name while its download runs is left as it is (``left``)."""
    bank, notice = DEFAULT
    written: list[PurePosixPath] = []
    left: list[PurePosixPath] = []

    async def get(item: Download, target: PurePosixPath) -> None:
        (written if await _download(item, target) else left).append(target)

    try:
        folder = _bank_folder(ws, bank if with_bank else notice)
        target, notice_target = folder / bank.name, folder / notice.name
        if with_bank and not _file_at(target, bank):
            await get(bank, target)
        if not _file_at(notice_target, notice) and (
                target in written or (target not in left and _designated(ws, bank, target))):
            await get(notice, notice_target)
    except BandroomError as exc:
        return Installed(tuple(written), tuple(left), exc)
    return Installed(tuple(written), tuple(left))


def missing_hint(ws: Workspace) -> str:
    return (
        f"Put a .sf2, .sf3 or .dls soundfont in {ws.resources_dir}, "
        f"or run `{command('connect')}` in the project folder to download the default one again."
    )


def _retry(item: Download) -> str:
    """How to make good a download of ``item`` that failed, as the end of a hint, by what ``connect`` does then
    (``download_if_missing``): it downloads the soundfont again only while the folder has no default one, which a
    soundfont of the person's own is as well, and its license, which nothing of theirs replaces, for that soundfont."""
    again = f"`{command('connect')}` in the project folder to download {item.name} again"
    if not is_soundfont_name(item.name):
        return f"Run {again}."
    return (f"If no .sf2, .sf3 or .dls file is directly in {SHOWN}, run {again}, or put one there yourself. When one is there, that "
            "file is the default soundfont, and the command does not download this one.")


def _bank_folder(ws: Workspace, item: Download) -> PurePosixPath:
    """``resources/``, made when it is not there, for ``item`` to be downloaded into: a folder of the project itself.
    SOUNDFONT_NOT_SAVED when it is something else there (a file, or a link), which is left as it is."""
    folder = ws.resources_dir
    try:
        there = host.lstat(folder)
        if there is not None and there.kind == "link":
            raise _not_saved(item, folder, "it is a link to another place")
        if there is None:
            host.make_dir(folder)
        elif there.kind != "dir":
            raise _not_saved(item, folder, "it is there, but it is not a folder")
    except FileExistsError as exc:
        raise _not_saved(item, folder, "it is there, but it is not a folder") from exc
    except OSError as exc:
        raise _not_saved(item, folder, exc.strerror or str(exc)) from exc
    return folder


def _file_at(target: PurePosixPath, item: Download) -> bool:
    """Whether a file (or a link to one) is at ``target``, ``item``'s name, for an install to leave it as it is: False
    only when nothing is there. A name that holds something else (a folder, a link to nothing) cannot take a download,
    and a name this computer did not let Bandroom look at (in a folder this account may not search) is neither there nor
    not: both are SOUNDFONT_NOT_SAVED, and what is there is left as it is."""
    def refused(exc: OSError) -> BandroomError:
        return _not_saved(item, target, f"this computer did not let Bandroom look at it ({exc.strerror or exc})")

    try:
        if host.lstat(target) is None:
            return False
    except OSError as exc:
        raise refused(exc) from exc
    try:
        found = host.stat(target)
    except OSError as exc:
        if exc.errno not in (errno.ENOTDIR, errno.ELOOP):  # those: a link that leads to no file
            raise refused(exc) from exc
        found = None
    if found is not None and found.kind == "file":
        return True
    raise _not_saved(item, target, "something other than a file is there")


def _designated(ws: Workspace, item: Download, target: PurePosixPath) -> bool:
    """Whether the file at ``target`` is ``item`` itself, by its fixed size and SHA-256 (its name alone does not say so):
    False when it is known not to be (nothing or no plain file there, another size or content). A file this computer
    did not let Bandroom look at or read cannot be told either way, so nothing is downloaded for it, and that is the
    outcome (``_not_read``)."""
    try:
        found = host.lstat(target)
        if found is None or found.kind != "file" or found.size != item.size:
            return False
        with host.File(target) as f:
            return _sha256(f) == item.sha256
    except FileNotFoundError:
        return False  # gone since it was looked at: not there
    except OSError as exc:
        raise _not_read(ws, target, exc) from exc


async def _download(item: Download, target: PurePosixPath) -> bool:
    """Download one file into a temporary file of its own beside ``target`` (``host.download``), and put it in place as
    a new file (``put_new``) only if its size and SHA-256 are the ones fixed for it. False when a file was put at
    ``target`` meanwhile: that one is left as it is, and the download is not kept. What the network did not give is
    SOUNDFONT_DOWNLOAD, other bytes than fixed SOUNDFONT_MISMATCH, and what this computer did not let be saved
    SOUNDFONT_NOT_SAVED; none of them leaves a temporary file. The staged file has one owner at a time: the host while
    it is written, this until it is put in place, then ``put_new``."""
    try:
        got = await host.download(item.url, target.parent, target.name, item.size)
    except NetworkError as exc:
        raise BandroomError(
            "SOUNDFONT_DOWNLOAD",
            f"Could not download {item.name} from {item.url}: {exc}",
            where=str(target),
            hint=f"Check the internet connection. {_retry(item)}",
        ) from exc
    except OSError as exc:
        raise _not_saved(item, target, exc.strerror or str(exc)) from exc
    staged = got["staged"]
    if got.get("over") or got["size"] != item.size or got.get("sha256") != item.sha256:
        drop(staged)  # never put in place
        raise BandroomError(
            "SOUNDFONT_MISMATCH",
            f"{item.name} from {item.url} is not the expected file ({got['size']} bytes)",
            where=str(target),
            hint=f"The file on the server changed or the download was cut off. Trying later may help. {_retry(item)}",
        )
    try:
        put_new(staged, target)  # which removes the staged name, placed or not
    except FileExistsError:
        return False
    except OSError as exc:
        raise _not_saved(item, target, exc.strerror or str(exc)) from exc
    return True


def _not_saved(item: Download, where: PurePosixPath, why: str) -> BandroomError:
    """SOUNDFONT_NOT_SAVED: ``item`` could not be put in ``resources/``, for what is ``where`` (its name there, or the
    folder itself) or for what this computer did not let be done."""
    shown = SHOWN if where.name == RESOURCES_DIR else SHOWN + item.name
    return BandroomError(
        "SOUNDFONT_NOT_SAVED", f"{item.name} could not be saved at {shown}: {why}", where=str(where),
        hint=f"Nothing there was replaced. Check that {SHOWN} in the project folder is a folder that can be written to. {_retry(item)}",
    )


# --- what a soundfont is known by -------------------------------------------------
# A soundfont is known by its content: its SHA-256, never its name, size or times. The hash is taken once for each
# state of the file. On the systems Bandroom runs on (macOS, Linux) a write to a file, a file put in its place and a
# change of its times each give it a new status-change time (``ctime_ns``), which no program can set back; so a hash is
# used again only while the file's identity, size and times are all those it was taken under.

_HASHES: dict[PurePosixPath, tuple[tuple[object, ...], str]] = {}


def _file_state(path: PurePosixPath) -> tuple[object, ...]:
    """The file at ``path`` itself (a link in its place is not followed): its identity, size and times. FileNotFoundError
    when nothing is there."""
    found = host.lstat(path)
    if found is None:
        raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(path))
    return found.dev, found.ino, found.size, found.mtime_ns, found.ctime_ns


def soundfont_digest(ws: Workspace, folder: Folder, name: str) -> str:
    """The SHA-256 of soundfont ``name`` as ``folder``'s request read it: of the same state of the file as its
    listing row and its sounds (``_lists_of``), never of another one. SOUNDFONT_MISSING when it is gone before that
    content is read, SOUNDFONT_CHANGED when the file is no longer in that state."""
    path = soundfont_path(ws, name, folder)
    state = _lists_of(ws, folder, path).state
    known = _HASHES.get(path)
    if known is not None and known[0] == state:
        return known[1]
    with _observed(ws, folder, path):
        if _file_state(path) != state:
            raise _changed(ws, path)
        with host.File(path) as f:
            digest = _sha256(f)
        if _file_state(path) != state:
            raise _changed(ws, path)
    _HASHES[path] = (state, digest)
    return digest


def _sha256(f: IO[bytes] | host.File) -> str:
    """The SHA-256 of what is left to read in ``f``, read a part at a time."""
    digest = hashlib.sha256()
    while chunk := f.read(CHUNK):
        digest.update(chunk)
    return digest.hexdigest()


def soundfont_bytes(ws: Workspace, soundfont: str | None) -> tuple[str, bytes, str]:
    """A soundfont's path inside ``resources/``, its file as it is (the default one unless named) and the SHA-256 of
    those bytes: what they are of."""
    name, (data, digest) = _read(ws, soundfont, _content)
    return name, data, digest


def _content(path: PurePosixPath) -> tuple[bytes, str]:
    """One read of a soundfont (the file itself, never through a link): its bytes and their SHA-256. Every answer about
    the content it read (its bytes, preset list, hash) is made from these bytes, never from another read of the path."""
    data = host.read_bytes(path, nofollow=True)
    return data, hashlib.sha256(data).hexdigest()


# --- what a soundfont offers -----------------------------------------------

_INFO_KEYS = {b"INAM": "name", b"ICOP": "copyright"}  # what the soundfont list shows of its own description


def read_lists(path: PurePosixPath, data: bytes | None = None, *, offset: int = 0) -> tuple[dict[str, str], list[Sound]]:
    """Use the selected engine for DLS. For SF2 the PHDR allows listing without reading samples."""
    if offset or path.suffix.lower() == ".dls":
        try:
            result = host.engine_read("presets", {"offset": offset}, data if data is not None else host.read_bytes(path, nofollow=True))
        except HostError as exc:
            logging.getLogger(__name__).error("The sound bank could not be loaded", exc_info=exc)
            raise BandroomError("BAD_SOUNDFONT", f"{path.name} is not a readable sound bank", where="soundfont") from exc
        sounds = [Sound(*values) for values in result.pop("sounds")]
        return result, sounds
    with io.BytesIO(data) if data is not None else host.File(path) as f:
        info, phdr = _lists(f, path.name)
    return info, parse_presets(phdr)


def _lists(f: IO[bytes] | host.File, name: str) -> tuple[dict[str, str], bytes]:
    """Walk a soundfont's RIFF chunks: its INFO list and the data of its ``phdr`` chunk (its preset list), skipping
    the samples."""
    info: dict[str, str] = {}
    length = f.seek(0, io.SEEK_END)  # what there is to read
    f.seek(0)
    head = f.read(12)
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
        raise BandroomError("BAD_SOUNDFONT", f"{name} is not a soundfont", hint="Use an .sf2 or .sf3 file.")
    for chunk, size, at in chunks(f, 8 + int.from_bytes(head[4:8], "little"), length, name):
        if chunk != b"LIST":
            continue
        if size < 4:  # a list starts with its type
            raise _cut_short(name)
        kind = _exactly(f, 4, name)
        if kind not in (b"INFO", b"pdta"):
            continue
        for sub, sub_size, _ in chunks(f, at + size, length, name):
            if kind == b"pdta" and sub == b"phdr":
                return info, _exactly(f, sub_size, name)
            if kind == b"INFO" and sub in _INFO_KEYS:
                info[_INFO_KEYS[sub]] = soundfont_text(_exactly(f, sub_size, name))
    raise BandroomError("BAD_SOUNDFONT", f"{name} has no preset list", hint="Use another .sf2 or .sf3 file.")


def chunks(f: IO[bytes] | host.File, end: int, length: int, name: str) -> Iterator[tuple[bytes, int, int]]:
    """The RIFF chunks from where ``f`` stands up to ``end`` (the end of the chunk that holds them): each one's id, size
    and where its data starts. A chunk whose header or data is not all there, within ``end`` and within the ``length``
    of what there is to read, is refused (BAD_SOUNDFONT): the file is cut short, or its sizes disagree. After each,
    ``f`` moves past it (its data and the pad byte an odd size has), whatever was read of it; where no further header
    fits before ``end``, the walk ends."""
    while f.tell() + 8 <= end:
        head = f.read(8)
        size = int.from_bytes(head[4:8], "little")
        at = f.tell()
        if len(head) < 8 or at + size > min(end, length):
            raise _cut_short(name)
        yield head[:4], size, at
        f.seek(at + size + (size & 1))


def _exactly(f: IO[bytes] | host.File, size: int, name: str) -> bytes:
    """``size`` bytes read from ``f``, refused (BAD_SOUNDFONT) when fewer are there."""
    data = f.read(size)
    if len(data) < size:
        raise _cut_short(name)
    return data


def _cut_short(name: str) -> BandroomError:
    return BandroomError("BAD_SOUNDFONT", f"{name} is cut short: a part of it is missing", hint="Use another .sf2 or .sf3 file.")


def soundfont_sounds(ws: Workspace, soundfont: str | None = None, folder: Folder | None = None) -> tuple[str, list[Sound]]:
    """A soundfont's path inside ``resources/`` and the sounds it offers: the default one unless named. Read once for
    ``folder``'s request (``_lists_of``): its listing row says the same of it."""
    seen = _seen(ws, folder)
    path = chosen_soundfont(ws, soundfont, seen)
    lists = _lists_of(ws, seen, path)
    if lists.error is not None:
        raise _unreadable(seen, soundfont_name(ws, path), lists.error)
    return soundfont_name(ws, path), lists.sounds


def soundfont_offer(ws: Workspace, soundfont: str | None = None, folder: Folder | None = None) -> tuple[str, list[Sound], str]:
    """``soundfont_sounds`` with what they are of: the path, the sounds, and the SHA-256 of the content they were
    read from, all from one read (``_content``)."""
    def offer(path: PurePosixPath) -> tuple[list[Sound], str]:
        data, digest = _content(path)
        return read_lists(path, data)[1], digest

    name, (sounds, digest) = _read(ws, soundfont, offer, folder)
    return name, sounds, digest


def _read(ws: Workspace, soundfont: str | None, read: Callable[[PurePosixPath], T], folder: Folder | None = None) -> tuple[str, T]:
    """Read the chosen soundfont (``chosen_soundfont``). Refused, with the other soundfonts, when it is missing (also
    when it is gone by the time it is read: ``_present``) or cannot be read, as the look at the folder found it too
    (its lists' failure: one that is a link is never read)."""
    seen = _seen(ws, folder)
    path = chosen_soundfont(ws, soundfont, seen)
    name = soundfont_name(ws, path)
    failed = seen.lists.get(path)
    if failed is not None and failed.error is not None:
        raise _unreadable(seen, name, failed.error)
    with _present(ws, seen, path):
        try:
            return name, read(path)
        except BandroomError as exc:
            raise _unreadable(seen, name, exc) from exc


def _unreadable(folder: Folder, name: str, exc: BandroomError) -> BandroomError:
    """A chosen soundfont that cannot be read as one (BAD_SOUNDFONT), refused with the other soundfonts ``folder`` saw."""
    return BandroomError(exc.code, exc.message, where="soundfont", hint=f"{exc.hint} {_listing(folder, besides=name)}")


def soundfont_list(ws: Workspace, folder: Folder | None = None) -> list[dict[str, object]]:
    """Every soundfont under ``resources/`` (as ``folder`` saw them, when given) as the tools and the studio show
    it: path, folder, its own name, size, how many sounds and drum kits, and which one is the default, each row of
    one state of its file (``soundfont_row``). One that is not a soundfont or cannot be read says so (``error``); one
    gone by the time it is read refuses the list (SOUNDFONT_MISSING), as does one that changed while it was read
    (SOUNDFONT_CHANGED). A visible folder in it that could not be listed (``Folder.unlisted``) is a row of its own that
    says so, in its place (``Folder.listed``), and the soundfonts found elsewhere are listed as ever; when
    ``resources/`` itself could not be listed nothing in it is known, so the list is refused with why, not given as
    empty. Each that reads says whether it is a General MIDI one as the project has it now (``general_midi``: null while
    undecided)."""
    seen = _seen(ws, folder)
    if (why := seen.unlisted.get(ws.resources_dir)) is not None:
        raise why
    said = _said(ws)

    def row(path: PurePosixPath) -> dict[str, object]:
        if (failure := seen.unlisted.get(path)) is not None:
            return _unlisted_row(ws, path, failure)
        name = soundfont_name(ws, path)
        found = soundfont_row(ws, seen, name)
        if "error" in found:
            return found
        # nothing said, and not the size of Bandroom's own: undecided, without reading a large file whole to know it
        known = bool(said) or found["size"] == DEFAULT[0].size
        return {**found, "general_midi": general_midi(ws, soundfont_digest(ws, seen, name), said) if known else None}

    return [row(path) for path in seen.listed]


def _unlisted_row(ws: Workspace, path: PurePosixPath, why: BandroomError) -> dict[str, object]:
    """A folder under ``resources/`` that could not be listed, as the list shows it: its path and why."""
    name = soundfont_name(ws, path)
    return {"soundfont": name, "folder": name.rpartition("/")[0], "size": None, "name": path.name, "error": why.message}


def soundfont_row(ws: Workspace, folder: Folder, name: str) -> dict[str, object]:
    """Soundfont ``name`` as ``folder``'s request read it, as the list shows it (``soundfont_list``): path, folder, its
    own name, size, how many sounds and drum kits, whether it is the default; or, for one that is not a soundfont or
    cannot be read, why (``error``). Of one state of its file (``_lists_of``); only that file is read."""
    path = soundfont_path(ws, name, folder)
    lists = _lists_of(ws, folder, path)
    # the size of the file state read; none for an entry this computer did not let Bandroom look at
    row: dict[str, object] = {"soundfont": name, "folder": name.rpartition("/")[0], "size": lists.state[2] if lists.state else None}
    if path == folder.default:
        row["default"] = True
    if lists.error is None:
        sounds = lists.sounds
        row.update({"name": lists.info.get("name") or path.stem, "sounds": sum(1 for s in sounds if not s.drums), "drum_kits": sum(1 for s in sounds if s.drums)})
        if lists.info.get("copyright"):
            row["copyright"] = lists.info["copyright"]
    else:
        row.update({"name": path.stem, "error": lists.error.message})
    return row
