"""How a value of an answer compares with the one a goal expects."""

from __future__ import annotations

import json
import re
from typing import Any

UNKNOWN = "unknown"


def parsed(text: str) -> Any:
    """The JSON a model wrote. Any that cannot be read is a `ValueError`, one
    nested too deep included."""
    try:
        return json.loads(text)
    except RecursionError as e:
        raise ValueError("nested too deep") from e


def is_unknown(value: object) -> bool:
    return value is None or str(value).strip().casefold() in ("", UNKNOWN)


def plain(text: object) -> str:
    """`text` without case, spaces or punctuation."""
    return "".join(re.findall(r"\w", str(text).casefold()))


# A release id, as a number, a ref or Discogs's own [r1] or page.
_RELEASE = re.compile(r"(?:\[?@?r?|https://www\.discogs\.com/release/)(\d+)[^\s\d]*")
_AMOUNT = re.compile(r"([A-Z]{3}|€)?\s*(\d+(?:\.\d+)?)\s*([A-Z]{3}|€)?", re.IGNORECASE)


def same(given: object, expected: object, currency: str = "") -> bool:
    """Whether the whole of `given` says `expected`, not a part of it. A
    number can carry `currency`, the euro when it is empty, and no other."""
    text = str(given).strip()
    if isinstance(expected, str) and expected.startswith("@r"):
        release = _RELEASE.fullmatch(text)
        return release is not None and f"@r{release[1]}" == expected
    if isinstance(expected, str):
        return plain(text) == plain(expected)
    if not isinstance(expected, (int, float)):
        raise TypeError(expected)
    amount = _AMOUNT.fullmatch(text)
    if amount is None:
        return False
    named = {mark.upper().replace("€", "EUR") for mark in amount.group(1, 3) if mark}
    return named <= {currency or "EUR"} and abs(float(amount[2]) - expected) < 0.005  # noqa: PLR2004
