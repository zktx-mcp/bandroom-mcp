"""A work file's database (see ``schema.sql``), through the Node host's SQLite. Only ``create`` gives a database its
schema and its work format, for a work being made; every other reader opens the file that is there as it is
(``open_existing``), and only when its work format is one this Bandroom reads.

The work format is the file's SQLite ``user_version``: one number for everything a work file holds (its tables, the
events' payloads, lyrics among them, the renders and the JSON kept in their rows), and the one fact that decides
whether a Bandroom may open the file. ``FORMAT`` is the number this Bandroom makes and reads. A change after which a
work file would be misread, an older file by this Bandroom or a newer one by an older Bandroom, raises the number in
that same change. A file with a higher number
was saved by a newer Bandroom, and one with a lower number by an older one: ``open_existing`` reads that number and
refuses the file (WORK_NEWER, WORK_OLDER) before anything of the song is read from it or anything is written to it.
Every reader of a work file opens it there (the active work on each read and write, a backup being restored, a copy
being made, checked or stamped), so a Bandroom that does not know a file's format never replays it, appends to it,
backs it up or puts another work in its place, also when it was started before the file was saved. A file's number is
set once, when the file is made: nothing sets, raises or repairs it afterwards, and a backup is a copy that carries it.

A work file stays in SQLite's rollback-journal mode: while no write is open it is one whole file, with nothing beside it
that it depends on, so it can be copied, backed up and put in place as one (``bandroom.works``)."""

from __future__ import annotations

from typing import Any

from bandroom import host
from bandroom.errors import BandroomError
from bandroom.host import Db

FORMAT = 6  # the work format this Bandroom makes and reads: a work file's SQLite user_version


def schema() -> str:
    """The schema every work file is made with."""
    return host.read_text(f"{host.root()}/bandroom/db/schema.sql")


def create(path: Any) -> Db:
    """A new work database at ``path`` (an empty file staged for it, or none there): the schema and this Bandroom's
    work format (``FORMAT``), nothing else."""
    db = _connection(Db.open(path))
    try:
        db.script(f"{schema()}\nPRAGMA user_version = {FORMAT};")
    except BaseException:
        db.close()
        raise
    return db


def open_existing(path: Any, *, readonly: bool = False) -> Db:
    """The work database already at ``path``, opened as it is: no schema is given, no mode changed and its work format
    left as it is. WORK_NEWER when that format is higher than this Bandroom's (``FORMAT``), WORK_OLDER when it is lower
    and the file holds an event log: the file is closed again
    with nothing else read from it and nothing changed in it. The caller has seen the file there (and holds the
    project's gate, so nothing takes it away meanwhile); whether it holds a work, and why it cannot be read, is the
    caller's to judge."""
    db = _connection(Db.open(path, readonly=readonly))
    try:
        found = db.execute("PRAGMA user_version").fetchone()[0]
        if found < FORMAT and has_events(db):
            raise BandroomError(
                "WORK_OLDER", f"{path} was saved by an older Bandroom: its work format is {found}, and this Bandroom reads {FORMAT}",
                where="work",
                hint="Bandroom did not read the song in this file or change it: the song is as it was saved, and Bandroom does not "
                     "convert it. Leave the file where it is, under its name: do not move, rename or replace it. Tell the person that "
                     "the Bandroom version it was made with still opens it, and that this version works in a project of its own.",
            )
        if found > FORMAT:
            raise BandroomError(
                "WORK_NEWER", f"{path} was saved by a newer Bandroom: its work format is {found}, and this Bandroom reads up to {FORMAT}",
                where="work",
                hint="Bandroom did not read the song in this file or change it: the song is as it was saved. Only what needs this "
                     "file is refused: every read and change of the song when it is the project's active work, restoring it when it "
                     "is a backup. Leave the file where it is, under its name: do not move, rename or replace it. Ask the person to "
                     "update Bandroom in this AI app, then to restart the app's bandroom server and the studio, and ask again.",
            )
    except BaseException:
        db.close()
        raise
    return db


def has_events(db: Db) -> bool:
    """Whether the database holds the event log's table (``schema.sql``), as its schema says."""
    return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'events'").fetchone() is not None


def _connection(db: Db) -> Db:
    """The connection's own settings, none of them kept in the file: foreign keys, and a wait for a writer."""
    try:
        db.script("PRAGMA foreign_keys = ON; PRAGMA busy_timeout = 5000")
    except BaseException:
        db.close()
        raise
    return db
