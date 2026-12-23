"""A work file's database (see ``schema.sql``), through the Node host's SQLite. Only ``create`` gives a database its
schema, for a work being made; every other reader opens the file that is there as it is (``open_existing``).

A work file stays in SQLite's rollback-journal mode: while no write is open it is one whole file, with nothing beside it
that it depends on, so it can be copied, backed up and put in place as one (``bandroom.works``)."""

from __future__ import annotations

from typing import Any

from bandroom import host
from bandroom.host import Db


def schema() -> str:
    """The schema every work file is made with."""
    return host.read_text(f"{host.root()}/bandroom/db/schema.sql")


def create(path: Any) -> Db:
    """A new work database at ``path`` (an empty file staged for it, or none there): the schema, nothing else."""
    db = _connection(Db.open(path))
    try:
        db.script(schema())
    except BaseException:
        db.close()
        raise
    return db


def open_existing(path: Any, *, readonly: bool = False) -> Db:
    """The work database already at ``path``, opened as it is: no schema is given and no mode changed. The caller
    has seen the file there (and holds the project's gate, so nothing takes it away meanwhile); whether it holds a
    work, and why it cannot be read, is the caller's to judge."""
    return _connection(Db.open(path, readonly=readonly))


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
