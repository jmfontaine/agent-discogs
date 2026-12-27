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
    from agent_discogs.account import UserFeature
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
_FIX_ACCESS = (
    "Only the user can fix this: set DISCOGS_TOKEN (a token from "
    "discogs.com/settings/developers) where the MCP client configures this server and "
    "restart it, or on macOS run 'agent-discogs auth login' in a terminal. "
    f"{_NEVER_ASK}"
)


# The arguments that read the user's own data.
_USER_FEATURES: dict[UserFeature, str] = {
    "ownership_marks": "`owned`",
    "wanted_marks": "`wanted`",
}


def _no_user(failure: Failure, feature: UserFeature) -> tuple[str, str]:
    """Credentials that name no user, for what reads the user's own data."""
    reader = _USER_FEATURES.get(feature, "This lookup")
    reads = f"{reader} reads the user's own Discogs account, but"
    if failure.auth_mode == "none":
        return f"{reads} this server has no Discogs credentials.", _FIX_ACCESS
    return (
        f"{reads} a consumer key and secret name an app, not a user.",
        (
            "Only the user can fix this: replace them with DISCOGS_TOKEN (a token from "
            "discogs.com/settings/developers) where the MCP client configures this "
            f"server, and restart it. {_NEVER_ASK}"
        ),
    )


def _rejected(failure: Failure) -> tuple[str, str]:
    """A 401: the credentials in use, which are the ones to correct."""
    if failure.auth_mode == "none":
        return "This server has no Discogs credentials.", _FIX_ACCESS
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
    """The message and the advice for `failure`. A lookup by ref can take a request for
    something else, such as the master of a release: no message says that the failed one
    was for the ref itself."""
    ref = failure.entity.ref if failure.entity is not None else None
    what = ref or "the lookup"
    match failure.code:
        case "api_error":
            return (
                f"Discogs answered a request for {what} with status {failure.status}.",
                _AGAIN[failure.retryable],
            )
        case "auth_required" if failure.feature is not None:
            return _no_user(failure, failure.feature)
        case "auth_required":
            return _rejected(failure)
        case "bad_response" if failure.reason == "date_order":
            return (
                (
                    "Discogs did not send the releases in the order they were added, "
                    "so those added since a day cannot be told."
                ),
                (
                    'Call again with `cache` set to "fresh" and no `max_age_seconds`, '
                    "since cached answers can be out of order too. If a fresh call "
                    "fails, use `sort` without `added_since`."
                ),
            )
        case "bad_response":
            return (
                f"An answer Discogs sent to a request for {what} cannot be read.",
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
                f"Discogs does not let these credentials make a request for {what}.",
                _AGAIN[False],
            )
        case "keychain_error":
            return (
                "The Discogs token in the macOS Keychain could not be read.",
                "Ask the user to unlock the login keychain, then call again.",
            )
        case "not_found" if ref is None:
            return (
                "Discogs did not find what this call asked for.",
                "Check the arguments. A `page` past the last one is not found either.",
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
        case "invalid_argument" if failure.ref_problem is not None:
            return _wrong_ref(failure.ref_problem)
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
    ref of the wrong kind or a miss of the cache, the answer already says it all."""
    told = failure.ref_problem is not None or failure.code == "cache_miss"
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
