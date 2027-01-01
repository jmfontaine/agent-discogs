"""The CLI's report of a failure: its message and recovery hint, as text or a
JSON envelope, and the exit status.

`describe()` words the facts `errors.classify()` found, and is the only place
that turns a failure into advice, commands and flags. It reads a `Failure`,
never an exception."""

from __future__ import annotations

import shlex
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

from agent_discogs import keychain, sanitize, style
from agent_discogs.account import CURRENCY_FIELD
from agent_discogs.errors import classify
from agent_discogs.json_output import dumps
from agent_discogs.refs import LOOKUPS, make_ref

if TYPE_CHECKING:
    from discogs_sdk import AuthMode

    from agent_discogs.account import UserFeature
    from agent_discogs.client import Invocation
    from agent_discogs.errors import Entity, Failure
    from agent_discogs.refs import RefProblem


# In the `--json` help of every command that sends requests.
JSON_ERROR_HELP = (
    "a failure is an error object, whose retryable says whether repeating the "
    "request may help (absent: unknown)"
)


@dataclass(frozen=True)
class ErrorInfo:
    """What the CLI says about a `Failure`: the fields of the JSON `error`
    object, in order. `message` and `hint` are what the text output prints; the
    others are the failure's own."""

    code: str
    message: str
    hint: str | None = None
    retryable: bool | None = None
    retry_after: int | None = None
    status: int | None = None
    limit: int | None = None
    remaining: int | None = None
    path: str | None = None  # the cache database, for `cache_error`


def _named(entity: Entity | None, default: str) -> str:
    """How a not-found message names what is missing: `Release @r847868`."""
    if entity is None:
        return default
    kind = entity.kind.title()
    return kind if entity.ref is None else f"{kind} {entity.ref}"


def _cache_error(failure: Failure) -> tuple[str, str]:
    """A cache the SDK could not create, vet, open or purge. The CLI deletes
    nothing: the hint tells the user what to fix, or which file to remove by
    hand."""
    action = f"could not {failure.operation}: " if failure.operation else ""
    what = f"{action}{failure.detail}"
    if failure.reason == "no_location":
        hint = (
            "Set XDG_CACHE_HOME to an absolute path "
            "(export XDG_CACHE_HOME=/path/to/cache)."
        )
        if failure.cache_optional:
            hint += " --fresh skips the cache."
        return f"Cache error: {what}", hint
    if failure.path is None:
        return (
            f"Cache error: {what}",
            "Check the cache's permissions and ownership. --fresh skips the cache.",
        )
    path = Path(failure.path)
    message = f"Cache error at {path}: {what}"
    sidecars = f"any {path.name}-wal or {path.name}-shm beside it"
    if failure.operation == "clear the cache":
        # The purge ran on an open database: it is locked, read-only or damaged,
        # and --fresh would not purge anything.
        return (
            message,
            (
                "Retry once no other process is using the cache. If it keeps "
                f"failing, fix the permissions of {path.parent} and the files in it, "
                f"or delete {path} and {sidecars} by hand."
            ),
        )
    if failure.operation == "create the cache directory":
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
    return message, f"{hint} --fresh skips the cache."


_SEE_STATUS = "agent-discogs status shows local configuration only."
_CHECK_USER = "Verify the terminal account with agent-discogs --fresh auth whoami."
_LOGIN = "Run agent-discogs auth login in your own terminal."
_OVERRIDE = "Environment credentials override the macOS Keychain."


def _token_advice(*, environment: bool = False) -> str:
    """Fix an environment token at its source, even on a Mac."""
    if keychain.available():
        if environment:
            return f"Update or unset DISCOGS_TOKEN in your shell. {_OVERRIDE}"
        return _LOGIN
    if sys.platform == "win32":
        return "Set $env:DISCOGS_TOKEN in PowerShell."
    return "Export DISCOGS_TOKEN in your shell."


# A 401 with application or OAuth credentials: what was sent and what to check.
_REJECTED: dict[AuthMode, tuple[str, str]] = {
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


# The command or flag that reads the user's own data.
_USER_FEATURES: dict[UserFeature, str] = {
    "identity": "auth whoami",
    "collection": "get collection",
    "lists": "get lists",
    "wantlist": "get wantlist",
    "backup": "backup",
    "owned_copies": "get owned",
    "ownership_marks": "--owned",
    "wanted_marks": "--wanted",
    "wantlist_filter": "--in-wantlist",
}


def _auth_required(failure: Failure) -> tuple[str, str]:
    """Credentials that cannot answer: rejected by Discogs (a 401), explained
    in terms of what was sent, as `status` reports it, or naming no user for a
    command that reads the user's own data."""
    mode = failure.auth_mode
    if failure.feature is not None:  # the `no_user` reason
        reader = _USER_FEATURES[failure.feature]
        sent = (
            "no credentials are set"
            if mode == "none"
            else "a consumer key/secret identifies an app, not a user"
        )
        message = f"{reader} reads your own Discogs account, but {sent}."
        check = f"{_token_advice()} Or use OAuth."
        if mode == "consumer" and keychain.available():
            check += (
                f" {_OVERRIDE} Unset the consumer key and secret to use a stored token."
            )
    elif failure.stored_token:
        message = f"Authentication failed with the token stored in the {keychain.NAME}."
        check = _LOGIN
    elif mode is None or mode == "none":
        message = "Authentication failed: no credentials are set."
        check = _token_advice()
    elif mode == "token":
        message = "Authentication failed with DISCOGS_TOKEN."
        check = _token_advice(environment=True)
    else:
        sent, check = _REJECTED[mode]
        message = f"Authentication failed with {sent}."
        if keychain.available():
            check += f" {_OVERRIDE}"
        if mode == "consumer":
            return message, f"{check} {_SEE_STATUS}"
        return message, f"{check} {_SEE_STATUS} {_CHECK_USER}"
    return message, (
        f"Get a token at discogs.com/settings/developers. {check} "
        f"{_SEE_STATUS} {_CHECK_USER}"
    )


def _rate_limited(failure: Failure) -> tuple[str, str]:
    """A 429: what is left, when to retry, and the per-minute limit that
    applies. Without credentials the retry would be rejected (401), so the hint
    says to set a token; with credentials it states the limit Discogs reported
    (or the 60 it allows when it sent none)."""
    wait = (
        "Wait a moment and retry."
        if failure.retry_after is None
        else f"Retry in {failure.retry_after}s."
    )
    if failure.auth_mode == "none":
        budget = (
            "No credentials are set, and Discogs rejects every request without "
            "them: set DISCOGS_TOKEN in your environment."
        )
    else:
        limit = (
            "Discogs allows 60"
            if failure.limit is None
            else f"Discogs reported {failure.limit}"
        )
        budget = f"{limit} req/min for the credentials in use ({failure.auth_mode})."
    message = (
        "Rate limit exceeded."
        if failure.limit is None
        else f"Rate limited: {failure.remaining}/{failure.limit} requests left "
        "this minute."
    )
    return message, f"{wait} {budget}"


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


def _not_found(failure: Failure) -> tuple[str, str]:
    if failure.reason == "unknown_seller":
        return f"{_named(failure.entity, 'Seller')} not found.", _SELLER_NOT_FOUND
    is_list = failure.entity is not None and failure.entity.kind == "list"
    return (
        f"{_named(failure.entity, 'Resource')} not found.",
        _LIST_NOT_FOUND if is_list else 'Try: agent-discogs search "<title>"',
    )


def _bad_response(failure: Failure) -> tuple[str, str]:
    message = f"Discogs sent a response that cannot be read: {failure.detail}"
    if failure.reason != "unknown_format":
        # `--fresh` is for `search --added-since`, whose rejected results are
        # cached (`errors.classify()`).
        return (
            message,
            (
                "Not caused by your arguments. Retry in a moment, or with --fresh "
                "if the same error repeats."
            ),
        )
    # The same answer comes back on a retry, so the hint asks for a report.
    # `--json --full` shows the amounts unparsed, not the currency code.
    shown = (
        ""
        if failure.field == CURRENCY_FIELD
        else " (get collection --value --json --full prints the amounts as "
        "Discogs sent them)"
    )
    return (
        f"{message}.",
        (
            "Not caused by your arguments, and retrying will not help: "
            "agent-discogs does not know this format. Please report it at "
            "https://github.com/jmfontaine/agent-discogs/issues, naming the "
            f"field{shown}."
        ),
    )


def _keychain_error(failure: Failure) -> tuple[str, str]:
    retry = "Unlock the login keychain and retry"
    return (
        f"{keychain.NAME} error: could not {failure.operation}: {failure.detail}",
        f"{retry}, or set DISCOGS_TOKEN, which is used instead of the stored token."
        if failure.operation == keychain.READ
        else f"{retry}.",
    )


def _a(word: str) -> str:
    return f"an {word}" if word[0] in "aeiou" else f"a {word}"


def _wrong_ref(problem: RefProblem) -> str:
    """A ref `get <noun>` does not take, with the one to pass instead."""
    ref, noun = problem.ref, problem.lookup
    if problem.found is None:
        if problem.missing_at:
            return f"{ref} is missing the @ of a ref: use @{ref} with 'get {noun}'."
        return (
            f"get {noun} takes a {noun} id, a plain number such as 123 "
            f"({ref!r} given): {noun}s have no ref prefix."
        )
    kind, entity_id = problem.found
    # The entity whose number a raw ID is; `owned` is about a master as much as
    # a release, while the other type of `releases` and `versions` is a
    # convenience the message leaves out.
    expected = LOOKUPS[noun] if noun == "owned" else LOOKUPS[noun][:1]
    if kind == "master" and expected == ("release",):
        # Never the master's number as a release id: its releases.
        advice = (
            "List its releases with 'agent-discogs get versions "
            f"{make_ref('master', entity_id)}' and pass one release ref."
        )
    else:
        kinds = " or ".join(expected)
        advice = f"Use {_a(kinds)} ref or ID with 'get {noun}'."
    accepted = " or ".join(map(_a, expected))
    typed = f"@{ref}" if problem.missing_at else ref
    missing = f"{ref} is missing the @ of a ref, and " if problem.missing_at else ""
    return f"{missing}{typed} is {_a(kind)}, not {accepted}. {advice}"


def _wording(failure: Failure) -> tuple[str, str | None]:  # one per code
    """The message and the hint of `failure`."""
    detail = failure.detail
    match failure.code:
        case "api_error":
            error = f"API error ({failure.status})"
            return f"{error}: {detail}" if detail else f"{error}.", None
        case "auth_required":
            return _auth_required(failure)
        case "bad_response":
            return _bad_response(failure)
        case "cache_error":
            return _cache_error(failure)
        case "cache_miss":
            return (
                f"Not cached: {detail}",
                "Rerun without --cached to fetch it from the API.",
            )
        case "collection_changed":
            return (
                detail,
                "Rerun with --fresh to draw from the collection as it is now.",
            )
        case "connection_error":
            return (
                f"Connection error: {detail}" if detail else "Connection error.",
                "Check your network and retry."
                if failure.retryable
                else "Retrying will not help: check your proxy, protocol, or network "
                "configuration.",
            )
        case "forbidden":
            return (
                "Access forbidden. This endpoint may require different permissions.",
                None,
            )
        case "incomplete_read":
            return detail, "Nothing was saved. Run the backup again."
        case "invalid_argument":
            if failure.ref_problem is not None:
                return _wrong_ref(failure.ref_problem), None
            # A blank title would suggest an empty search, which fails.
            if failure.title and failure.title.strip():
                command = ["agent-discogs", "search", "--", "master", failure.title]
                detail += " Try searching for the master directly: "
                detail += shlex.join(command)
            return detail, None
        case "keychain_error":
            return _keychain_error(failure)
        case "not_found":
            return _not_found(failure)
        case "rate_limited":
            return _rate_limited(failure)
        case "seller_settings_required":
            return (
                f"Price data requires seller settings. Discogs said: {detail}",
                (
                    "Fill them out at discogs.com/settings/seller, then retry. "
                    "Other commands work without them; `get release` shows "
                    "num_for_sale/lowest_price."
                ),
            )
        case "unexpected":
            return f"Unexpected error: {detail}", None
        case "write_failed":
            return (
                f"{detail[:1].upper()}{detail[1:]}",
                (
                    "Nothing was saved. Check the directory, its permissions and the "
                    "free space."
                ),
            )


def describe(failure: Failure) -> ErrorInfo:
    """What the CLI says about `failure`."""
    message, hint = _wording(failure)
    return ErrorInfo(
        failure.code,
        message,
        hint,
        retryable=failure.retryable,
        retry_after=failure.retry_after,
        status=failure.status,
        limit=failure.limit,
        remaining=failure.remaining,
        path=failure.path,
    )


def error_document(failure: Failure) -> dict[str, Any]:
    """`{"code": ..., "message": ..., "hint": ...}` with unknown (None) fields
    omitted, so agents can test `error.code` and read `error.retry_after`
    without null checks on every field; a False `retryable` and a 0 stay."""
    return {k: v for k, v in asdict(describe(failure)).items() if v is not None}


def format_error(failure: Failure, *, color: bool = False) -> str:
    """Text rendering: `✗ message`, hint indented on the next line. Both are
    neutralized: a message can quote a ref, a URL, or other outside text.
    `color` paints the `✗` only; the message can quote Discogs text."""
    info = describe(failure)
    mark = style.paint("✗", "error", color=color)
    text = f"{mark} {sanitize.line(info.message)}"
    if info.hint:
        text += f"\n  {sanitize.line(info.hint)}"
    return text


def format_error_json(failure: Failure) -> str:
    """JSON rendering: `{"error": {"code": ..., "message": ..., "hint": ...}}`."""
    return dumps({"error": error_document(failure)})


def fail(
    invocation: Invocation,
    exc: Exception,
    entity: Entity | None = None,
    *,
    json_output: bool,
) -> NoReturn:
    """Report the error the way the caller asked for and exit 1.

    Text goes to stderr; the JSON envelope goes to stdout so a `--json` caller
    always gets one JSON document on stdout, success or failure.
    """
    report(classify(invocation, exc, entity), json_output=json_output)


def report(failure: Failure, *, json_output: bool) -> NoReturn:
    """`fail()` for a failure already classified, as a batch's are."""
    if json_output:
        print(format_error_json(failure))
    else:
        print(format_error(failure, color=style.enabled(sys.stderr)), file=sys.stderr)
    sys.exit(1)
