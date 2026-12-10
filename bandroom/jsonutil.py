"""JSON values: their canonical form, hashing, and telling numbers (whole or not) from true or false.

Hashes must not depend on key order, whitespace or platform, so everything
that is hashed or compared goes through :func:`canonical_json`.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def same_value(obj: Any) -> str:
    """A JSON value as text that is the same for the same value: 1 and 1.0 are one number, as JSON reads them (a client
    may send back either), and key order does not count. A part kept but not played is known by it when it comes back."""
    return canonical_json(_numbers(obj))


def _numbers(obj: Any) -> Any:
    if isinstance(obj, float) and obj.is_integer():
        return int(obj)
    if isinstance(obj, dict):
        return {key: _numbers(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_numbers(value) for value in obj]
    return obj


def sha256_hex(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def is_number(value: Any, low: float | None = None, high: float | None = None) -> bool:
    """A number, whole or not (JSON's true and false are not; NaN is not), within ``low``-``high`` when they are given."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value != value:
        return False
    return (low is None or value >= low) and (high is None or value <= high)


def whole_range(low: int, high: int | None = None) -> str:
    """How every message names the whole numbers ``is_whole`` takes: "a whole number from 0 to 127"."""
    return f"a whole number from {low}" + ("" if high is None else f" to {high}")


def is_whole(value: Any, low: int | None = None, high: int | None = None) -> bool:
    """A whole number (JSON's true and false are not), within ``low``-``high`` when they are given."""
    if not isinstance(value, int) or isinstance(value, bool):
        return False
    return (low is None or value >= low) and (high is None or value <= high)
