"""Checks on what a tool call names, before the tool reads its values."""

from __future__ import annotations

import difflib
from collections.abc import Iterable
from typing import Any

from bandroom.errors import BandroomError


def supplied(given: dict[str, Any]) -> dict[str, Any]:
    """The arguments a call gave, in their order: those that are not None. A None inside a value (a setting taken back
    to its default) is that value's own and stays."""
    return {name: value for name, value in given.items() if value is not None}


def unknown_names(given: Iterable[str], known: Iterable[str]) -> list[str]:
    """The names given that are not among ``known``, in sorted order."""
    return sorted(set(given) - set(known))


def refuse_unknown(given: Iterable[str], known: Iterable[str], code: str, what: str, *, where: str | None = None, hint: str | None = None, takes: str = "") -> None:
    """Refuse fields or settings that are not known: "Unknown <what>: [names]", then ``takes`` when given."""
    unknown = unknown_names(given, known)
    if unknown:
        raise BandroomError(code, f"Unknown {what}: {unknown}{takes}", where=where, hint=hint)


def check_argument_names(tool: str, given: Iterable[str], accepted: Iterable[str], *, where: str = "") -> None:
    """Refuse a call that names an argument the tool does not take (UNKNOWN_ARGUMENT).

    Without this, a misspelled argument would be dropped and the call would run
    as if it had not been given.
    """
    known = sorted(accepted)
    unknown = unknown_names(given, known)
    if not unknown:
        return
    close = {name: difflib.get_close_matches(name, known, n=1) for name in unknown}
    guesses = [f"'{name}' -> '{match[0]}'" for name, match in close.items() if match]
    takes = ", ".join(known) if known else "no arguments"
    raise BandroomError(
        "UNKNOWN_ARGUMENT",
        f"{tool} does not take {', '.join(repr(name) for name in unknown)}",
        where=f"{where}.{unknown[0]}" if where else unknown[0],
        hint=f"{tool} takes: {takes}." + (f" Did you mean {', '.join(guesses)}?" if guesses else ""),
    )
