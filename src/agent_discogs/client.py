"""One invocation: the SDK client it uses, its credentials, its cache scope
and what it has looked up so far.

An `Invocation` covers one operation, a batch of refs included, as it covers
one CLI command. Nothing in it needs click: the CLI's group callback opens
one from the global flags and closes it when the command ends, and any other
caller can do the same with `with Invocation() as invocation:`."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.metadata import version
from typing import TYPE_CHECKING, Any, Literal, Self
from urllib.parse import quote

from discogs_sdk import AuthMode, CacheError, Discogs, resolve_auth_mode

from agent_discogs import keychain
from agent_discogs.config import CACHE_TTL, cache_dir
from agent_discogs.trace import Trace

if TYPE_CHECKING:
    from types import TracebackType

CacheScope = Literal["cache_only", "no_cache"]

_PROJECT_URL = "https://github.com/jmfontaine/agent-discogs"


class NoCacheLocationError(CacheError):
    """The cache has no location: there is no home directory, and
    XDG_CACHE_HOME is not an absolute path."""

    def __init__(self) -> None:
        super().__init__(
            "there is no home directory and XDG_CACHE_HOME is not an absolute path",
            operation="locate the cache",
        )


@dataclass(frozen=True)
class Credentials:
    """The credentials requests carry: the SDK's auth mode, with the token
    stored in the Keychain when that token is what they carry, or else the
    values of that mode, named as the `Discogs()` arguments."""

    mode: AuthMode
    stored_token: str | None = field(default=None, repr=False)
    token: str | None = field(default=None, repr=False)
    consumer_key: str | None = field(default=None, repr=False)
    consumer_secret: str | None = field(default=None, repr=False)
    access_token: str | None = field(default=None, repr=False)
    access_token_secret: str | None = field(default=None, repr=False)


# The `Discogs()` arguments of each auth mode; `DISCOGS_<NAME>` holds each one.
_ARGUMENTS: dict[AuthMode, tuple[str, ...]] = {
    "none": (),
    "token": ("token",),
    "consumer": ("consumer_key", "consumer_secret"),
    "oauth": (
        "consumer_key",
        "consumer_secret",
        "access_token",
        "access_token_secret",
    ),
}


class Invocation:
    """The state of one operation, from the first lookup to `close()`.

    Opening one reads nothing: no variable, no Keychain, no client, so a
    rejected flag and `--help` cost nothing, and `status`, which only looks up
    the credentials, opens no HTTP cache. The next invocation in
    the same process starts from its own environment and inherits nothing
    kept here; only the HTTP cache on disk outlives one.

    `cache_scope` restricts the client to the cache (`--cached`) or bypasses
    it (`--fresh`); `max_age` (`--max-age`) is the most seconds since a cached
    response was stored for it to be reused, whatever is left of its lifetime,
    and None sets no limit; `paced` (`--wait`) has it wait while the rate limit
    is spent. `before_send` can cancel a lookup after the cache read, before
    the SDK charges or sends the next request.

    The SDK holds a cache scope in the execution context, so invocations nest:
    in one context, close the inner one before using the outer one again.
    """

    def __init__(
        self,
        *,
        cache_scope: CacheScope | None = None,
        max_age: float | None = None,
        paced: bool = False,
        before_send: Callable[[], None] | None = None,
    ) -> None:
        self.cache_scope: CacheScope | None = cache_scope
        self.max_age: float | None = max_age
        self.paced: bool = paced
        self.before_send = before_send
        # Set by cache_client(): the client is for the cache itself.
        self.manages_cache: bool = False
        # Set by _build(): the client it built has no cache, for want of a location.
        self.cacheless: bool = False
        # What the modules named here have looked up, None until they did.
        # `account.username()`: the username, or why the lookup failed.
        self.username: str | Exception | None = None
        # `collection.folder_names()` and `collection.custom_fields()`, by id.
        self.folder_names: dict[int, str] | None = None
        self.custom_fields: dict[int, Any] | None = None
        # `collection.Ownership`: of the reads made of the whole collection,
        # the one that got furthest, and the one that did of those that kept
        # their records, which may be the same one, or one that read less.
        self.ownership: Any = None
        self.owned_records: Any = None
        # What the client sent and what limited it, readable after closing.
        self.trace: Trace = Trace()
        self._credentials: Credentials | None = None
        self._client: Discogs | None = None
        self._closed = False
        # Unwound last in, first out: the cache scopes, then the client.
        self._resources = contextlib.ExitStack()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Leave the cache scope and close the client, if one was built.
        Closing twice does nothing.

        A client that fails to close is ignored, so it never changes the
        outcome of an operation that ended. Closing checkpoints the SQLite WAL
        and removes the `-wal`/`-shm` files, so whatever measures the cache
        does it before.
        """
        self._closed = True
        self._resources.close()

    def credentials(self) -> Credentials:
        """The credentials `client()` uses: the environment's, else the token
        `auth login` stored in the Keychain (read only when the environment
        selects none, so `DISCOGS_*` variables always win). The SDK's
        `resolve_auth_mode()` picks the mode, so no client is built here.

        Looked up once, values included, so a variable that changes later never
        changes the account of this invocation. A `KeychainError` is not
        remembered, so the next call tries the Keychain again.
        """
        if self._credentials is None:
            mode = resolve_auth_mode()
            token = keychain.read() if mode == "none" else None
            environment = {
                name: os.environ[f"DISCOGS_{name.upper()}"] for name in _ARGUMENTS[mode]
            }
            self._credentials = (
                Credentials("token", token)
                if token
                else Credentials(mode, **environment)
            )
        return self._credentials

    def redact(self, text: str) -> str:
        """Hide the credentials in use, without resolving them to report an
        error. A failed Keychain read must not cause another one, and login
        must hide the entered token, not the one in the environment."""
        found = self._credentials
        if not text or found is None or found.mode == "none":
            return text
        token = found.stored_token or found.token
        if token:
            return text.replace(token, "(hidden)")
        values = {getattr(found, name) for name in _ARGUMENTS[found.mode]}
        if found.mode == "oauth" and "%" in text:
            # OAuth quotes every parameter. The two secrets in the PLAINTEXT
            # signature are quoted once before joining, then again together.
            encoded = {quote(value, safe="") for value in values}
            values.update(encoded)
            values.update(quote(value, safe="") for value in encoded)
        # An app key or OAuth token can be a prefix of another credential.
        for value in sorted(values, key=len, reverse=True):
            text = text.replace(value, "(hidden)")
        return text

    def client(self) -> Discogs:
        """The Discogs SDK client, built on the first call, inside the cache
        scope and the age limit, which the SDK checks at each lookup.

        No step opens the cache: the SDK opens its SQLite cache at the
        first request that needs it, so a cache it cannot open raises
        `CacheError` from that request, and a `no_cache` read never opens it.
        A closed invocation raises `RuntimeError`: its cache scope is gone, so
        a `cache_only` read would reach the network.
        """
        if self._closed:
            msg = "the invocation is closed"
            raise RuntimeError(msg)
        if self._client is None:
            discogs = _build(self)
            self._resources.callback(_close_quietly, discogs)
            if self.cache_scope == "cache_only":
                self._resources.enter_context(discogs.cache_only())
            elif self.cache_scope == "no_cache":
                self._resources.enter_context(discogs.no_cache())
            if self.max_age is not None:
                self._resources.enter_context(discogs.cache_max_age(self.max_age))
            self._client = discogs
        return self._client

    def bypass_cache(self) -> None:
        """Read past the cache from here on, as under `--fresh`, for an operation
        that must never use it. No cache location is then needed, unless the
        client is already built. A `cache_only` scope stays: check it first."""
        if self.cache_scope is None:
            self.cache_scope = "no_cache"
            if self._client is not None:
                self._resources.enter_context(self._client.no_cache())

    def cache_client(self) -> Discogs:
        """`client()` for `cache clear`, which must reach the real cache even
        under `--fresh`: with no cache location it raises
        `NoCacheLocationError` whatever the scope, never returning a client
        without a cache, not even one this invocation built for an earlier
        read, which would report a purge it never made."""
        self.manages_cache = True
        if self.cacheless:
            raise NoCacheLocationError
        return self.client()

    def token_client(self, token: str) -> Discogs:
        """A client for one token, without a cache, for `auth login` to check
        the token before it stores it. It never retries, like `client()`'s, and
        is never paced: `auth login` sends one request. The caller closes it.

        That token becomes the invocation's credentials, so an error about its
        request (a 429's hint) describes it, and never reads the Keychain."""
        self._credentials = Credentials("token", token=token)
        return Discogs(
            token=token,
            max_retries=0,
            user_agent=_user_agent(),
            on_request=self.trace.record,
        )


def _close_quietly(discogs: Discogs) -> None:
    with contextlib.suppress(Exception):
        discogs.close()


def _user_agent() -> str:
    """The User-Agent of every request both clients send. Discogs asks each
    application to name itself, so it can reach the developer before it
    blocks a client that misbehaves; the SDK's default names only the SDK.
    The SDK keys its cache without it, so changing it keeps cached entries."""
    return f"agent-discogs/{version('agent-discogs')} +{_PROJECT_URL}"


def _build(invocation: Invocation) -> Discogs:
    # The CLI never retries on the caller's behalf: a 429, a 5xx or a transport
    # failure is reported at once, so one request is one send and the footer
    # counts what was spent. Nor does it sleep, unless --wait asked the SDK to
    # pace: a response that leaves no allowance, or a 429, then delays the
    # next send, and still nothing is sent twice. Credentials are the
    # values credentials() found, passed explicitly, which beats every variable:
    # the SDK would read the environment again, and it may have changed. Never
    # check one variable yourself.
    # Tests patch this function to inject a client.
    # Without a cache location, only a --fresh read can run, on a client with
    # no cache. One lookup decides both, so they never disagree.
    location = cache_dir()
    if location is None and (
        invocation.manages_cache or invocation.cache_scope != "no_cache"
    ):
        raise NoCacheLocationError
    found = invocation.credentials()
    discogs = Discogs(
        token=found.stored_token or found.token,
        consumer_key=found.consumer_key,
        consumer_secret=found.consumer_secret,
        access_token=found.access_token,
        access_token_secret=found.access_token_secret,
        cache=location is not None,
        cache_dir=location,
        cache_ttl=CACHE_TTL,
        max_retries=0,
        pace_requests=invocation.paced,
        before_send=invocation.before_send,
        user_agent=_user_agent(),
        on_request=invocation.trace.record,
    )
    if discogs.auth_mode != found.mode:
        # Nothing can tell the SDK to use no credentials, so it took variables
        # set since credentials() found none.
        _close_quietly(discogs)
        msg = "the credentials changed after the invocation looked them up"
        raise RuntimeError(msg)
    invocation.cacheless = location is None
    return discogs
