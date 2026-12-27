"""The Discogs user behind the credentials: the check that there is one, who
they are, and their profile's currency. Every command that reads the
user's own data (collection, lists, wantlist) goes through here.

Discogs writes the collection value as formatted strings (`"$250.00"`), so
`amount()` reads the number out of one, and `currency()` names the ISO code
it is in: the CLI never prints a currency symbol, which cannot tell USD from
CAD or AUD."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, get_args

from discogs_sdk import CurrencyCode, RequestBudgetExhaustedError

if TYPE_CHECKING:
    from discogs_sdk import AuthMode

    from agent_discogs.client import Invocation


# What reads the user's own data. The names belong to no interface: whoever
# reports a `UserRequiredError` puts its own words to them.
UserFeature = Literal[
    # Who the user is, and the lists they keep.
    "identity",
    "collection",
    "lists",
    "wantlist",
    # All of them, saved to files.
    "backup",
    # The copies the user has of given releases or masters.
    "owned_copies",
    # Rows of something else, marked or filtered with the user's data.
    "ownership_marks",
    "wanted_marks",
    "wantlist_filter",
]


class UserRequiredError(Exception):
    """`feature` reads the user's own data, and the credentials in use
    (`mode`, `consumer` or `none`) name no user. Raised before any request;
    classified as `auth_required`."""

    def __init__(self, feature: UserFeature, mode: AuthMode) -> None:
        super().__init__(f"{feature} needs a Discogs user ({mode} credentials)")
        self.feature = feature
        self.mode = mode


def require_user(invocation: Invocation, feature: UserFeature) -> None:
    """Raise `UserRequiredError` unless the credentials belong to a user: a
    token or OAuth. Sends nothing, so it runs before any request."""
    mode = invocation.credentials().mode
    if mode not in ("token", "oauth"):
        raise UserRequiredError(feature, mode)


# The lookups that read the user's own data whatever else they are asked.
_USER_LOOKUPS: dict[str, UserFeature] = {
    "backup": "backup",
    "collection": "collection",
    "lists": "lists",
    "owned": "owned_copies",
    "wantlist": "wantlist",
}


def row_marks(*, owned: bool, wanted: bool) -> UserFeature | None:
    """The user's own data rows are marked with, for `connect()`."""
    if owned:
        return "ownership_marks"
    return "wanted_marks" if wanted else None


def connect(
    invocation: Invocation, lookup: str, *, marks: UserFeature | None = None
) -> None:
    """Get ready for `lookup`: build the client, once the credentials name a
    user when the lookup, or what its rows are marked or filtered with
    (`marks`), is the user's own data. Sends nothing; what it raises
    (`UserRequiredError`, a `KeychainError`, a client that cannot be built)
    rejects the operation whole, before its first request."""
    feature = _USER_LOOKUPS.get(lookup, marks)
    if feature is not None:
        require_user(invocation, feature)
    invocation.client()


class UnknownFormatError(Exception):
    """Discogs sent `field` in a shape this CLI cannot read: an amount it
    cannot parse, or a profile without a currency code. Never the caller's
    input, so it is no `ValueError` (`invalid_argument`); `errors.classify()`
    maps it to `bad_response`. The message names the field, never the value."""

    def __init__(self, field: str, problem: str) -> None:
        super().__init__(f"{field} {problem}")
        self.field = field


def username(invocation: Invocation) -> str:
    """The username behind the credentials (`GET /oauth/identity`, cached
    like any request), looked up at most once per invocation. A lookup that
    failed fails every later call the same way, without asking again: with
    several refs, one 429 on it answers for all of them. A client that cannot
    be built and a lookup a spent request budget refused are no such lookups:
    neither was sent, so the next call tries again."""
    if invocation.username is None:
        client = invocation.client()
        try:
            invocation.username = client.user.identity().username
        except RequestBudgetExhaustedError:
            raise
        except Exception as exc:
            invocation.username = exc
            raise
    found = invocation.username
    if isinstance(found, Exception):
        raise found
    return found


@dataclass(frozen=True)
class Identity:
    """The user behind the credentials in use, their auth mode, and whether they
    are the token stored in the Keychain (`stored`) or come from the environment.
    Never the credentials."""

    username: str
    auth_mode: AuthMode
    stored: bool


def identify(invocation: Invocation) -> Identity:
    """Whose account this is: the `username()` lookup, once the credentials name
    a user."""
    require_user(invocation, "identity")
    name = username(invocation)
    found = invocation.credentials()
    return Identity(name, found.mode, stored=found.stored_token is not None)


def user(invocation: Invocation) -> Any:
    """The SDK's handle on the user behind the credentials, for their
    collection, lists and wantlist: the username lookup, nothing more."""
    return invocation.client().users.get(username(invocation))


# The currencies Discogs prices the Marketplace in (`curr_abbr`).
CURRENCIES: tuple[CurrencyCode, ...] = get_args(CurrencyCode)


def check_currency(currency: str | None) -> None:
    """Raise `ValueError`, before any request, for a currency Discogs gives no
    prices in; None is the account's own."""
    if currency is not None and currency not in CURRENCIES:
        raise ValueError(f"unknown currency {currency!r}: use {', '.join(CURRENCIES)}")


def check_price(max_price: float | None, currency: str | None) -> None:
    """Raise `ValueError`, before any request, for a highest price that is no
    amount in a `currency` the caller named: never the account's own, which
    would change what the price means."""
    check_currency(currency)
    if max_price is None:
        return
    if currency is None:
        raise ValueError("a highest price needs its currency")
    if not (math.isfinite(max_price) and max_price >= 0):
        raise ValueError(f"the highest price must be 0 or more ({max_price} given)")


_CURRENCY_CODE = re.compile(r"[A-Z]{3}")
# The field an unreadable currency code is reported under.
CURRENCY_FIELD = "currency_code"


def currency(user: Any) -> str:
    """The ISO code of the user's currency, `curr_abbr` on their profile:
    reading it sends the profile request (`GET /users/{username}`)."""
    code = user.currency_code
    if not isinstance(code, str) or not _CURRENCY_CODE.fullmatch(code):
        raise UnknownFormatError(
            CURRENCY_FIELD, "on the profile is not a currency code (curr_abbr)"
        )
    return code


# Thousands separators: dot, comma, apostrophe (also typographic) and the
# spaces, no-break and narrow no-break included. A dot or comma may be the
# decimal separator.
_SEPARATORS = ".,'\u2019 \u00a0\u202f"
_DIGITS_TO_DIGITS = re.compile(r"[0-9](?:.*[0-9])?", re.DOTALL)
_SEPARATOR = re.compile(f"[{re.escape(_SEPARATORS)}]")
_DIGITS = re.compile(r"[0-9]+")
# Around the number: a sign or accounting parentheses would be dropped with
# the symbol, so a negative amount would read as positive.
_SIGNS = re.compile("[-\u2212()]")
_GROUP = 3
_DECIMALS = 2


def amount(text: str | None, field: str) -> float:
    """The number in a formatted amount: `$250.00` → 250.0, `€1.250,00` →
    1250.0, `1 250,00 kr` → 1250.0, `CHF 1'250.00` → 1250.0, `¥1,250` →
    1250.0.

    What comes before the first digit and after the last is the currency
    symbol, and is dropped. Between them, the decimal separator is the last
    `.` or `,` when one or two digits follow it to the end; every other `.`,
    `,`, `'`, typographic apostrophe (U+2019), space, no-break space (U+00A0)
    or narrow no-break space (U+202F) separates thousands, so it must cut the
    whole part into groups of three after a first group of one to three
    digits that is not 0. Anything else raises `UnknownFormatError` naming
    `field`: a sign or parentheses around the number, a `.` or `,` right
    before its first digit (`.50` is not 50), or more digits than a float
    holds.
    """
    found = _DIGITS_TO_DIGITS.search(text) if isinstance(text, str) else None
    if found is None:
        raise UnknownFormatError(field, "holds no amount")
    unknown = UnknownFormatError(field, "is not an amount in a known format")
    symbol = found.string[: found.start()] + found.string[found.end() :]
    if _SIGNS.search(symbol) or found.string[: found.start()].endswith((".", ",")):
        raise unknown
    number = found.group()
    whole, fraction = number, ""
    point = max(number.rfind("."), number.rfind(","))
    decimals = number[point + 1 :]
    if point >= 0 and _DIGITS.fullmatch(decimals) and len(decimals) <= _DECIMALS:
        whole, fraction = number[:point], decimals
    groups = _SEPARATOR.split(whole)
    if not all(_DIGITS.fullmatch(group) for group in groups) or (
        len(groups) > 1
        and (
            len(groups[0]) > _GROUP
            or groups[0].startswith("0")
            or any(len(g) != _GROUP for g in groups[1:])
        )
    ):
        raise unknown
    value = float("".join(groups) + (f".{fraction}" if fraction else ""))
    if not math.isfinite(value):
        raise unknown
    return value
