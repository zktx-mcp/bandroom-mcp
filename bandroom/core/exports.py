"""Writing a project's MIDI file when someone asks for one: the latest state or the state after any past event; and
putting any export's file in the project (``install``: the MIDI file, and the finished song's WAV file,
``bandroom.listening``).

Nothing writes one otherwise. A file already at the destination is the person's: it is replaced only when they
confirm it on this computer (``confirm_replace``), and stays as it was in every other case. Work files
and existing backups are not replaced at all (``install``)."""

from __future__ import annotations

import logging
from pathlib import PurePosixPath
from time import monotonic
from typing import Any

from bandroom import host, works
from bandroom.core.events import EventStore
from bandroom.core.inputs import track_names, require_kind
from bandroom.errors import BandroomError, require_whole
from bandroom.export.smf import export_bytes
from bandroom.workspace import Workspace, discard, drop, gate, resolved, staged_bytes

CALL_SECONDS = 120  # what a call gives the engine's reads (``call_deadline``) and the person's answer to the replace dialog
ASK_MARGIN = 10  # of those, what is kept for starting the dialog, putting the file in place and answering


def call_deadline() -> float:
    """When the engine's work for a tool call that starts now must be done: the call's time less what is kept for
    answering. An MCP call takes it once, as it is dispatched (``BandroomServer.call_tool``), for the performed read
    and the other reads of the engine and the work's store a tool makes with it. It bounds that work only, not the
    whole call; the common audio output takes none (``bandroom.listening``), so no song is cut to it."""
    return monotonic() + CALL_SECONDS - ASK_MARGIN


OSASCRIPT = "/usr/bin/osascript"
# The dialog: a fixed script. What it names (the file and the revision) and how long it waits are its arguments, never
# part of it. Cancel is the default button, so only choosing Replace replaces the file.
DIALOG_SCRIPT = (
    "on run argv",
    "set {sourceFile, targetPath, revisionText, waitTime} to argv",
    'set dialogReply to display dialog "Replace this file with the export of " & sourceFile & " at revision " & revisionText & "?" & return & return & targetPath'
    ' & return & return & "What it holds now will be lost." buttons {"Cancel", "Replace"} default button "Cancel"'
    ' cancel button "Cancel" with title "Bandroom export" with icon caution giving up after (waitTime as integer)',
    'if gave up of dialogReply then return "gave up"',
    "return button returned of dialogReply",
    "end run",
)


def export_name(file: str, extension: str) -> str:
    """The same work stem for project files and Studio downloads, independent of the song title."""
    return file.removesuffix(works.WORK_SUFFIX) + "." + extension


async def export_project(store: EventStore, ws: Workspace, *, at_revision: int | None = None, out: Any = None, tracks: list[str] | None = None) -> dict[str, Any]:
    """Write the song to a MIDI file: the latest state, or the state after ``at_revision``. One state is read and built
    once, so the file, its revision and its counts are of that state whatever is recorded meanwhile; it is put in place
    only while the work it was read from is still the active one (``install``). Without ``out`` the latest state goes
    to exports/ and an earlier one to exports/at-NNNNNN/. What the song asks of Bandroom's synthesizer that no
    MIDI file carries is named (``not_in_file``)."""
    deadline = monotonic() + CALL_SECONDS
    if at_revision is not None:
        require_whole(
            at_revision, 1, store.latest_revision(), "BAD_REVISION", "at_revision",
            where="at_revision",
            hint="Leave it out to export the latest state.",
        )
        # A switch can select another work at the same revision between these two reads.
        checked = store.work
        assert checked is not None
        with store.expecting(checked.id):
            state = store.state_at(at_revision)
    else:
        state = store.state
    if tracks is not None:
        tracks = track_names(state, tracks, code="BAD_ARGUMENT")
        if not tracks:
            raise BandroomError("BAD_ARGUMENT", "Choose at least one instrument track.", where="tracks")
        for name in tracks:
            require_kind(name, state["tracks"][name], vocal=False, doing="exports MIDI", where="tracks")
    built = export_bytes(state, tracks=tracks)
    work = store.work  # the work that state was read from
    assert work is not None
    if out is None:
        folder = ws.exports_dir if at_revision is None else ws.exports_dir / f"at-{built.revision:06d}"
        out = folder / export_name(work.file, "mid")
    entry, left = await install(ws, store, PurePosixPath(str(out)), built.data, built.revision, deadline, work=work.id, file=work.file)
    return {"path": str(entry), "file": work.file, "work": work.id, "revision": built.revision, "tracks": built.tracks, "notes": built.notes,
            **({"not_in_file": built.not_in_file} if built.not_in_file else {}), "warnings": [*built.warnings, *left]}


async def install(ws: Workspace, store: EventStore, asked: PurePosixPath, data: bytes, revision: int, deadline: float, *,
                  work: str, file: str) -> tuple[PurePosixPath, list[str]]:
    """Put the file ``data``, the song at ``revision``, at ``asked``: the file of that name in the folder the path
    actually leads to, which is inside the project. A new file is put there only if no other appeared meanwhile; a file
    already there is replaced only when the person confirms it before ``deadline``, and only if it is still the file
    they were asked about. All works and existing backups (``works.holds``) are never replaced by an export: they
    are not asked about.
    The project folder must hold the project ``store`` reads (``EventStore.project_here``) before anything is done in
    it, again before the file is staged (after the person's answer, which can take long) and again inside the project's
    gate when it is put in place, so a song is never written into another project's folder. Inside that gate the work
    ``data`` was made of (``work``: its id) must also still be the active work (``EventStore.require_work``,
    WORK_REPLACED otherwise): a file of a song a switch left behind meanwhile is not put where the person
    takes the song from; the same work's song moving on does not stop it. The folder is put to in the gate only while
    it is still the folder found, at the same path.
    Gives the file's path, and what was left over after it was written."""
    store.project_here()
    folder, name = PurePosixPath(resolved(asked.parent)), asked.name
    if not ws.contains(folder):
        raise BandroomError(
            "OUTSIDE_PROJECT",
            f"{asked} is outside the project folder {ws.root}",
            where="output",
            hint=f"Write it inside the project folder, for example {ws.exports_dir / 'song.mid'}; copy it elsewhere from there.",
        )
    entry = folder / name
    try:
        host.make_dir(folder, parents=True)
        place = host.stat(folder)
        before = host.lstat(entry)
        of_works = before is not None and works.holds(ws, place, before)
    except OSError as exc:
        raise _not_written(entry, exc) from exc
    if before is not None:
        if before.kind == "dir":
            raise BandroomError("EXPORT_FAILED", f"{entry} could not be written: it is a folder", where=str(entry), hint="Give a file name.")
        if of_works:
            raise BandroomError(
                "EXPORT_FAILED",
                f"{entry} was not replaced: it is a work file, the active choice or an existing backup. The file there is as it was.",
                where=str(entry),
                hint=f"Export to another name, for example {ws.exports_dir / 'song.mid'}.",
            )
        refused = await confirm_replace(file, entry, revision, int(deadline - monotonic()) - ASK_MARGIN)
        if refused is not None:
            raise BandroomError(
                "EXPORT_FAILED",
                f"{entry} was not replaced: {refused}. The file there is as it was.",
                where=str(entry),
                hint="Export again when the person can answer, or ask them to move the file first.",
            )
    store.project_here()  # after the person's answer: nothing of this song in another project's folder
    try:
        staged = staged_bytes(folder, name, data)
    except OSError as exc:
        raise _not_written(entry, exc) from exc
    try:
        with gate(ws):  # still this project's folder, and still the work the file is of, after the dialog or the wait
            store.require_work(work)
            _same_folder(folder, place, entry)
            if before is None:
                host.link(staged, entry)  # fails if a file appeared meanwhile
            else:
                now = host.lstat(entry)
                if now is None or _identity(now) != _identity(before):
                    raise BandroomError(
                        "EXPORT_FAILED",
                        f"{entry} was not replaced: it changed while the person was asked, and is left as it is now.",
                        where=str(entry),
                        hint="Export again to be asked about the file as it is now.",
                    )
                host.rename(staged, entry)
    except BaseException as exc:
        drop(staged)  # the temporary file of an export not put in place
        if isinstance(exc, FileExistsError):
            raise BandroomError(
                "EXPORT_FAILED",
                f"{entry} was not written: another file was put there meanwhile, and is left as it is.",
                where=str(entry),
                hint="Export again to be asked whether to replace it.",
            ) from exc
        if isinstance(exc, OSError):
            raise _not_written(entry, exc) from exc
        raise
    left = []
    if before is None:  # the file is a second name of the temporary one, which is not wanted now
        try:
            discard(staged)
        except OSError as exc:
            logging.getLogger(__name__).error("Could not remove %s", staged, exc_info=exc)
            left.append(f"The file was written, but its temporary copy {staged} could not be removed ({exc.strerror or exc}); it can be deleted.")
    return entry, left


async def confirm_replace(file: str, entry: Any, revision: int, seconds: int) -> str | None:
    """Ask the person on this computer whether to replace the file at ``entry`` with the song at ``revision``, waiting
    ``seconds`` at most. None when they chose Replace; otherwise why the file is not replaced. No argument of a tool
    or a command answers for them."""
    if seconds < 1:
        return "no time was left to ask the person"
    try:
        done = await run_dialog(dialog_command(file, entry, revision, seconds), seconds + ASK_MARGIN / 2)
    except OSError as exc:
        logging.getLogger(__name__).error("The replace dialog could not be shown", exc_info=exc)
        return "the person could not be asked on this computer"
    if done.timed_out:
        return "the person did not answer in time"
    answer = done.stdout.strip()
    if done.status == 0 and answer == b"Replace":
        return None
    if done.status == 0 and answer == b"gave up":
        return "the person did not answer in time"
    if "(-128)" in done.stderr:  # the Cancel button
        return "the person chose Cancel"
    logging.getLogger(__name__).error("The replace dialog failed (%s): %s", done.status, done.stderr.strip())
    return "the person could not be asked on this computer"


def dialog_command(file: str, entry: Any, revision: int, seconds: int) -> list[str]:
    return [OSASCRIPT, *(part for line in DIALOG_SCRIPT for part in ("-e", line)), file, str(entry), str(revision), str(seconds)]


async def run_dialog(command: list[str], timeout: float) -> host.Ran:
    """Show the dialog and await the person's answer apart from this process: nothing reaches its input, its output is
    kept from this process's own (an MCP server's is the protocol), and it is given none of this process's environment
    (it needs none of it)."""
    return await host.run(command, input=b"", env={}, timeout=timeout)


def _identity(found: host.Stat) -> tuple[Any, ...]:
    """What tells the file the person was asked about from any other: the entry, and its last change."""
    return (found.dev, found.ino, found.mode, found.size, found.mtime_ns, found.ctime_ns)


def _same_folder(folder: PurePosixPath, place: host.Stat | None, entry: PurePosixPath) -> None:
    """The folder is still the one found inside the project, by the same path."""
    now = host.stat(folder)
    if resolved(folder) != str(folder) or place is None or now is None or now.identity != place.identity:
        raise BandroomError("EXPORT_FAILED", f"{entry} was not written: its folder changed meanwhile.", where=str(entry), hint="Export again.")


def _not_written(entry: Any, exc: OSError) -> BandroomError:
    return BandroomError(
        "EXPORT_FAILED",
        f"{entry} could not be written: {exc.strerror or exc}",
        where=str(entry),
        hint="Check that the path is a file name in a folder that can be written to and has free space.",
    )
