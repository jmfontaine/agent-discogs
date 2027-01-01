"""Status command handler.

It shows `maintenance.read_status()`, which never opens or creates the cache; a
cache with no location (no home directory) shows as unknown. A Keychain that
cannot be read reaches the group's last-resort handler: `keychain_error`,
exit 1."""

from __future__ import annotations

import click

from agent_discogs.client import Invocation
from agent_discogs.formatting import format_status
from agent_discogs.maintenance import read_status


@click.command()
@click.pass_obj
def status(invocation: Invocation) -> None:
    """Show version, configured credentials and cache location.

    This checks local configuration only. It never contacts Discogs or opens
    the cache. A consumer key and secret identify an app, not a user.

    With a token or OAuth, run agent-discogs --fresh auth whoami to verify
    this terminal's account. A desktop server may use different credentials.

    The location is unknown when there is no home directory and
    XDG_CACHE_HOME is not an absolute path."""
    found = read_status(invocation)
    print(
        format_status(
            auth_mode=found.auth_mode,
            cache_dir=found.cache_dir,
            version=found.version,
            stored=found.stored,
        )
    )
