"""Cache command handler.

`maintenance.clear_cache()` runs inside the command's error boundary: success
prints `Cache cleared.` (`{"cleared": true}` under `--json`) only when it
returns, and a purge or open failure (`CacheError`) exits 1 with `cache_error`, as
text or the JSON envelope. A cache with no location fails the same way, even
under `--fresh` (`Invocation.cache_client()`). The CLI deletes no database
itself, and this command attaches no logging handler (under `--debug`,
`trace_view.Report` adds the SDK's)."""

from __future__ import annotations

import click

from agent_discogs.client import Invocation
from agent_discogs.error_view import fail
from agent_discogs.json_output import dump
from agent_discogs.maintenance import clear_cache
from agent_discogs.style import off_for_json


@click.command()
# `clear` is the only action, so the handler needs no branch on it.
@click.argument("action", type=click.Choice(["clear"]), expose_value=False)
@click.option(
    "--json", "json_output", is_flag=True, callback=off_for_json, help="Output as JSON."
)
@click.pass_obj
def cache(invocation: Invocation, json_output: bool) -> None:
    """Manage cache.

    clear needs the cache's location, even under --fresh: with no home
    directory, set XDG_CACHE_HOME to an absolute path."""
    try:
        clear_cache(invocation)
    # classify() maps every exception to a coded error: a purge or an open that
    # fails raises CacheError (cache_error), and the database is left as it was.
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, json_output=json_output)
    if json_output:
        dump({"cleared": True})
    else:
        print("Cache cleared.")
