"""The state of the installation, and the cache it keeps, for `status`, `cache
clear` and any other caller. Neither operation sends a request."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import version
from typing import TYPE_CHECKING

from agent_discogs.config import cache_dir

if TYPE_CHECKING:
    from pathlib import Path

    from discogs_sdk import AuthMode

    from agent_discogs.client import Invocation


@dataclass(frozen=True)
class Status:
    """The installed version, the credentials in use, never their values, and
    where the cache is. `stored`: they are the token stored in the Keychain.
    `cache_dir` is None when the cache has no location."""

    version: str
    auth_mode: AuthMode
    stored: bool
    cache_dir: Path | None


def read_status(invocation: Invocation) -> Status:
    """The `Status` of this installation. It builds no client, so it never opens
    or creates the cache; a Keychain that cannot be read raises
    `KeychainError`."""
    found = invocation.credentials()
    return Status(
        version=version("agent-discogs"),
        auth_mode=found.mode,
        stored=found.stored_token is not None,
        cache_dir=cache_dir(),
    )


def clear_cache(invocation: Invocation) -> None:
    """Purge the HTTP cache, whatever the invocation's cache scope. It returns
    only once the cache is empty: a cache that cannot be opened or purged, or has
    no location, raises `CacheError`."""
    invocation.cache_client().clear_cache()
