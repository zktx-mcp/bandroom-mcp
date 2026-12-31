"""JSON values: their canonical form, hashing, and telling numbers (whole or not) from true or false.

Hashes must not depend on key order, whitespace or platform, so everything
that is hashed or compared goes through :func:`canonical_json`.
"""

from __future__ import annotations

import base64
import hashlib
import json
from fractions import Fraction
from typing import Any


def base64_text(data: bytes) -> str:
    """Bytes as Base64 text, for a JSON answer."""
    return base64.b64encode(data).decode("ascii")


def tick_value(value: int | Fraction) -> int | str:
    """A score tick in a work or an MCP reply, without loss through JSON numbers."""
    return int(value) if value.denominator == 1 else str(value)


def json_text(
    obj: Any, *, sort_keys: bool = False, compact: bool = False, indent: int | None = None, ensure_ascii: bool = True,
    allow_nan: bool = True, end: str = "", exact: bool = False,
) -> str:
    """A JSON value as text, in the form each reader asks for: keys sorted or as they are, compact (no space after ','
    and ':') or with them, indented or on one line, other than ASCII escaped or kept, NaN and infinity allowed or
    refused, and what follows the value (a line end, for a file). The defaults are JSON's own."""
    separators = (",", ":") if compact else None
    def fraction(value):
        if isinstance(value, Fraction):
            return tick_value(value) if exact else float(value)
        raise TypeError(f"Cannot encode {type(value).__name__}")

    return json.dumps(obj, default=fraction, sort_keys=sort_keys, separators=separators, indent=indent, ensure_ascii=ensure_ascii, allow_nan=allow_nan) + end


def canonical_json(obj: Any) -> str:
    return json_text(obj, sort_keys=True, compact=True, ensure_ascii=False, allow_nan=False, exact=True)


def same_value(obj: Any) -> str:
    """A JSON value as text that is the same for the same value: 1 and 1.0 are one number, as JSON reads them (a client
    may send back either), and key order does not count. A part kept but not played is known by it when it comes back."""
    return canonical_json(_numbers(obj))


def json_number(value: Any) -> Any:
    """A value with a number as JSON reads it: a float with no fraction is that whole number (120.0 is 120); anything
    else (a whole number, a fraction, true or false, text) stays as it is."""
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _numbers(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {key: _numbers(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_numbers(value) for value in obj]
    return json_number(obj)


def sha256_hex(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def is_number(value: Any, low: float | None = None, high: float | None = None, *, integral: bool = False) -> bool:
    """A number, whole or not (JSON's true and false are not; NaN is not), within ``low``-``high`` when they are given.
    ``integral``: one with no fraction, written as 12.0 or 12 (``is_whole`` takes only a whole number written as one)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value != value:
        return False
    return (not integral or float(value).is_integer()) and within(value, low, high)


def within(value: float, low: float | None, high: float | None) -> bool:
    """Whether ``value`` is from ``low`` to ``high``, both included (a bound not given is open): the one inclusive
    comparison of a value with its limits. The number checks here read it, and so does ``layout.among``."""
    return (low is None or value >= low) and (high is None or value <= high)


def whole_range(low: int, high: int | None = None) -> str:
    """How every message names the whole numbers ``is_whole`` takes: "a whole number from 0 to 127"."""
    return f"a whole number from {low}" + ("" if high is None else f" to {high}")


def either(values: tuple[Any, ...]) -> str:
    """How a message or a tool's description names the values to choose one from: "a, b or c"."""
    return f"{', '.join(map(str, values[:-1]))} or {values[-1]}"


def decimal_whole(text: str) -> int | None:
    """The whole number text written in decimal digits alone stands for (``"12"`` is 12), else None: the one reading
    of a number given as text (an instrument's, a reference's version). ``isdecimal`` admits only digits ``int`` reads;
    Python also refuses to read text of more digits than its conversion limit (4300 unless set otherwise), and such text
    is no number either."""
    if not text.isdecimal():
        return None
    try:
        return int(text)
    except ValueError:  # only the length limit: every decimal digit is one int reads
        return None


def is_whole(value: Any, low: int | None = None, high: int | None = None) -> bool:
    """A whole number (JSON's true and false are not), within ``low``-``high`` when they are given."""
    if not isinstance(value, int) or isinstance(value, bool):
        return False
    return within(value, low, high)
