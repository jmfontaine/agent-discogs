"""Storing a Discogs token in the macOS Keychain, and removing it, for `auth
login`, `auth logout` and any other caller.

A token is stored only once Discogs accepted it. A refusal raises a
`StoredTokenError`. Other failures raise an `OperationError` holding only
the classified, redacted failure, never the original request, response or
exception chain. Asking a person for the token belongs to the caller."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal

from discogs_sdk import AuthenticationError, resolve_auth_mode

from agent_discogs import keychain
from agent_discogs.errors import OperationError, classify

if TYPE_CHECKING:
    from discogs_sdk import AuthMode

    from agent_discogs.client import Invocation

TokenProblem = Literal["cache_only", "no_keychain", "empty", "malformed", "rejected"]

_PROBLEMS: dict[TokenProblem, str] = {
    "cache_only": "a token must be checked with Discogs, so not under cache_only",
    "no_keychain": f"this system does not have the {keychain.NAME}",
    "empty": "no token was given",
    "malformed": "a token holds only printable ASCII characters, and no space",
    "rejected": "Discogs rejected this token",
}

_TOKEN = re.compile(r"[!-~]+")  # printable ASCII, no space


class StoredTokenError(ValueError):
    """The token cannot be stored, or removed, for the reason `problem` gives.
    Nothing was stored or removed. The message never quotes the token."""

    def __init__(self, problem: TokenProblem) -> None:
        super().__init__(_PROBLEMS[problem])
        self.problem = problem


def _require_keychain() -> None:
    if not keychain.available():
        raise StoredTokenError("no_keychain")


def check(invocation: Invocation) -> None:
    """Raise `StoredTokenError` when `store()` would refuse any token. Sends
    nothing, so a caller runs it before it asks a person for one.

    `cache_only` is refused first: the check of the token must reach Discogs, and
    its client has no cache, so the scope could not keep its promise to send
    nothing."""
    if invocation.cache_scope == "cache_only":
        raise StoredTokenError("cache_only")
    _require_keychain()


def store(invocation: Invocation, entered: str) -> str:
    """Store the token `entered`, without the whitespace around it, and return
    the username Discogs says it belongs to: one request (`GET
    /oauth/identity`), never answered from the cache. A refusal is a
    `StoredTokenError`, a failed request or write an `OperationError`.
    Neither stores anything."""
    check(invocation)
    token = entered.strip()
    if not token:
        raise StoredTokenError("empty")
    if not _TOKEN.fullmatch(token):
        raise StoredTokenError("malformed")
    try:
        with invocation.token_client(token) as discogs:
            username = discogs.user.identity().username
        keychain.write(token)
    except AuthenticationError:
        error: Exception = StoredTokenError("rejected")
    except Exception as exc:  # noqa: BLE001 - no raw error may carry the token out
        error = OperationError(classify(invocation, exc))
    else:
        return username
    # Even `raise ... from None` would retain the original in __context__.
    raise error


def remove() -> bool:
    """Remove the stored token: whether there was one. It does not revoke it at
    Discogs."""
    _require_keychain()
    return keychain.delete()


def overriding_mode() -> AuthMode | None:
    """The auth mode the environment's `DISCOGS_*` variables select, which wins
    over the stored token; None when they select none."""
    mode = resolve_auth_mode()
    return None if mode == "none" else mode
