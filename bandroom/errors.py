"""The single error type every layer raises.

Every error carries a machine-readable ``code``, a human ``message``, an
optional ``where`` (which field, clip or bar is at fault) and a ``hint`` that
tells an AI caller the next action that fixes it.
"""

from __future__ import annotations

from typing import Any


class BandroomError(Exception):
    def __init__(self, code: str, message: str, *, where: str | None = None, hint: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.where = where
        self.hint = hint

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "where": self.where, "hint": self.hint}

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def require(cond: bool, code: str, message: str, *, where: str | None = None, hint: str | None = None) -> None:
    """Raise a BandroomError with these fields unless ``cond`` holds."""
    if not cond:
        raise BandroomError(code, message, where=where, hint=hint)
