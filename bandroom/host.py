"""The Node host, from Python: the one module through which Bandroom's Python reads and writes anything.

Bandroom's Python runs in Pyodide inside the Node process (``src/python.mts``), which registers its host
(``src/host.mts``) as the module ``bandroom_host``. Every call here is one primitive of it, made by one rule: what this
computer completes in place (a look at or a change of a file or folder, an SQLite statement on a database it holds
open, the project's gate, one action of the work's own store or one job of an engine reader) is answered at once; what
waits on anything outside this process (a download from the network, a child process, run to its end or talked to in
turns) is awaited: Python awaits the host's promise, and Node's event loop keeps serving meanwhile. Python is entered
one request at a time, and nothing awaited is called inside the project's gate (the host refuses it). What to read,
write, keep or refuse is decided by the caller.

A failure comes back as it happened: a file system error as the ``OSError`` its code names (``FileNotFoundError`` for
ENOENT, ``TimeoutError`` for ETIMEDOUT and so on, with the path), an SQLite error as ``DbError`` with SQLite's name for
its result code, an outcome the work's store tells as ``WorkExit`` with its status, what the network did not give as
``NetworkError``, and anything else as ``HostError``. Outside Pyodide there is no host: the first call raises
``HostError``, and the calculation modules never make one.
"""

from __future__ import annotations

import errno
import json
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

GATE_SECONDS = 30.0  # how long an action waits for another Bandroom process to leave the project's gate


class HostError(Exception):
    """A host call that failed otherwise than by the file system, SQLite or the work's store."""


class DbError(Exception):
    """An SQLite error: ``name`` is SQLite's name for its primary result code (``SQLITE_NOTADB``), None when unknown."""

    def __init__(self, name: str | None, message: str) -> None:
        super().__init__(message)
        self.name = name
        self.message = message


class WorkExit(Exception):
    """An outcome the work's store tells (``engine/work.mjs``), by its status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class NetworkError(HostError):
    """A download the network did not give (``download``): no answer, an answer that is not the file, or one cut off."""


def _host() -> Any:
    try:
        import bandroom_host  # registered by the Node host
    except ImportError as exc:
        raise HostError("Bandroom's input and output run only in its Node host") from exc
    return bandroom_host


def _sent(args: dict[str, Any] | None, data: bytes | None) -> tuple[str, Any]:
    """A call's arguments as the host takes them: JSON text, and the bytes it writes or sends, when any."""
    if data is not None:
        from pyodide.ffi import to_js

        data = to_js(data)
    return json.dumps(args or {}, ensure_ascii=False), data


def _answer(reply: Any) -> Any:
    """What a host call answered (``Reply`` in ``src/host.mts``), the one reading of every reply, given at once or
    awaited: JSON, bytes, both, or the failure raised."""
    tag = reply[0]
    if tag == "json":
        return json.loads(reply[1])
    if tag == "bytes":
        return reply[1].to_bytes()
    if tag == "both":
        return json.loads(reply[1]), reply[2].to_bytes()
    _raise(json.loads(reply[1]))


def _call(name: str, args: dict[str, Any] | None = None, data: bytes | None = None) -> Any:
    """A primitive Node gives at once."""
    return _answer(_host().call(name, *_sent(args, data)))


async def _awaited(name: str, args: dict[str, Any] | None = None, data: bytes | None = None) -> Any:
    """A primitive Node gives asynchronously, awaited."""
    return _answer(await _host().call_async(name, *_sent(args, data)))


def _raise(told: dict[str, Any]) -> None:
    kind = told["kind"]
    if kind == "os":
        number = getattr(errno, told["code"], None)
        if isinstance(number, int):
            raise OSError(number, os.strerror(number), told.get("path"))
        raise OSError(told["message"])
    if kind == "sqlite":
        raise DbError(told.get("name"), told["message"])
    if kind == "work":
        raise WorkExit(told["status"], told["message"])
    if kind == "network":
        raise NetworkError(told["message"])
    raise HostError(told["message"])


def _text(path: Any) -> str:
    return str(path)


# --- files and folders ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Stat:
    """A file as one look found it: its identity (device, inode, as decimal text), size, times and kind (file, dir,
    link or other)."""

    dev: str
    ino: str
    links: int
    size: int
    mtime_ns: str
    ctime_ns: str
    mode: int
    kind: str

    @property
    def identity(self) -> tuple[str, str]:
        return self.dev, self.ino


def _stat(found: dict[str, Any] | None) -> Stat | None:
    return None if found is None else Stat(**found)


def lstat(path: Any) -> Stat | None:
    """The entry at ``path`` itself (a link is not followed); None when nothing is there."""
    return _stat(_call("lstat", {"path": _text(path)}))


def stat(path: Any) -> Stat | None:
    """The file ``path`` leads to (links followed); None when nothing is there."""
    return _stat(_call("stat", {"path": _text(path)}))


def list_dir(path: Any) -> list[tuple[str, str]]:
    """The entries of a folder, each (name, kind), as the folder holds them (no order)."""
    return [(name, kind) for name, kind in _call("list", {"path": _text(path)})]


def read_bytes(path: Any, *, nofollow: bool = False) -> bytes:
    """The whole file (``nofollow``: refused, ELOOP, when the path itself is a link)."""
    return _call("read", {"path": _text(path), "nofollow": nofollow})


def read_text(path: Any, *, nofollow: bool = False) -> str:
    return read_bytes(path, nofollow=nofollow).decode("utf-8")


def read_range(path: Any, offset: int, size: int) -> bytes:
    """Up to ``size`` bytes from ``offset``: fewer only where the file ends."""
    return _call("read", {"path": _text(path), "offset": offset, "size": size})


class File:
    """A file read in parts as a binary file object is (``read``, ``seek``, ``tell``), each part one host read: for
    readers that look at a few places of a large file."""

    def __init__(self, path: Any) -> None:
        self.path = _text(path)
        found = stat(self.path)
        if found is None:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), self.path)
        self.size = found.size
        self._at = 0

    def __enter__(self) -> File:
        return self

    def __exit__(self, *_: Any) -> None:
        pass

    def read(self, size: int = -1) -> bytes:
        size = self.size - self._at if size < 0 else size
        if size <= 0:
            return b""
        data = read_range(self.path, self._at, size)
        self._at += len(data)
        return data

    def seek(self, offset: int, whence: int = 0) -> int:
        self._at = {0: offset, 1: self._at + offset, 2: self.size + offset}[whence]
        return self._at

    def tell(self) -> int:
        return self._at


def make_dir(path: Any, *, parents: bool = False) -> None:
    """A new folder (FileExistsError when one is there), or with ``parents`` the folder and those above it, made where
    they are not (a folder there already is fine; a file there is FileExistsError)."""
    _call("mkdir", {"path": _text(path), "parents": parents})


def remove_tree(path: Any) -> None:
    """The folder ``path`` and all in it removed (a link in it is removed, not followed); nothing when it is not there."""
    _call("rmtree", {"path": _text(path)})


def stage(folder: Any, name: str, data: bytes = b"", *, mode: int | None = None) -> str:
    """``data`` in a new temporary file of its own in ``folder``, named after ``name`` (hidden), written to the disk,
    owner-only unless ``mode`` is given: for the caller to put in place. A staging that fails leaves no file."""
    return _call("stage", {"folder": _text(folder), "name": name, "mode": mode}, data)


def link(source: Any, target: Any) -> None:
    """``target`` made a second name of ``source``: FileExistsError when a name is there, which is left as it is."""
    _call("link", {"from": _text(source), "to": _text(target)})


def rename(source: Any, target: Any) -> None:
    """``source`` put at ``target``, in one step, over whatever file was there."""
    _call("rename", {"from": _text(source), "to": _text(target)})


def unlink(path: Any) -> None:
    _call("unlink", {"path": _text(path)})


def realpath(path: Any) -> str:
    return _call("realpath", {"path": _text(path)})


def sync(path: Any) -> None:
    """What was written to the file or folder ``path`` (a folder: its names) made to reach the disk."""
    _call("sync", {"path": _text(path)})


# --- this process ---------------------------------------------------------------------------------------------------


def env(name: str) -> str | None:
    return _call("env", {"name": name})


def cwd() -> str:
    return _call("cwd")


def node() -> str:
    """The Node.js that runs this process."""
    return _call("node")


def root() -> str:
    """The package's folder: Bandroom's Python (``bandroom/``), engine files and the studio's page are in it."""
    return _call("root")


def vocal_engine() -> dict[str, Any]:
    """The singing engine of this computer as it is now (``src/engine.mts``): its ``system``, as .NET names it
    (``osx-arm64``), its ``folder`` and its ``program`` (None where there can be none), why it is not ready (``unready``,
    one word: ``engine.vocal`` says it), None when it is, and what it says of itself (``about``), None when that is not
    known here. ``archive_sha256`` identifies the pinned archive even while downloading or ready.
    ``download_size`` is present only while the archive is offered for download."""
    return _call("vocal_engine")


def analysis(task: str) -> dict[str, Any]:
    """Local CLI and model availability. Recheck their content before a run."""
    return _call("analysis", {"task": task})


def download_analysis(task: str, hashes: list[str]) -> None:
    _call("download_analysis", {"task": task, "hashes": hashes})


def download_singing_engine() -> None:
    """Start the consented download in the background. Check its status through ``vocal_engine``."""
    _call("download_singing_engine")


def strerror(code: str) -> str:
    """What this computer says of a system error, by its code (EADDRINUSE: "Address already in use")."""
    number = getattr(errno, code, None)
    return os.strerror(number) if isinstance(number, int) else code


def given_bytes(value: Any) -> bytes:
    """Bytes the host handed to Python with a request it serves (a JavaScript Uint8Array), as bytes."""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    return b"" if value is None else value.to_bytes()


@dataclass(frozen=True)
class Ran:
    """A child process run to its end, or stopped when its time ran out (``timed_out``)."""

    status: int | None
    signal: str | None
    timed_out: bool
    stdout: bytes
    stderr: str


async def run(argv: Sequence[str], *, input: bytes = b"", timeout: float | None = None, env: dict[str, str] | None = None,
              cwd: Any = None) -> Ran:
    """``argv`` run with ``input`` on its standard input, awaited to its end (killed when ``timeout`` seconds pass),
    with this process's environment unless ``env`` is given. OSError when it cannot be started."""
    return _ran(*await _awaited("run", {"argv": list(argv), "timeout": timeout, "env": env,
                                        "cwd": None if cwd is None else _text(cwd)}, input))


def _ran(told, stdout) -> Ran:
    return Ran(told["status"], told["signal"], told["timed_out"], stdout, told["stderr"])


def start_analysis(argv: Sequence[str], *, cwd: Any, env: dict[str, str], timeout: float) -> None:
    """Use the same timed run in Node, delivering its reply later through the server's queue."""
    _call("start_analysis", {"argv": list(argv), "cwd": _text(cwd), "env": env, "timeout": timeout})


def analysis_result(reply: Any) -> Ran:
    return _ran(*_answer(reply))


class Exchange:
    """A child process talked to in turns (``argv``, started at once): what is sent to its input, and its output read a
    line or a number of bytes at a time, each turn awaited for up to ``timeout`` seconds (TimeoutError when they run
    out; None waits as long as it takes). ``close`` ends its input and awaits its end: (exit status, its error output);
    ``kill`` stops it wherever it is. OSError when it cannot be started or written to. It has this process's
    environment unless ``env`` is given.

    With ``quiet`` it is a child no request waits on: the host tells what serves the requests when it wrote or ended
    (``src/studio.mts``), which takes what there is (``take``), and stops one that writes nothing for ``quiet`` seconds;
    its error output goes to this process's own as it comes, however it ends."""

    def __init__(self, argv: Sequence[str], *, env: dict[str, str] | None = None, cwd: Any = None, quiet: float | None = None) -> None:
        self.id = _call("session_start", {"argv": list(argv), "env": env, "cwd": None if cwd is None else _text(cwd), "quiet": quiet})
        self._open = True

    def take(self) -> dict[str, Any]:
        """What it wrote that is not yet taken, now: {lines, ended, status, failed}: its whole lines, whether it ended,
        and then its exit status (None: stopped by a signal) and why it could not run on (``failed``, None when it
        could)."""
        return _call("session_take", {"id": self.id})

    async def write(self, data: bytes, timeout: float | None) -> None:
        await _awaited("session_write", {"id": self.id, "timeout": timeout}, data)

    async def readline(self, timeout: float | None) -> bytes:
        """Its next line, newline included; what is left without one once its output closed; b"" when nothing is."""
        return await _awaited("session_line", {"id": self.id, "timeout": timeout})

    async def read(self, size: int, timeout: float | None) -> bytes:
        """Its next ``size`` bytes, fewer only when its output closed first."""
        return await _awaited("session_read", {"id": self.id, "size": size, "timeout": timeout})

    async def close(self, timeout: float | None) -> tuple[int | None, str]:
        told = await _awaited("session_close", {"id": self.id, "timeout": timeout})
        self._open = False
        return told["status"], told["stderr"]

    def kill(self) -> None:
        if self._open:
            self._open = False
            _call("session_kill", {"id": self.id})


async def download(url: str, folder: Any, name: str, limit: int) -> dict[str, Any]:
    """``url`` received into a new temporary file of its own in ``folder`` (named after ``name``, hidden, owner-only),
    up to ``limit`` bytes, written to the disk: {staged, size, sha256}, or {staged, size, over: true} when it sent more;
    the caller puts the file in place or removes it. NetworkError when the network did not give it, OSError when it
    could not be written; no temporary file is left then."""
    return await _awaited("download", {"url": url, "folder": _text(folder), "name": name, "limit": limit})


def serve(kind: str, settings: dict[str, Any]) -> None:
    """What the command leaves running once it returns, for the host to serve: the MCP server on stdio (``mcp``:
    ``bandroom.server``) or the studio on this computer's own address (``studio``: ``bandroom.studio.server``), each
    request handed to Bandroom's Python, until it is stopped. ``settings``: how (its name, port, ...)."""
    _call("serve", {"kind": kind, "settings": settings})


def engine_read(reader: str, job: dict[str, Any], data: bytes | None = None) -> Any:
    """One job of the reader of resources/ the host runs in its own process: ``resources`` (``engine/resources.mjs``
    observe), ``soundfonts`` (its walk of resources/ for soundfonts) or ``voice`` (what one voicebank's type is taken
    from): what it gave, as JSON."""
    return _call(reader, {"job": job}, data)


# --- SQLite ---------------------------------------------------------------------------------------------------------


class Row:
    """A row as its statement gave it: each value by its column's name or place."""

    __slots__ = ("_values",)

    def __init__(self, values: dict[str, Any]) -> None:
        self._values = values

    def __getitem__(self, key: int | str) -> Any:
        if isinstance(key, int):
            return list(self._values.values())[key]
        return self._values[key]

    def keys(self) -> list[str]:
        return list(self._values)


class Rows(list):
    """The rows a statement gave."""

    def fetchone(self) -> Row | None:
        """The first row, None when there is none."""
        return self[0] if self else None


class Db:
    """An SQLite database the host holds open (Node's own SQLite), in autocommit mode: a caller begins and ends its own
    transactions. Values read are whole numbers, text and nulls; a BLOB is read only by the work's store."""

    def __init__(self, handle: int, path: str) -> None:
        self.handle = handle
        self.path = path
        self._open = True

    @classmethod
    def open(cls, path: Any, *, readonly: bool = False) -> Db:
        """The database at ``path``: one there is opened as it is; without ``readonly`` one that is not there is made."""
        return cls(_call("db_open", {"path": _text(path), "readonly": readonly}), _text(path))

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Rows:
        """One statement: the rows it gives (none for a statement that gives none)."""
        return Rows(Row(row) for row in _call("db_rows", {"handle": self.handle, "sql": sql, "params": list(params)}))

    def run(self, sql: str, params: Sequence[Any] = ()) -> tuple[int, int]:
        """One statement that changes the database: how many rows it changed, and the last row id it gave."""
        done = _call("db_run", {"handle": self.handle, "sql": sql, "params": list(params)})
        return done["changes"], done["last"]

    def script(self, sql: str) -> None:
        """Statements, one after another, without values."""
        _call("db_script", {"handle": self.handle, "sql": sql})

    def work(self, job: dict[str, Any], data: bytes | None = None) -> Any:
        """One action of the work's own store on this database (``engine/work.mjs``): what it told, or (JSON, bytes)."""
        return _call("work", {"handle": self.handle, "job": job}, data)

    def close(self) -> None:
        if self._open:
            self._open = False
            _call("db_close", {"handle": self.handle})

    def __enter__(self) -> Db:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


# --- the project's gate ---------------------------------------------------------------------------------------------


@contextmanager
def gate(path: Any, *, timeout: float = GATE_SECONDS) -> Iterator[None]:
    """The project's gate (``path``: its gate database) held while inside: one Bandroom process at a time acts on the
    project's work and the files kept beside it. Entered again inside, by this process, it is held already."""
    _call("gate_enter", {"path": _text(path), "timeout": timeout})
    try:
        yield
    finally:
        _call("gate_exit")
