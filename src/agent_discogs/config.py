"""Shared configuration: where the cache lives and how long it keeps
responses, and the release types `--release-type` filters on.

A leaf module: it imports nothing from the package, so any module can import
it without creating a cycle.
"""

from __future__ import annotations

import os
from pathlib import Path

# Passed to Discogs(cache_ttl=...); `status` and --debug show CACHE_TTL_LABEL.
CACHE_TTL = 21600.0
CACHE_TTL_LABEL = f"{CACHE_TTL / 3600:g}h"

# The format description Discogs tags bootlegs, counterfeits and pirates with,
# and the `--release-type` values of `search`, `get versions` and `get
# collection` that filter on it. "Partially Unofficial" is another
# description: it counts as official.
UNOFFICIAL = "Unofficial Release"
RELEASE_TYPES = ("official", "unofficial", "all")


# What `status` and the --debug panel print when cache_dir() finds no location.
UNKNOWN_CACHE_DIR = "unknown (no home directory)"


def cache_dir() -> Path | None:
    """`$XDG_CACHE_HOME/agent-discogs` when that variable is non-empty and
    absolute, as the XDG spec requires, otherwise `~/.cache/agent-discogs`;
    None when that fallback finds no home directory.

    Resolved on each call rather than at import, and home only on the
    fallback, so commands that never touch the cache work without one.
    """
    # An empty value parses as ".", which is relative, so it falls back too.
    xdg = Path(os.environ.get("XDG_CACHE_HOME", ""))
    if xdg.is_absolute():
        return xdg / "agent-discogs"
    try:
        home = Path.home()
    except RuntimeError:  # no HOME, and no user database entry either
        return None
    return home / ".cache" / "agent-discogs"
