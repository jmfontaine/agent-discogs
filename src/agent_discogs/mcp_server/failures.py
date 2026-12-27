"""The words an MCP client reads about a failure.

`describe()` is to the server what `error_view` is to the CLI: it turns the facts of a
`Failure` into a message and advice, here for an agent that can call tools but runs no
command. Neither quotes the failing side, whose words may name a local path or the
user's network, or be anything at all: those go to the log on stderr."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agent_discogs import sanitize
from agent_discogs.mcp_server.contract import Fault
from agent_discogs.refs import LOOKUPS, TYPE_TO_PREFIX

if TYPE_CHECKING:
    from agent_discogs.errors import Failure
    from agent_discogs.refs import RefProblem

_LOG = logging.getLogger(__name__)

_AGAIN = {
    True: "Call again in a moment.",
    False: "The same call will fail again.",
    None: "Call again once: whether that helps is not known.",
}
_REPORT = (
    "Tell the user, who can report it at "
    "https://github.com/jmfontaine/agent-discogs/issues. The report is public, so it "
    "must say what was called without quoting this server's log."
)
_NEVER_ASK = "Never ask for a credential in the conversation."
_MARKS = ("ownership_marks", "wanted_marks")
_USE_A_USER = (
    "Only the user can fix this: set DISCOGS_TOKEN (a token from "
    "discogs.com/settings/developers) where the MCP client configures this server and "
    "restart it."
)
_FIX_ACCESS = (
    "Only the user can fix this: set DISCOGS_TOKEN (a token from "
    "discogs.com/settings/developers) where the MCP client configures this server and "
    "restart it, or on macOS run 'agent-discogs auth login' in a terminal. "
    f"{_NEVER_ASK}"
)


def _rejected(failure: Failure) -> tuple[str, str]:
    """A 401: the credentials in use, which are the ones to correct."""
    kind = failure.entity.kind if failure.entity is not None else None
    if failure.auth_mode == "none":
        return "This server has no Discogs credentials.", _FIX_ACCESS
    if failure.reason == "no_user":
        without = (
            " Without `owned` and `wanted` the call needs no user."
            if failure.feature in _MARKS
            else ""
        )
        return (
            (
                "The call reads the user's own data, and this server's credentials "
                "name an application, not a user. Nothing was sent."
            ),
            f"{_USE_A_USER} {_NEVER_ASK}{without}",
        )
    if failure.auth_mode == "consumer" and kind == "price":
        return (
            (
                "Price suggestions need the credentials of a user, and this server's "
                "name an application."
            ),
            (
                f"{_USE_A_USER} `get_market_stats` gives the lowest price asked "
                f"without a user. {_NEVER_ASK}"
            ),
        )
    if failure.stored_token:
        return (
            "Discogs rejected the token stored in the macOS Keychain.",
            (
                "Only the user can fix this: store a new one with 'agent-discogs auth "
                f"login' in a terminal. {_NEVER_ASK}"
            ),
        )
    return (
        "Discogs rejected the credentials in this server's environment.",
        (
            "Only the user can fix this: correct or remove the DISCOGS_* variables "
            f"this server starts with, and restart it. {_NEVER_ASK}"
        ),
    )


def _cache_error(failure: Failure) -> tuple[str, str]:
    fix = (
        "set XDG_CACHE_HOME to an absolute path where the MCP client configures this "
        "server, and restart it."
        if failure.reason == "no_location"
        else "'agent-discogs status' prints where the cache is, and this server's log "
        "says what is wrong with it."
    )
    meanwhile = (
        ' Until then, `cache` set to "fresh" reads without it.'
        if failure.cache_optional
        else ""
    )
    return (
        "The local cache of Discogs answers cannot be used.",
        f"Only the user can fix this: {fix}{meanwhile}",
    )


def _rate_limited(failure: Failure) -> tuple[str, str]:
    if failure.auth_mode == "none":
        return "Discogs refuses requests without credentials.", _FIX_ACCESS
    wait = (
        "Wait a minute"
        if failure.retry_after is None
        else f"Wait {failure.retry_after} seconds"
    )
    return "Discogs' rate limit is spent.", f"{wait}, then call again for what failed."


def _wording(failure: Failure) -> tuple[str, str]:
    """The message and the advice for `failure`."""
    kind = failure.entity.kind if failure.entity is not None else None
    ref = failure.entity.ref if failure.entity is not None else None
    what = ref or "the lookup"
    match failure.code:
        case "api_error":
            return (
                f"Discogs answered {what} with status {failure.status}.",
                _AGAIN[failure.retryable],
            )
        case "auth_required":
            return _rejected(failure)
        case "bad_response":
            return (
                f"Discogs sent an answer for {what} that cannot be read.",
                _AGAIN[True] if failure.retryable else _REPORT,
            )
        case "cache_error":
            return _cache_error(failure)
        case "cache_miss":
            return (
                (
                    f"The cache cannot answer for {what}: it has nothing, or nothing "
                    "as recent as `max_age_seconds` asks. Discogs was not asked."
                ),
                'Call again without `cache` set to "cached" to ask Discogs.',
            )
        case "connection_error":
            return (
                "Discogs could not be reached.",
                _AGAIN[True]
                if failure.retryable
                else "Ask the user to check the network and proxy settings.",
            )
        case "forbidden":
            return (
                f"Discogs does not let these credentials read {what}.",
                _AGAIN[False],
            )
        case "keychain_error":
            return (
                "The Discogs token in the macOS Keychain could not be read.",
                "Ask the user to unlock the login keychain, then call again.",
            )
        case "not_found" if kind == "versions":
            # The 404 may be of any of the requests behind one list of versions.
            return (
                (
                    f"Discogs did not find {what}, its versions or the Marketplace "
                    "numbers of one of them."
                ),
                (
                    "Check the ref. If the call has `market`, call again without "
                    "`market`, `currency` and `max_requests`."
                ),
            )
        case "not_found":
            return (
                f"Discogs has no {what}.",
                (
                    "Check the ref. Discogs may have deleted the entry or merged it "
                    "into another one."
                ),
            )
        case "rate_limited":
            return _rate_limited(failure)
        case "seller_settings_required":
            return (
                (
                    "Discogs gives price suggestions only to a user who filled in "
                    "their seller settings, and this one did not."
                ),
                (
                    "Only the user can fix this, at discogs.com/settings/seller. "
                    "`get_market_stats` works without them."
                ),
            )
        case "invalid_argument" if failure.ref_problem is not None:
            return _wrong_ref(failure.ref_problem)
        case "invalid_argument" if failure.reason == "no_master":
            return (
                (
                    f"{what} is a release that Discogs links to no master, so it has "
                    "no list of versions."
                ),
                "The ref is right: `get_details` reads the release itself.",
            )
    return "The lookup failed for a reason this server does not know.", _REPORT


def _wrong_ref(problem: RefProblem) -> tuple[str, str]:
    accepted = LOOKUPS[problem.lookup]
    refs = " or ".join(f"{kind} refs (@{TYPE_TO_PREFIX[kind]}...)" for kind in accepted)
    return (
        f"{problem.ref} is another kind of ref: this lookup takes {refs}.",
        f"Nothing was sent for it. Pass {refs}.",
    )


def describe(failure: Failure) -> Fault:
    """`failure` as a client reads it, without a path, an exception or a credential.
    What the failing side said is logged; `errors.classify()` hid the credentials. For a
    ref the lookup does not take or a miss of the cache, the answer already says it
    all."""
    told = failure.code == "cache_miss" or failure.reason in ("wrong_ref", "no_master")
    if failure.detail and not told:
        where = "" if failure.path is None else f" ({failure.path})"
        _LOG.warning("%s: %s", failure.code, sanitize.line(failure.detail + where))
    message, advice = _wording(failure)
    return Fault(
        code=failure.code,
        message=message,
        advice=advice,
        retryable=failure.retryable,
        retry_after=failure.retry_after,
    )
