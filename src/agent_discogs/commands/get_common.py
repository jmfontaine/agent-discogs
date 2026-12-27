"""What the `get` command and its noun modules share: the currency and
price checks, the flag names of click parameters, the `--fresh` switch and
the `--max-price` spelling."""

from __future__ import annotations

import math
from decimal import Decimal

import click
from discogs_sdk import CurrencyCode

from agent_discogs.account import CURRENCIES


def parse_currency(code: str) -> CurrencyCode | None:
    """The currency `code` names, in any case, or None for an unknown one."""
    return next((c for c in CURRENCIES if c == code.upper()), None)


def price_error(max_price: float | None, code: str | None) -> str | None:
    """What `--max-price`/`--currency` cannot take: an unknown currency, or
    a threshold without one, so it is always in a currency the user named,
    never the account's."""
    if code is not None and parse_currency(code) is None:
        return f"--currency must be one of {', '.join(CURRENCIES)} ({code!r} given)."
    if max_price is not None and code is None:
        return (
            "--max-price needs --currency CODE (e.g. --currency EUR), so the "
            "threshold and the prices shown are in a currency you named."
        )
    if max_price is not None and not (math.isfinite(max_price) and max_price >= 0):
        return f"--max-price must be a number, 0 or more ({max_price} given)."
    return None


def option_flag(name: str) -> str:
    """The flag of the click parameter `name`: `format_` is `--format`."""
    return "--" + name.rstrip("_").replace("_", "-")


def fresh() -> bool:
    """Whether this invocation runs under `--fresh`, which caches nothing, so
    the text header lookup is sent again on every run."""
    return bool(click.get_current_context().find_root().params.get("fresh"))


def max_age() -> str | None:
    """This invocation's `--max-age` as typed, or None."""
    limit = click.get_current_context().find_root().params.get("max_age")
    return None if limit is None else limit.text


def amount(value: float) -> str:
    """`20`, `12.5`, `1000000`, `19.9999999`: a `--max-price` as the header
    shows it and the continuation repeats it. Exact: `repr` round-trips the
    float, and `Decimal` spells it without an exponent."""
    text = format(Decimal(repr(value)), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text
