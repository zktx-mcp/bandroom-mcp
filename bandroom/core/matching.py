"""Matching given things one for one with candidates by what they are."""

from __future__ import annotations

from collections import deque
from collections.abc import Hashable, Iterable
from typing import Any


class OneForOne:
    """Candidates by identity, each taken at most once, in the order the caller gives them: what a given thing is
    matched to is the first candidate of its identity not yet taken."""

    def __init__(self, candidates: Iterable[tuple[Hashable, Any]]) -> None:
        self._order: list[Any] = []
        self._by: dict[Hashable, deque[int]] = {}
        for same, found in candidates:
            self._by.setdefault(same, deque()).append(len(self._order))
            self._order.append(found)

    def take(self, same: Hashable) -> tuple[bool, Any]:
        """Whether a candidate of identity ``same`` is left, and the first one, now taken."""
        left = self._by.get(same)
        if not left:
            return False, None
        return True, self._order[left.popleft()]
