"""Shared configuration: where the cache and the user's own files live, how
long the cache keeps responses, and the release types `--release-type` filters
on.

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
    None when that fallback finds no home directory."""
    if (base := _xdg_base("XDG_CACHE_HOME")) is None:
        home = _home()
        base = home and home / ".cache"
    return base and base / "agent-discogs"


def config_dir() -> Path | None:
    """`$XDG_CONFIG_HOME/agent-discogs`, otherwise `~/.config/agent-discogs`,
    by the same rule. A HOME that is empty, which Python takes for `/`, or
    relative, which would follow the working directory, is no home either: this
    is where the user's own files go."""
    if (base := _xdg_base("XDG_CONFIG_HOME")) is None:
        home = _home()
        if home is None or not home.is_absolute() or os.environ.get("HOME") == "":
            return None
        base = home / ".config"
    return base / "agent-discogs"


# Both are resolved on each call rather than at import, and home only on the
# fallback, so commands that need neither directory work without one.


def _xdg_base(variable: str) -> Path | None:
    # An empty value parses as ".", which is relative, so it falls back too.
    base = Path(os.environ.get(variable, ""))
    return base if base.is_absolute() else None


def _home() -> Path | None:
    try:
        return Path.home()
    except RuntimeError:  # no HOME, and no user database entry either
        return None
