"""SDK exceptions → recovery-oriented errors, as text or a JSON envelope."""

from __future__ import annotations

import json
import math
import sys
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, NoReturn
from urllib.parse import urlsplit

import pydantic
from discogs_sdk import (
    AuthenticationError,
    CacheError,
    CacheMissError,
    DiscogsAPIError,
    DiscogsConnectionError,
    DiscogsError,
    ForbiddenError,
    NotFoundError,
    RateLimitError,
)

from agent_discogs import keychain, sanitize, style
from agent_discogs.account import (
    CURRENCY_FIELD,
    UnknownFormatError,
    UserRequiredError,
)
from agent_discogs.client import NoCacheLocationError
from agent_discogs.collection import CollectionChangedError
from agent_discogs.inventory import UnknownSellerError
from agent_discogs.json_output import dumps

if TYPE_CHECKING:
    from discogs_sdk import AuthMode, RateLimit

    from agent_discogs.client import Credentials, Invocation


# In the `--json` help of every command that sends requests.
JSON_ERROR_HELP = (
    "a failure is an error object, whose retryable says whether repeating the "
    "request may help (absent: unknown)"
)


@dataclass(frozen=True)
class ErrorInfo:
    """A classified failure: a stable `code` for agents to branch on, a
    human message, and the recovery hint that the text output prints.
    `retryable` says whether sending the failed request again, unchanged, may
    help after `retry_after`; None when that is unknown, as for every error
    raised before a request."""

    code: str
    message: str
    hint: str | None = None
    retryable: bool | None = None
    retry_after: int | None = None
    status: int | None = None
    limit: int | None = None
    remaining: int | None = None
    path: str | None = None  # the cache database, for `cache_error`


def _api_message(exc: Exception) -> str:
    """Pull the Discogs-supplied message out of an API error's response body.

    The SDK types `response_body` as `dict | str` and means it: JSON error
    payloads arrive as a dict, while its HTTP-error boundary passes
    `response.text` verbatim for anything that is not a JSON object — gateway
    HTML, plain text, or an empty body.
    """
    body = getattr(exc, "response_body", None)
    if isinstance(body, str):
        return body
    message = body.get("message") if isinstance(body, dict) else None
    return message if isinstance(message, str) else ""


def _is_bad_response(exc: Exception) -> bool:
    """A 2xx response the SDK could not read: a body that is not JSON (or not
    text at all), JSON its models reject, or a malformed page envelope, which
    the SDK reports as a bare `DiscogsError`. Its subclasses mean other things."""
    return type(exc) is DiscogsError or isinstance(
        exc, (json.JSONDecodeError, UnicodeDecodeError, pydantic.ValidationError)
    )


def _is_date_order(exc: Exception) -> bool:
    """The failed order check of `search --added-since`. Its responses parsed,
    so they are cached, unlike the other bad responses, and a rerun may read
    them again. The SDK raises both kinds as a bare `DiscogsError`, so only
    the message tells them apart, by its start: the end can quote Discogs."""
    return str(exc).startswith("Search results are not sorted by date_added")


# The 4xx statuses a server may answer for a moment only, so whether a retry
# helps is unknown: timeout, conflict, locked, too early.
_AMBIGUOUS_STATUSES = frozenset({408, 409, 423, 425})
_CLIENT_ERROR = 4
_SERVER_ERROR = 5


def _retryable_status(status: int) -> bool | None:
    """`ErrorInfo.retryable` for an API error no other branch explains."""
    kind = status // 100
    if kind == _SERVER_ERROR:
        return True
    if kind == _CLIENT_ERROR and status not in _AMBIGUOUS_STATUSES:
        return False
    return None


def _bad_response_detail(exc: Exception) -> str:
    """What was wrong with the response. A validation error names its first
    failing field, never the value Discogs sent, and counts the rest."""
    if not isinstance(exc, pydantic.ValidationError):
        return str(exc)
    first, *rest = exc.errors(include_url=False, include_input=False)
    where = ".".join([exc.title, *map(str, first["loc"])])
    more = f" (and {len(rest)} more)" if rest else ""
    return f"{where}: {first['msg']}{more}"


def _describe(exc: BaseException) -> str:
    """`Class: message`, with the module for a class outside builtins
    (`sqlite3.OperationalError: ...`), so the kind of failure survives."""
    cls = type(exc)
    name = (
        cls.__qualname__
        if cls.__module__ == "builtins"
        else f"{cls.__module__}.{cls.__qualname__}"
    )
    text = str(exc)
    return f"{name}: {text}" if text else name


def _cache_error(exc: CacheError) -> ErrorInfo:
    """A cache the SDK could not create, vet, open or purge. The CLI deletes
    nothing: the hint tells the user what to fix, or which file to remove by
    hand."""
    cause = exc.__cause__
    reason = _describe(cause) if cause is not None else str(exc)
    action = f"could not {exc.operation}: " if exc.operation else ""
    if isinstance(exc, NoCacheLocationError):
        hint = (
            "Set XDG_CACHE_HOME to an absolute path "
            "(export XDG_CACHE_HOME=/path/to/cache)."
        )
        if exc.fresh_helps:
            hint += " --fresh skips the cache."
        return ErrorInfo("cache_error", f"Cache error: {action}{reason}", hint)
    if exc.path is None:
        return ErrorInfo(
            "cache_error",
            f"Cache error: {action}{reason}",
            "Check the cache's permissions and ownership. --fresh skips the cache.",
        )
    path = exc.path
    sidecars = f"any {path.name}-wal or {path.name}-shm beside it"
    if exc.operation == "clear the cache":
        # The purge ran on an open database: it is locked, read-only or damaged,
        # and --fresh would not purge anything.
        return ErrorInfo(
            "cache_error",
            f"Cache error at {path}: {action}{reason}",
            "Retry once no other process is using the cache. If it keeps "
            f"failing, fix the permissions of {path.parent} and the files in it, "
            f"or delete {path} and {sidecars} by hand.",
            path=str(path),
        )
    if exc.operation == "create the cache directory":
        # Nothing exists yet to delete: the path leading to it is the problem.
        hint = (
            f"Make {path.parent} a directory you own and can write to: fix the "
            "permissions or ownership on the way to it, or point XDG_CACHE_HOME "
            "elsewhere."
        )
    else:
        # Vetting covers cache.db and its -wal/-shm files; any of them can be
        # the one refused, and the cause names which.
        hint = (
            f"Fix the permissions or ownership of {path.parent} and the files in "
            f"it, or delete {path} and {sidecars} by hand."
        )
    return ErrorInfo(
        "cache_error",
        f"Cache error at {path}: {action}{reason}",
        f"{hint} --fresh skips the cache.",
        path=str(path),
    )


_SEE_STATUS = "agent-discogs status shows the credentials in use."
_EXPORT = "export DISCOGS_TOKEN=<token> (discogs.com/settings/developers)"


def _token_advice(phrase: str) -> str:
    """How to give the CLI a token: `auth login` where the Keychain exists,
    else `phrase` and the export."""
    if keychain.available():
        return (
            "Store a token: agent-discogs auth login, in your own terminal, "
            f"or {_EXPORT}"
        )
    return f"{phrase}: {_EXPORT}"


# What a 401 says about each mode the SDK can authenticate with: the
# credentials it sent, and what to check about them.
_REJECTED: dict[AuthMode, tuple[str, str]] = {
    "token": (
        "DISCOGS_TOKEN",
        "Check the token, or generate a new one at discogs.com/settings/developers.",
    ),
    "consumer": (
        "the consumer key/secret (DISCOGS_CONSUMER_KEY, DISCOGS_CONSUMER_SECRET)",
        (
            "Check both at discogs.com/settings/developers. They identify an app, "
            "not a user: price suggestions need DISCOGS_TOKEN or OAuth."
        ),
    ),
    "oauth": (
        (
            "OAuth (DISCOGS_CONSUMER_KEY, DISCOGS_CONSUMER_SECRET, "
            "DISCOGS_ACCESS_TOKEN, DISCOGS_ACCESS_TOKEN_SECRET)"
        ),
        "Check all four; the access token may have been revoked.",
    ),
}


def _auth_failed(found: Credentials) -> ErrorInfo:
    """A 401, explained in terms of the credentials the client sent: `found`,
    the invocation's `credentials()`, the ones `status` reports."""
    if found.stored_token is not None:
        return ErrorInfo(
            "auth_required",
            f"Authentication failed with the token stored in the {keychain.NAME}.",
            "Store a new one with agent-discogs auth login (generate it at "
            f"discogs.com/settings/developers). {_SEE_STATUS}",
            retryable=False,
            status=401,
        )
    if found.mode == "none":
        return ErrorInfo(
            "auth_required",
            "Authentication failed: no credentials are set.",
            f"{_token_advice('Set token')}. {_SEE_STATUS}",
            retryable=False,
            status=401,
        )
    sent, check = _REJECTED[found.mode]
    return ErrorInfo(
        "auth_required",
        f"Authentication failed with {sent}.",
        f"{check} {_SEE_STATUS}",
        retryable=False,
        status=401,
    )


def _rate_budget(rl: RateLimit | None, mode: AuthMode) -> str:
    """The per-minute limit that applies. Without credentials the retry would
    be rejected (401), so the hint says to set a token; with credentials it
    states the limit Discogs reported (or the 60 it allows when it sent none)."""
    if mode == "none":
        return (
            "No credentials are set, and Discogs rejects every request without "
            "them: export DISCOGS_TOKEN=<token>."
        )
    if rl is None:
        return f"Discogs allows 60 req/min for the credentials in use ({mode})."
    return f"Discogs reported {rl.limit} req/min for the credentials in use ({mode})."


def _user_required(exc: UserRequiredError) -> ErrorInfo:
    """A command that reads the user's own data, run with credentials that
    name no user. Caught before any request, so there is no status."""
    sent = (
        "no credentials are set"
        if exc.mode == "none"
        else "a consumer key/secret identifies an app, not a user"
    )
    return ErrorInfo(
        "auth_required",
        f"{exc.feature} reads your own Discogs account, but {sent}.",
        f"{_token_advice('Set a token')}, or use OAuth (DISCOGS_CONSUMER_KEY, "
        "DISCOGS_CONSUMER_SECRET, DISCOGS_ACCESS_TOKEN, "
        f"DISCOGS_ACCESS_TOKEN_SECRET). {_SEE_STATUS}",
    )


# Search finds no lists, so a missing list (`get list 123`, context
# "List 123") points at where list ids come from instead.
_LIST_NOT_FOUND = (
    "get lists shows your own list ids; another user's private list cannot be read."
)

# Nor sellers, so a seller's inventory that Discogs does not find (`get
# inventory nobody`, context "Inventory nobody") points at the username.
_SELLER_NOT_FOUND = (
    "Check the username on the seller's Discogs page, "
    "discogs.com/user/<username>: search finds no sellers."
)


def classify(
    invocation: Invocation, exc: Exception, context: str | None = None
) -> ErrorInfo:
    """Map an exception to an ErrorInfo. `context` names the thing that
    failed, e.g. "Release @r847868", and is used in not-found messages. The
    advice for a 401 and a 429 follows the `invocation`'s credentials, and its
    trace records the 429.

    The order matters: `bad_response` (a 2xx the SDK cannot read, most of
    whose causes are `ValueError`s) is decided before the `ValueError` ->
    `invalid_argument` branch. An API error's body and a connection error's
    cause enter a message only through `sanitize.summary()`; an
    `invalid_argument` from a `ValueError` may quote Discogs text (a folder
    name from `collection.folder_id()`, a release title from `get versions`),
    which `format_error()` (`sanitize.line()`) and `json_output.dumps()`
    neutralize. The `CacheMissError` branch
    only builds the error: the footer learns about the miss from the SDK's
    own `source == "miss"` event. agent-discogs has no envelope or schema
    checks of its own, and `src/` never imports `httpx2`."""
    if isinstance(exc, NotFoundError):
        # Discogs overloads 404 for the marketplace endpoints: a release that
        # does not exist and a release whose price data the caller may not read
        # both come back as 404, and only the body tells them apart. Without
        # this branch, `price` tells an agent to go search for a release it
        # just looked up successfully.
        message = _api_message(exc)
        if "seller settings" in message.lower():
            return ErrorInfo(
                "seller_settings_required",
                "Price data requires seller settings. "
                f"Discogs said: {sanitize.summary(message)}",
                "Fill them out at discogs.com/settings/seller, then retry. "
                "Other commands work without them; `get release` shows "
                "num_for_sale/lowest_price.",
                retryable=False,
                status=404,
            )
        return ErrorInfo(
            "not_found",
            f"{context or 'Resource'} not found.",
            _LIST_NOT_FOUND
            if (context or "").startswith("List ")
            else 'Try: agent-discogs search "<title>"',
            retryable=False,
            status=404,
        )

    if isinstance(exc, UnknownSellerError):
        return ErrorInfo(
            "not_found",
            f"{context or 'Seller'} not found.",
            _SELLER_NOT_FOUND,
            retryable=False,
            status=404,
        )

    if isinstance(exc, AuthenticationError):
        return _auth_failed(invocation.credentials())

    if isinstance(exc, ForbiddenError):
        return ErrorInfo(
            "forbidden",
            "Access forbidden. This endpoint may require different permissions.",
            retryable=False,
            status=403,
        )

    if isinstance(exc, RateLimitError):
        # The SDK parses Retry-After (seconds or an HTTP date). Round a fraction
        # up, so the hint never suggests retrying before the server asked; 0 is
        # a real answer, not a missing one.
        invocation.trace.note_rate_limit(exc)
        seconds = exc.retry_after_seconds
        retry_after = None if seconds is None else math.ceil(seconds)
        wait = (
            "Wait a moment and retry."
            if retry_after is None
            else f"Retry in {retry_after}s."
        )
        rl = exc.ratelimit
        mode = invocation.credentials().mode
        message = (
            "Rate limit exceeded."
            if rl is None
            else f"Rate limited: {rl.remaining}/{rl.limit} requests left this minute."
        )
        return ErrorInfo(
            "rate_limited",
            message,
            f"{wait} {_rate_budget(rl, mode)}",
            # Without credentials the retry gets a 401 (`_rate_budget()`).
            retryable=mode != "none",
            retry_after=retry_after,
            status=429,
            limit=None if rl is None else rl.limit,
            remaining=None if rl is None else rl.remaining,
        )

    if isinstance(exc, DiscogsAPIError):
        # str(exc) is "<status>: <message>"; show the status once, and the
        # body-derived message only as a bounded, control-safe summary.
        detail = sanitize.summary(str(exc.args[0])) if exc.args else ""
        status = exc.status_code
        return ErrorInfo(
            "api_error",
            f"API error ({status}): {detail}" if detail else f"API error ({status}).",
            retryable=_retryable_status(status),
            status=status,
        )

    if isinstance(exc, DiscogsConnectionError):
        # The SDK's message is the transport error's; `transient` says whether
        # its own retry policy would try again, so advice needs no httpx2.
        cause = sanitize.hide_header(str(exc.args[0])) if exc.args else ""
        detail = sanitize.summary(cause)
        return ErrorInfo(
            "connection_error",
            f"Connection error: {detail}" if detail else "Connection error.",
            "Check your network and retry."
            if exc.transient
            else "Retrying will not help: check your proxy, protocol, or network "
            "configuration.",
            retryable=exc.transient,
        )

    if isinstance(exc, CacheMissError):
        split = urlsplit(exc.url)
        where = split.path + (f"?{split.query}" if split.query else "")
        return ErrorInfo(
            "cache_miss",
            f"Not cached: {exc.method} {where}",
            "Rerun without --cached to fetch it from the API.",
        )

    if isinstance(exc, CacheError):
        return _cache_error(exc)

    if isinstance(exc, keychain.KeychainError):
        retry = "Unlock the login keychain and retry"
        hint = (
            f"{retry}, or set DISCOGS_TOKEN, which is used instead of the stored token."
            if exc.action == keychain.READ
            else f"{retry}."
        )
        return ErrorInfo(
            "keychain_error",
            f"{keychain.NAME} error: could not {exc.action}: "
            f"{sanitize.summary(exc.detail)}",
            hint,
        )

    if _is_bad_response(exc):
        # Never the caller's input. The SDK stores no response that fails to
        # parse, so a retry asks Discogs again. `--fresh` is for
        # `search --added-since`, whose responses parse and are cached before
        # its order check rejects them: whether a rerun reads them again
        # depends on the cache, so its `retryable` stays unknown.
        detail = sanitize.summary(_bad_response_detail(exc))
        return ErrorInfo(
            "bad_response",
            f"Discogs sent a response that cannot be read: {detail}",
            "Not caused by your arguments. Retry in a moment, or with --fresh "
            "if the same error repeats.",
            retryable=None if _is_date_order(exc) else True,
        )

    if isinstance(exc, UnknownFormatError):
        # A value that parsed as JSON but is written in a way the CLI does not
        # know (the collection value's formatted amounts): the same answer
        # comes back on a retry, so the hint asks for a report instead.
        # `--json --full` shows the amounts unparsed, not the currency code.
        shown = (
            ""
            if exc.field == CURRENCY_FIELD
            else " (get collection --value --json --full prints the amounts as "
            "Discogs sent them)"
        )
        return ErrorInfo(
            "bad_response",
            f"Discogs sent a response that cannot be read: {exc}.",
            "Not caused by your arguments, and retrying will not help: "
            "agent-discogs does not know this format. Please report it at "
            f"https://github.com/jmfontaine/agent-discogs/issues, naming the "
            f"field{shown}.",
            retryable=False,
        )

    if isinstance(exc, UserRequiredError):
        return _user_required(exc)
    if isinstance(exc, CollectionChangedError):
        return ErrorInfo(
            "collection_changed",
            str(exc),
            "Rerun with --fresh to draw from the collection as it is now.",
        )

    # UnicodeError is a ValueError too, but an encoding failure says nothing
    # about the caller's arguments.
    if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError):
        return ErrorInfo("invalid_argument", str(exc))

    return ErrorInfo("unexpected", f"Unexpected error: {_describe(exc)}")


def format_error(
    invocation: Invocation,
    exc: Exception,
    context: str | None = None,
    *,
    color: bool = False,
) -> str:
    """Text rendering: `✗ message`, hint indented on the next line. Both are
    neutralized: a message can quote a ref, a URL, or other outside text.
    `color` paints the `✗` only; the message can quote Discogs text."""
    info = classify(invocation, exc, context)
    mark = style.paint("✗", "error", color=color)
    text = f"{mark} {sanitize.line(info.message)}"
    if info.hint:
        text += f"\n  {sanitize.line(info.hint)}"
    return text


def error_document(
    invocation: Invocation, exc: Exception, context: str | None = None
) -> dict[str, Any]:
    """`{"code": ..., "message": ..., "hint": ...}` with unknown (None) fields
    omitted, so agents can test `error.code` and read `error.retry_after`
    without null checks on every field; a False `retryable` and a 0 stay."""
    info = classify(invocation, exc, context)
    return {k: v for k, v in asdict(info).items() if v is not None}


def format_error_json(
    invocation: Invocation, exc: Exception, context: str | None = None
) -> str:
    """JSON rendering: `{"error": {"code": ..., "message": ..., "hint": ...}}`."""
    return dumps({"error": error_document(invocation, exc, context)})


def fail(
    invocation: Invocation,
    exc: Exception,
    context: str | None = None,
    *,
    json_output: bool,
) -> NoReturn:
    """Report the error the way the caller asked for and exit 1.

    Text goes to stderr; the JSON envelope goes to stdout so a `--json` caller
    always gets one JSON document on stdout, success or failure.
    """
    if json_output:
        print(format_error_json(invocation, exc, context))
    else:
        print(
            format_error(invocation, exc, context, color=style.enabled(sys.stderr)),
            file=sys.stderr,
        )
    sys.exit(1)
