"""Checks on what a tool call names, before the tool reads its values."""

from __future__ import annotations

import difflib
from collections.abc import Iterable

from bandroom.errors import BandroomError


def check_argument_names(tool: str, given: Iterable[str], accepted: Iterable[str], *, where: str = "") -> None:
    """Refuse a call that names an argument the tool does not take (UNKNOWN_ARGUMENT).

    Without this, a misspelled argument would be dropped and the call would run
    as if it had not been given.
    """
    known = sorted(accepted)
    unknown = sorted(set(given) - set(known))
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
