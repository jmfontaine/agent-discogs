"""Status command handler.

It never calls `get_client()`: `client.credentials()` reads the mode from a
throwaway client (and, when the environment selects none, the Keychain), so
`status` never opens or creates the cache, and a cache with no location (no
home directory) shows as unknown. A Keychain that cannot be read reaches the
group's last-resort handler: `keychain_error`, exit 1."""

from __future__ import annotations

from importlib.metadata import version

import click

from agent_discogs.client import credentials
from agent_discogs.config import cache_dir
from agent_discogs.formatting import format_status


@click.command()
def status() -> None:
    """Show version, auth mode, and cache location.

    The location is unknown when there is no home directory and
    XDG_CACHE_HOME is not an absolute path."""
    found = credentials()
    print(
        format_status(
            auth_mode=found.mode,
            cache_dir=cache_dir(),
            version=version("agent-discogs"),
            stored=found.stored_token is not None,
        )
    )
