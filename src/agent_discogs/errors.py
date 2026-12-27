"""SDK and application exceptions → the facts of a failure.

`classify()` is the one mapping, and a `Failure` says what happened: which
kind of failure (`code`, `reason`), to what (`entity`), and what recovering
from it depends on. It holds no advice, command or flag, since those belong to
whoever reports it: `error_view` for the CLI."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal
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

from agent_discogs import sanitize
from agent_discogs.account import UnknownFormatError, UserRequiredError
from agent_discogs.backup_files import BackupFileError
from agent_discogs.client import NoCacheLocationError
from agent_discogs.collection import CollectionChangedError, FolderNameError
from agent_discogs.inventory import UnknownSellerError
from agent_discogs.keychain import KeychainError
from agent_discogs.pagination import IncompleteReadError
from agent_discogs.refs import NoMasterError, RefError, RefProblem

if TYPE_CHECKING:
    from discogs_sdk import AuthMode

    from agent_discogs.account import UserFeature
    from agent_discogs.client import Invocation

Code = Literal[
    "api_error",
    "auth_required",
    "bad_response",
    "cache_error",
    "cache_miss",
    "collection_changed",
    "connection_error",
    "forbidden",
    "incomplete_read",
    "invalid_argument",
    "keychain_error",
    "not_found",
    "rate_limited",
    "seller_settings_required",
    "unexpected",
    "write_failed",
]

# What tells apart the failures that share a code and need different advice.
Reason = Literal[
    # auth_required: the credentials name no user (nothing was sent). A 401 has
    # no reason, only its `status`.
    "no_user",
    # bad_response: the results of a search by date were out of order, or a
    # value is written in a format this package does not know. Without a reason,
    # the response could not be read at all.
    "date_order",
    "unknown_format",
    # cache_error: there is no place to keep the cache.
    "no_location",
    # invalid_argument: a ref the lookup does not take (`ref_problem`), a
    # release that stands for its master and has none (`title`), or a name that
    # is no folder's of the user, or several folders' (`folders`).
    "wrong_ref",
    "no_master",
    "unknown_folder",
    "ambiguous_folder",
    # not_found: a seller's inventory, by a username Discogs does not know.
    "unknown_seller",
]


@dataclass(frozen=True)
class Entity:
    """What an operation was about: a `kind` (`release`, `list`, `inventory`,
    `search`) and, when it has one, the `ref` that names it, as the caller gave
    it (`@r847868`, a list id, a username)."""

    kind: str
    ref: str | None = None


@dataclass(frozen=True)
class Failure:
    """The facts of one failure.

    `code` is stable, for callers to branch on; `reason` splits the codes that
    cover several causes. `detail` is what the failing side said, in its own
    words: a summary safe to print for text from Discogs, the network or the
    Keychain. An `invalid_argument` or `unexpected` one is the exception's own
    message, which may quote outside text, so neutralize it before printing.

    `retryable` says whether sending the failed request again, unchanged, may
    help after `retry_after` seconds; None when that is unknown, as for every
    error raised before a request.
    """

    code: Code
    reason: Reason | None = None
    entity: Entity | None = None
    detail: str = ""
    retryable: bool | None = None
    retry_after: int | None = None
    status: int | None = None
    # The rate limit a 429 reported, per minute.
    limit: int | None = None
    remaining: int | None = None
    # `auth_required` and `rate_limited`: the credentials in use, and whether
    # they are the token stored in the Keychain. Never the credentials.
    auth_mode: AuthMode | None = None
    stored_token: bool = False
    # `no_user`: what needs one.
    feature: UserFeature | None = None
    # `unknown_format`: the field Discogs sent.
    field: str | None = None
    # `wrong_ref`: what is wrong with the ref.
    ref_problem: RefProblem | None = None
    # `no_master`: the title of the release.
    title: str | None = None
    # `unknown_folder` and `ambiguous_folder`: the user's folders to choose from.
    folders: tuple[str, ...] = ()
    # `cache_error` and `keychain_error`: what could not be done.
    operation: str | None = None
    # `cache_error`: the cache database, and whether the same operation works
    # without the cache: a read not restricted to it, never a purge.
    path: str | None = None
    cache_optional: bool | None = None


class OperationError(Exception):
    """A classified failure without the original exception, which can hold
    the request, its headers and the entire response even after redaction."""

    def __init__(self, failure: Failure) -> None:
        super().__init__(failure.detail or failure.code)
        self.failure = failure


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
    """`Failure.retryable` for an API error no other branch explains."""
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


def _cache_error(
    invocation: Invocation, exc: CacheError, entity: Entity | None
) -> Failure:
    """A cache the SDK could not create, vet, open or purge."""
    cause = exc.__cause__
    return Failure(
        "cache_error",
        reason="no_location" if isinstance(exc, NoCacheLocationError) else None,
        entity=entity,
        detail=invocation.redact(_describe(cause) if cause is not None else str(exc)),
        operation=exc.operation or None,
        path=None if exc.path is None else invocation.redact(str(exc.path)),
        cache_optional=(
            not invocation.manages_cache and invocation.cache_scope != "cache_only"
        ),
    )


def classify(
    invocation: Invocation, exc: Exception, entity: Entity | None = None
) -> Failure:
    """The facts of `exc`, raised by an operation on `entity`. The credentials
    of a 401 and a 429 are the `invocation`'s, and its trace records the 429;
    nothing is printed, and no one exits.

    The order matters: `bad_response` (a 2xx the SDK cannot read, most of
    whose causes are `ValueError`s) is decided before the `ValueError` ->
    `invalid_argument` branch. An API error's body and a connection error's
    cause enter `detail` only through `sanitize.summary()`; an
    `invalid_argument` from a `ValueError` may quote Discogs text (a folder
    name from `collection.folder_id()`, a release title from `get versions`).
    The `CacheMissError` branch only builds the failure: the trace learns about
    the miss from the SDK's own `source == "miss"` event. agent-discogs has no
    envelope or schema checks of its own, and `src/` never imports `httpx2`."""
    if isinstance(exc, OperationError):
        failure = exc.failure
        return failure if entity is None else replace(failure, entity=entity)

    redact = invocation.redact

    def summary(text: str) -> str:
        # A cut inside a credential would leave a recognizable prefix.
        return sanitize.summary(redact(text))

    if isinstance(exc, NotFoundError):
        # Discogs overloads 404 for the marketplace endpoints: a release that
        # does not exist and a release whose price data the caller may not read
        # both come back as 404, and only the body tells them apart. Without
        # this branch, `price` tells an agent to go search for a release it
        # just looked up successfully.
        message = _api_message(exc)
        if "seller settings" in message.lower():
            return Failure(
                "seller_settings_required",
                entity=entity,
                detail=summary(message),
                retryable=False,
                status=404,
            )
        return Failure("not_found", entity=entity, retryable=False, status=404)

    if isinstance(exc, UnknownSellerError):
        return Failure(
            "not_found",
            reason="unknown_seller",
            entity=entity,
            retryable=False,
            status=404,
        )

    if isinstance(exc, AuthenticationError):
        found = invocation.credentials()
        return Failure(
            "auth_required",
            entity=entity,
            retryable=False,
            status=401,
            auth_mode=found.mode,
            stored_token=found.stored_token is not None,
        )

    if isinstance(exc, ForbiddenError):
        return Failure("forbidden", entity=entity, retryable=False, status=403)

    if isinstance(exc, RateLimitError):
        invocation.trace.note_rate_limit(exc)
        found = invocation.credentials()
        seconds = exc.retry_after_seconds
        rl = exc.ratelimit
        return Failure(
            "rate_limited",
            entity=entity,
            # Discogs rejects a request without credentials (401), so repeating
            # it cannot help.
            retryable=found.mode != "none",
            # The SDK parses Retry-After (seconds or an HTTP date). A fraction
            # is rounded up, so a retry is never suggested before the server
            # asked; 0 is a real answer, not a missing one.
            retry_after=None if seconds is None else math.ceil(seconds),
            status=429,
            limit=None if rl is None else rl.limit,
            remaining=None if rl is None else rl.remaining,
            auth_mode=found.mode,
            stored_token=found.stored_token is not None,
        )

    if isinstance(exc, DiscogsAPIError):
        # The SDK may already have cut the message inside a credential.
        # Recover the full text before redacting, even when whitespace would
        # collapse enough to bring that cut into our shorter summary.
        message = str(exc.args[0]) if exc.args else ""
        if message.endswith("…"):
            message = _api_message(exc) or str(exc.response_body)
        return Failure(
            "api_error",
            entity=entity,
            detail=summary(message),
            retryable=_retryable_status(exc.status_code),
            status=exc.status_code,
        )

    if isinstance(exc, DiscogsConnectionError):
        # The SDK's message is the transport error's; `transient` says whether
        # its own retry policy would try again, so this needs no httpx2.
        cause = redact(str(exc.args[0])) if exc.args else ""
        return Failure(
            "connection_error",
            entity=entity,
            detail=sanitize.summary(sanitize.hide_header(cause)),
            retryable=exc.transient,
        )

    if isinstance(exc, CacheMissError):
        split = urlsplit(exc.url)
        where = split.path + (f"?{split.query}" if split.query else "")
        return Failure(
            "cache_miss", entity=entity, detail=redact(f"{exc.method} {where}")
        )

    if isinstance(exc, CacheError):
        return _cache_error(invocation, exc, entity)

    if isinstance(exc, KeychainError):
        return Failure(
            "keychain_error",
            entity=entity,
            detail=summary(exc.detail),
            operation=exc.action,
        )

    if _is_bad_response(exc):
        # Never the caller's input. The SDK stores no response that fails to
        # parse, so a retry asks Discogs again. The responses of a search by
        # date parse and are cached before the order check rejects them:
        # whether a rerun reads them again depends on the cache, so whether it
        # helps is unknown.
        date_order = _is_date_order(exc)
        return Failure(
            "bad_response",
            reason="date_order" if date_order else None,
            entity=entity,
            detail=summary(_bad_response_detail(exc)),
            retryable=None if date_order else True,
        )

    if isinstance(exc, UnknownFormatError):
        # A value that parsed as JSON but is written in a way this package does
        # not know (the collection value's formatted amounts): the same answer
        # comes back on a retry.
        return Failure(
            "bad_response",
            reason="unknown_format",
            entity=entity,
            detail=redact(str(exc)),
            retryable=False,
            field=exc.field,
        )

    if isinstance(exc, UserRequiredError):
        # Caught before any request, so there is no status.
        return Failure(
            "auth_required",
            reason="no_user",
            entity=entity,
            auth_mode=exc.mode,
            feature=exc.feature,
        )
    if isinstance(exc, CollectionChangedError):
        return Failure("collection_changed", entity=entity, detail=redact(str(exc)))

    if isinstance(exc, IncompleteReadError):
        return Failure("incomplete_read", entity=entity, detail=redact(str(exc)))

    if isinstance(exc, BackupFileError):
        return Failure("write_failed", entity=entity, detail=redact(str(exc)))

    if isinstance(exc, RefError):
        return Failure(
            "invalid_argument",
            reason="wrong_ref",
            entity=entity,
            detail=redact(str(exc)),
            ref_problem=exc.problem,
        )

    if isinstance(exc, NoMasterError):
        return Failure(
            "invalid_argument",
            reason="no_master",
            entity=entity,
            detail=redact(str(exc)),
            title=redact(exc.title),
        )

    if isinstance(exc, FolderNameError):
        return Failure(
            "invalid_argument",
            reason="ambiguous_folder" if exc.ambiguous else "unknown_folder",
            entity=entity,
            detail=redact(str(exc)),
            folders=tuple(map(redact, exc.folders)),
        )

    # UnicodeError is a ValueError too, but an encoding failure says nothing
    # about the caller's arguments.
    if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError):
        return Failure("invalid_argument", entity=entity, detail=redact(str(exc)))

    return Failure("unexpected", entity=entity, detail=redact(_describe(exc)))
