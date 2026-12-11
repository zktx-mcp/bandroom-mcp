"""The single error type every layer raises.

Every error carries a machine-readable ``code``, a human ``message``, an
optional ``where`` (which field, clip or bar is at fault) and a ``hint`` that
tells an AI caller the next action that fixes it.
"""

from __future__ import annotations

from typing import Any

from bandroom.jsonutil import is_whole, whole_range


class BandroomError(Exception):
    def __init__(self, code: str, message: str, *, where: str | None = None, hint: str | None = None, affected: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.where = where
        self.hint = hint
        self.affected = affected

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "where": self.where, "hint": self.hint, **({"affected": self.affected} if self.affected is not None else {})}

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class NotPlayedError(BandroomError):
    """Something written for a place its section does not have now: past the section's end, or on a beat or tick its
    bar no longer has. A write refuses it like any error; once stored, it is kept but not played (rule: shortening
    deletes nothing), and plays again when the section has that place again."""


def require_whole(value: Any, low: int, high: int | None, code: str, name: str, *, where: str, hint: str | None = None) -> None:
    """Raise a BandroomError unless ``value`` is a whole number from ``low`` to ``high`` (no top when None), with the
    message every such check gives: "<name> must be a whole number from <low> to <high>, got <value>"."""
    require(is_whole(value, low, high), code, f"{name} must be {whole_range(low, high)}, got {value!r}", where=where, hint=hint)


def require(cond: bool, code: str, message: str, *, where: str | None = None, hint: str | None = None) -> None:
    """Raise a BandroomError with these fields unless ``cond`` holds."""
    if not cond:
        raise BandroomError(code, message, where=where, hint=hint)
