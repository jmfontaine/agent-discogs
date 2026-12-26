"""Status command handler.

It builds no client: `Invocation.credentials()` reads the environment (and, when
that selects no credentials, the Keychain), so `status` never opens or
creates the cache, and a cache with no location (no home directory) shows as
unknown. A Keychain that cannot be read reaches the group's last-resort
handler: `keychain_error`, exit 1."""

from __future__ import annotations

from importlib.metadata import version

import click

from agent_discogs.client import Invocation
from agent_discogs.config import cache_dir
from agent_discogs.formatting import format_status


@click.command()
@click.pass_obj
def status(invocation: Invocation) -> None:
    """Show version, auth mode, and cache location.

    The location is unknown when there is no home directory and
    XDG_CACHE_HOME is not an absolute path."""
    found = invocation.credentials()
    print(
        format_status(
            auth_mode=found.mode,
            cache_dir=cache_dir(),
            version=version("agent-discogs"),
            stored=found.stored_token is not None,
        )
    )
