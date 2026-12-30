"""The project's copies of the supplied manuals and the Bandroom section of its guide.

The assistant reads project files through its host. Only installed proposals, their status and paths
are returned here. The last supply and declined offer for each item belong to the whole project.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from bandroom import host
from bandroom.errors import BandroomError, require
from bandroom.jsonutil import sha256_hex
from bandroom.workspace import Workspace, atomic_write_text, gate, put_new, read_json, staged_bytes, write_json

GUIDE_BEGIN = "<!-- bandroom:begin -->"
GUIDE_END = "<!-- bandroom:end -->"
PROJECT = "project"
SKILL = "SKILL.md"


def guide_path(*parts: str) -> PurePosixPath:
    """A file or folder of the guide Bandroom ships, on this computer's disk."""
    return PurePosixPath(host.root()).joinpath("bandroom", "guide", *parts)


def _names() -> list[str]:
    return [PROJECT, *sorted(name for name, kind in host.list_dir(guide_path("skills")) if kind == "dir" and not name.startswith("."))]


@dataclass(frozen=True)
class Manual:
    name: str
    path: PurePosixPath
    supplied: str
    local: str | None
    # Only the guide can have surrounding text. Keep it out of the comparison and the reply.
    before: str = ""
    after: str = ""

    @property
    def matches(self) -> bool:
        return self.local == self.supplied

    @property
    def offer(self) -> str:
        return sha256_hex([self.name, self.supplied, self.local])

    @property
    def supply(self) -> str:
        return sha256_hex(self.supplied)

    def status(self, ws: Workspace, record: dict[str, str]) -> dict[str, str]:
        last = record.get("supplied")
        if self.local is None:
            local = "deleted" if last else "missing"
        elif last is None:
            local = "untracked"
        else:
            local = "unchanged" if sha256_hex(self.local) == last else "edited"
        if self.matches:
            status = "current" if last == self.supply else "matching"
        elif record.get("deferred") == self.supply:
            status = "deferred"
        elif last == self.supply:
            status = "local"
        else:
            status = "available"
        return {"path": str(self.path.relative_to(ws.root)), "local": local, "status": status}

    def install(self) -> None:
        text = self.before + self.supplied + self.after
        if self.local is None and not self.before:  # no file, including a guide with no preceding notes
            host.make_dir(self.path.parent, parents=True)
            put_new(staged_bytes(self.path.parent, self.path.name, text.encode("utf-8")), self.path)
        else:
            atomic_write_text(self.path, text)


def project_guide(ws: Workspace) -> Manual:
    """One marker pair on lines of their own bounds the managed section. Inline mentions stay untouched."""
    path = ws.agent_guide
    section = f"{GUIDE_BEGIN}\n{host.read_text(guide_path('project.md')).strip()}\n{GUIDE_END}"
    found = host.lstat(path)
    if found is None:
        return Manual(PROJECT, path, section, None, after="\n")
    if found.kind != "file":
        raise BandroomError(
            "GUIDE_NOT_A_FILE", f"{path.name} here is " + ("a link to another place" if found.kind == "link" else "not a plain file"),
            where=path.name, hint="Ask the person to check this entry. Bandroom needs a plain file. Retry init only for a new project.",
        )
    try:
        text = host.read_text(path, nofollow=True)
    except (OSError, ValueError) as exc:
        raise _failed(path.name, f"Reading {path.name}", exc) from exc
    lines = text.split("\n")
    begins = [n for n, line in enumerate(lines) if line.rstrip() == GUIDE_BEGIN]
    ends = [n for n, line in enumerate(lines) if line.rstrip() == GUIDE_END]
    if not begins and not ends:
        return Manual(PROJECT, path, section, None, text + "\n" * (1 if text.endswith("\n") else 2), "\n")
    if len(begins) == len(ends) == 1 and begins[0] < ends[0]:
        first, end = begins[0], ends[0] + 1
        before = "\n".join(lines[:first]) + ("\n" if first else "")
        local = "\n".join(lines[first:end])
        return Manual(PROJECT, path, section, local, before, text[len(before) + len(local):])
    raise BandroomError(
        "GUIDE_MARKERS", f"{path.name} does not mark one Bandroom section: {len(begins)} {GUIDE_BEGIN} lines and "
        f"{len(ends)} {GUIDE_END} lines" + (", the end first" if len(begins) == len(ends) == 1 else ""),
        where=path.name, hint=f"Ask the person to leave one {GUIDE_BEGIN} line before one {GUIDE_END} line around the Bandroom section, "
        "or remove both to have the section added at the end. Retry init only for a new project.",
    )


def _inspect(ws: Workspace, name: str) -> Manual:
    """Only installed names reach this point. Reject a link at any level of the project path."""
    if name == PROJECT:
        return project_guide(ws)
    path = ws.system_skills / name / SKILL
    supplied = host.read_text(guide_path("skills", name, SKILL))
    for folder in (ws.system_skills.parent, ws.system_skills, path.parent):
        found = host.lstat(folder)
        if found is None:
            return Manual(name, path, supplied, None)
        require(found.kind == "dir", "MANUAL_FAILED", f"{folder.relative_to(ws.root)} is not a plain folder",
                where=name, hint="Leave the entry intact. Ask the person to check the skills folder.")
    found = host.lstat(path)
    require(found is None or found.kind == "file", "MANUAL_FAILED", f"{path.relative_to(ws.root)} is not a plain file",
            where=name, hint="Leave the entry intact. Ask the person to check the manual.")
    return Manual(name, path, supplied, None if found is None else host.read_text(path, nofollow=True))


def _record(ws: Workspace) -> dict[str, dict[str, str]]:
    found = host.lstat(ws.manuals_path)
    if found is None:
        return {}
    data = read_json(ws.manuals_path) if found.kind == "file" else None
    require(isinstance(data, dict) and all(
        isinstance(row, dict) and row and row.keys() <= {"supplied", "deferred"}
        and all(isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) for value in row.values())
        for row in data.values()
    ), "MANUAL_FAILED", "The project's manual record is not a plain file of manual choices", where="manuals",
        hint="Leave the record intact and tell the person. Continue using the project copies where available.")
    return data


def _failed(where: str, action: str, exc: OSError | ValueError | host.DbError) -> BandroomError:
    logging.getLogger(__name__).error("%s failed for %s", action, where, exc_info=exc)
    if isinstance(exc, OSError):
        reason = exc.strerror or "file system error"
    elif isinstance(exc, host.DbError):
        reason = exc.name or "database error"
    else:
        reason = "invalid UTF-8" if isinstance(exc, UnicodeError) else "invalid JSON"
    return BandroomError("MANUAL_FAILED", f"{action} failed ({reason})", where=where,
                         hint="Tell the person. Check the manual and its status with get_guide before another attempt.")


def supply(ws: Workspace, guide: Manual) -> list[str]:
    """Record the just-written guide and install only absent skills. Failures leave the new song usable."""
    warnings = []
    record = {PROJECT: {"supplied": guide.supply}}
    try:
        for name in _names():
            if name == PROJECT:
                continue
            try:
                item = _inspect(ws, name)
                if item.local is not None:
                    warnings.append(f"{name}: kept the existing project copy")
                    continue
                item.install()
                record[name] = {"supplied": item.supply}
            except BandroomError as exc:
                warnings.append(exc.message)
            except (OSError, ValueError) as exc:
                warnings.append(_failed(name, f"Installing {name}", exc).message)
    except OSError as exc:
        warnings.append(_failed("manuals", "Listing the installed manuals", exc).message)
    try:
        write_json(ws.manuals_path, record)
    except OSError as exc:
        warnings.append(_failed("manuals", "Recording the supplied manuals", exc).message)
    return list(dict.fromkeys(warnings))


def overview(ws: Workspace) -> dict[str, Any]:
    """Manual problems cannot withhold the composing guide or unrelated manuals."""
    items: dict[str, Any] = {}
    try:
        with gate(ws):
            record = _record(ws)
            for name in _names():
                try:
                    items[name] = _inspect(ws, name).status(ws, record.get(name, {}))
                except BandroomError as exc:
                    items[name] = {"error": exc.to_dict()}
                except (OSError, ValueError) as exc:
                    items[name] = {"error": _failed(name, f"Reading {name}", exc).to_dict()}
    except BandroomError as exc:
        if exc.code != "MANUAL_FAILED":
            raise
        return {"manuals_unavailable": exc.to_dict()}
    except (OSError, ValueError, host.DbError) as exc:
        return {"manuals_unavailable": _failed("manuals", "Checking the project's manuals", exc).to_dict()}
    return {"manuals": items}


def manual(ws: Workspace, name: str, *, offer: str | None = None, decision: str | None = None) -> dict[str, Any]:
    """Preview or decide one supply. No decision changes another item, the caller's work or a user skill."""
    action = "Checking the project's manual record"
    try:
        with gate(ws):
            record = _record(ws)
            action = f"Reading {name}"
            require(name in _names(), "BAD_ARGUMENT", "Unknown manual", where="manual", hint="Use a name in get_guide().manuals.")
            item = _inspect(ws, name)
            last = record.get(name, {})
            if decision is None:
                return {"manual": name, **item.status(ws, last), "offer": item.offer, "proposal": item.supplied}
            require(offer == item.offer, "MANUAL_CHANGED", f"The offer does not match {name} now", where="offer",
                    hint="Nothing changed. Compare the current proposal and project copy again before deciding.")
            if decision == "defer":
                require(not item.matches, "BAD_ARGUMENT", "The project already has this text", where="decision")
                record[name] = {**last, "deferred": item.supply}
                action = f"Recording the deferral for {name}"
            else:
                if not item.matches:
                    action = f"Installing {name}"
                    item.install()
                record[name] = {"supplied": item.supply}
                action = f"The project has the supplied text for {name}, but recording its adoption"
            if record[name] != last:
                write_json(ws.manuals_path, record)
            action = f"The choice for {name} was recorded, but releasing the project gate"
            return {"manual": name, "path": str(item.path.relative_to(ws.root)), "decision": decision}
    except (OSError, ValueError, host.DbError) as exc:
        raise _failed(name, action, exc) from exc
