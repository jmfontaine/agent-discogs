"""The SDK client of one invocation, its credentials and its cache scope."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from importlib.metadata import version
from typing import Literal

import click
from discogs_sdk import AuthMode, CacheError, Discogs, resolve_auth_mode

from agent_discogs import keychain, trace
from agent_discogs.config import CACHE_TTL, cache_dir

CacheScope = Literal["cache_only", "no_cache"]

# ctx.meta keys (shared by every context of one invocation): the scope that
# --cached / --fresh asked for and the first get_client() call enters, whether
# --wait asked for pacing, the client that call builds, and the credentials
# credentials() found.
_PENDING_SCOPE = "agent_discogs.pending_cache_scope"
_PACED = "agent_discogs.paced"
_CLIENT = "agent_discogs.client"
_CREDENTIALS = "agent_discogs.credentials"
_MANAGES_CACHE = "agent_discogs.manages_cache"

_PROJECT_URL = "https://github.com/jmfontaine/agent-discogs"


class NoCacheLocationError(CacheError):
    """The cache has no location: there is no home directory, and
    XDG_CACHE_HOME is not an absolute path. `fresh_helps` says whether
    `--fresh` would run the command without the cache: an API read not under
    `--cached`, never `cache clear`."""

    def __init__(self, *, fresh_helps: bool) -> None:
        super().__init__(
            "there is no home directory and XDG_CACHE_HOME is not an absolute path",
            operation="locate the cache",
        )
        self.fresh_helps = fresh_helps


def cache_client() -> Discogs:
    """`get_client()` for `cache clear`, which must reach the real cache even
    under `--fresh`: with no cache location the build raises
    `NoCacheLocationError` whatever the flags, never returning a client
    without a cache, which would report a purge it never made."""
    click.get_current_context().meta[_MANAGES_CACHE] = True
    return get_client()


def request_cache_scope(ctx: click.Context, scope: CacheScope) -> None:
    """Wrap the rest of this invocation in `scope` once a client exists.

    The group callback runs before the subcommand validates its flags, so it
    must not build the client itself: a rejected flag would build one anyway.
    """
    ctx.meta[_PENDING_SCOPE] = scope


def request_pacing(ctx: click.Context) -> None:
    """`--wait`: have `get_client()` build a client that waits while the rate
    limit is spent. `token_client()` does not: `auth login` sends one request."""
    ctx.meta[_PACED] = True


def _enter_pending_scope(ctx: click.Context, discogs: Discogs) -> None:
    scope: CacheScope | None = ctx.meta.pop(_PENDING_SCOPE, None)
    if scope == "cache_only":
        ctx.find_root().with_resource(discogs.cache_only())
    elif scope == "no_cache":
        ctx.find_root().with_resource(discogs.no_cache())


@dataclass(frozen=True)
class Credentials:
    """The credentials requests carry: the SDK's auth mode, and the token
    stored in the Keychain when that token is what they carry."""

    mode: AuthMode
    stored_token: str | None = field(default=None, repr=False)


def credentials() -> Credentials:
    """The credentials `get_client()` uses: the environment's, else the token
    `auth login` stored in the Keychain (read only when the environment
    selects none, so `DISCOGS_*` variables always win). The SDK's
    `resolve_auth_mode()` reads the variables, so no client is built here.

    Looked up once per invocation (`ctx.meta`); outside a click context it is
    looked up on each call. A `KeychainError` is not remembered, so it
    propagates to every caller.
    """
    ctx = click.get_current_context(silent=True)
    if ctx is not None and _CREDENTIALS in ctx.meta:
        found: Credentials = ctx.meta[_CREDENTIALS]
        return found
    mode = resolve_auth_mode()
    token = keychain.read() if mode == "none" else None
    found = Credentials("token", token) if token else Credentials(mode)
    if ctx is not None:
        ctx.meta[_CREDENTIALS] = found
    return found


def auth_mode() -> AuthMode:
    """The auth mode `get_client()` would use: `credentials().mode`."""
    return credentials().mode


def token_client(token: str) -> Discogs:
    """A client for one token, without a cache, for `auth login` to check the
    token before it stores it. It never retries, like `get_client()`'s.

    That token becomes the invocation's credentials, so an error about its
    request (a 429's hint) describes it, and never reads the Keychain."""
    ctx = click.get_current_context(silent=True)
    if ctx is not None:
        ctx.meta[_CREDENTIALS] = Credentials("token")
    return Discogs(
        token=token,
        max_retries=0,
        user_agent=_user_agent(),
        on_request=trace.record,
    )


def _user_agent() -> str:
    """The User-Agent of every request both clients send. Discogs asks each
    application to name itself, so it can reach the developer before it
    blocks a client that misbehaves; the SDK's default names only the SDK.
    The SDK keys its cache without it, so changing it keeps cached entries."""
    return f"agent-discogs/{version('agent-discogs')} +{_PROJECT_URL}"


def _build() -> Discogs:
    # The CLI never retries on the caller's behalf: a 429, a 5xx or a transport
    # failure is reported at once, so one request is one send and the footer
    # counts what was spent. Nor does it sleep, unless --wait asked the SDK to
    # pace: a response that leaves no allowance, or a 429, then delays the
    # next send, and still nothing is sent twice. Credentials come from the
    # environment, resolved by the SDK, else from the Keychain: an explicit
    # token beats every variable, so credentials() passes the stored one only
    # when the environment selects none. Never check one variable yourself.
    # Tests patch this function to inject a client.
    # Without a cache location, only a --fresh read can run, on a client with
    # no cache. One lookup decides both, so they never disagree.
    location = cache_dir()
    meta = click.get_current_context().meta
    if location is None:
        scope = meta.get(_PENDING_SCOPE)
        manages = meta.get(_MANAGES_CACHE, False)
        if manages or scope != "no_cache":
            raise NoCacheLocationError(fresh_helps=scope is None and not manages)
    return Discogs(
        token=credentials().stored_token,
        cache=location is not None,
        cache_dir=location,
        cache_ttl=CACHE_TTL,
        max_retries=0,
        pace_requests=meta.get(_PACED, False),
        user_agent=_user_agent(),
        on_request=trace.record,
    )


def get_client() -> Discogs:
    """The invocation's Discogs SDK client, built on the first call, entering
    any pending cache scope.

    The client lives in `ctx.meta`, so the next invocation in the same process
    builds its own from its own environment; `close_client()` closes it. Needs
    a click context: outside one, click raises `RuntimeError`. Neither step
    opens the cache: the SDK opens its SQLite cache at the first request that
    needs it, so a cache it cannot open raises `CacheError` inside the
    command's error boundary, and a `--fresh` read never opens it.
    """
    ctx = click.get_current_context()
    discogs: Discogs | None = ctx.meta.get(_CLIENT)
    if discogs is None:
        discogs = ctx.meta[_CLIENT] = _build()
    _enter_pending_scope(ctx, discogs)
    return discogs


def close_client(ctx: click.Context) -> None:
    """Close the client `get_client()` built in `ctx`'s invocation, if any.

    The group callback registers it with `ctx.call_on_close()` before
    `trace.begin()` registers `finish()`, so it runs after the footer and the
    `--debug` panel: closing checkpoints the SQLite WAL and removes the
    `-wal`/`-shm` files, which would change the cache size the panel prints.
    A failure to close is ignored, so it never changes the invocation's exit
    code or output.
    """
    discogs: Discogs | None = ctx.meta.pop(_CLIENT, None)
    if discogs is not None:
        with contextlib.suppress(Exception):
            discogs.close()
