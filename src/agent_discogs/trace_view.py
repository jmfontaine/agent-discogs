"""The CLI's report of a command's `trace.Trace`: the budget footer, the
--debug panel and the SDK log lines. Everything printed here goes to stderr so
stdout stays a pure data channel.
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from agent_discogs import sanitize, style
from agent_discogs.config import CACHE_TTL_LABEL, UNKNOWN_CACHE_DIR, cache_dir

if TYPE_CHECKING:
    from agent_discogs.client import Invocation
    from agent_discogs.trace import Trace

# Remaining requests at which the footer warns: a sixth of the authenticated
# minute, enough notice to pause before the next uncached command meets a 429.
# Scans have no fixed cost to size it by: they run until the page fills.
LOW_BUDGET = 10
# Discogs' per-minute limit for requests carrying credentials. It reports 25 on
# a request it treats as anonymous, which it also rejects (401).
_AUTHENTICATED_LIMIT = 60

_SDK_LOGGER = "discogs_sdk"


class _CountingWriter:
    """Proxy around a text stream that counts what was written to it."""

    def __init__(self, target: Any) -> None:
        self.target: Any = target
        self.chars: int = 0
        self.lines: int = 0

    def write(self, s: str) -> int:
        n = self.target.write(s)
        self.chars += len(s)
        self.lines += s.count("\n")
        return n

    def flush(self) -> None:
        self.target.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.target, name)


class _SdkFormatter(logging.Formatter):
    """An SDK log line, without a credential a failed request quotes."""

    def __init__(self, invocation: Invocation) -> None:
        super().__init__("[sdk] %(message)s")
        self._invocation = invocation

    def format(self, record: logging.LogRecord) -> str:
        return sanitize.hide_header(self._invocation.redact(super().format(record)))


def render_footer(trace: Trace, *, color: bool = False) -> str | None:
    """The budget line, or None when nothing was requested.

    Counts HTTP sends (`Trace.sends`), failed transport sends included. Cache
    hits and `--cached` misses send nothing, so a run of only those reports
    zero. The budget comes from the last network
    response that reported rate-limit headers, so cache hits never move it,
    and so does the warning: a token is suggested only when the limit Discogs
    reported is below the authenticated one, whatever credentials are set.
    `color` dims the line and paints the warning.
    """
    if not trace.events:
        return None
    n = trace.sends
    if n == 0:
        return style.paint("api: 0 requests · cached", "dim", color=color)
    line = f"api: {n} request" + ("" if n == 1 else "s")
    rl = trace.last_ratelimit()
    if rl is not None:
        line += f" · {rl.remaining}/{rl.limit} left this minute"
    line = style.paint(line, "dim", color=color)
    if rl is None or rl.remaining > LOW_BUDGET:
        return line
    warning = (
        "⚠ pause ~60s before uncached calls"
        if rl.limit >= _AUTHENTICATED_LIMIT
        else f"⚠ set DISCOGS_TOKEN for {_AUTHENTICATED_LIMIT}/min, or pause ~60s"
    )
    return f"{line} {style.paint(warning, 'warning', color=color)}"


def _request_path(url: str) -> str:
    split = urlsplit(url)
    return split.path + (f"?{split.query}" if split.query else "")


_KB = 1024


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:  # gone since the glob, e.g. a WAL checkpointed away
        return 0


def _cache_size(cache_dir: Path) -> str:
    # SQLite may leave -wal/-shm beside the database file. A file that cannot
    # be stat'ed (a directory that can be listed but not searched) makes the
    # size unknown: a partial sum would read as the total.
    try:
        size = sum(_file_size(p) for p in cache_dir.glob("cache.db*"))
    except OSError:
        return "unknown"
    if size < _KB:
        return f"{size} B"
    if size < _KB * _KB:
        return f"{size / _KB:.1f} KB"
    return f"{size / (_KB * _KB):.1f} MB"


def _tilde(path: Path) -> str:
    try:
        return f"~/{path.relative_to(Path.home())}"
    except (RuntimeError, ValueError):  # no home directory, or not under it
        return str(path)


def _cache_line(cache_dir: Path | None) -> str:
    where = (
        f"{_tilde(cache_dir)}  {_cache_size(cache_dir)}"
        if cache_dir is not None
        else UNKNOWN_CACHE_DIR
    )
    return f"cache     {where}  ttl {CACHE_TTL_LABEL}"


# How the panel ends a scan row that stopped short (ScanNote.stop).
_SCAN_ENDS = {
    "max_requests": "stopped at --max-requests",
    "rate_limited": "stopped by a 429",
    "listing_changed": "stopped: the list changed between pages",
}


def render_panel(
    trace: Trace,
    *,
    cache_dir: Path | None,
    elapsed_ms: float,
    stdout: _CountingWriter | None = None,
    color: bool = False,
) -> str:
    """The `--debug` panel: one row per response, from the cache or the
    network (with the age of a cached one), then scan, cache and output
    statistics. A `--cached` miss, a
    transport failure and a request `--max-requests` refused have no response
    and get no row. Takes plain values;
    never touches the client or the network. `cache_dir` is None when it
    could not be resolved, and `stdout` what counted the output, when anything
    did. `color` dims the rule and each row's timing."""
    rule = style.paint("── debug ".ljust(56, "─"), "dim", color=color)
    lines = [rule, f"total     {elapsed_ms:.0f}ms"]
    responses = [e for e in trace.events if e.status_code is not None]
    paths = [_request_path(e.url) for e in responses]
    width = max((len(p) for p in paths), default=0)
    for event, path in zip(responses, paths, strict=True):
        cost = f"{event.elapsed_ms:.0f}ms"
        if event.source == "cache":
            age = event.cache_age_seconds
            cost = "cache, " + ("age unknown" if age is None else f"{int(age)}s old")
        cost = style.paint(cost, "dim", color=color)
        lines.append(f"{event.method} {path:<{width}}   {event.status_code}   {cost}")
    for scan in trace.scans:
        end = "not capped" if scan.stop is None else _SCAN_ENDS[scan.stop]
        lines.append(
            f"scan      {scan.api_calls} API calls, {scan.rows} rows fetched, "
            f"{scan.kept} kept, {end}"
        )
    lines.append(_cache_line(cache_dir))
    if stdout is not None:
        lines.append(
            f"output    {stdout.chars} chars, {stdout.lines} lines, "
            f"≈{stdout.chars // 4} tokens"
        )
    return "\n".join(lines)


class Report:
    """Reports one command's `trace` on stderr. Under `debug` it also counts
    what reaches stdout and prints the SDK's log lines, from the moment it is
    created until `finish()`."""

    def __init__(self, invocation: Invocation, *, debug: bool) -> None:
        self._invocation = invocation
        self._started = time.perf_counter()
        self._stdout: _CountingWriter | None = None
        self._log_handler: logging.Handler | None = None
        self._log_level = logging.NOTSET
        if debug:
            self._stdout = _CountingWriter(sys.stdout)
            sys.stdout = self._stdout  # type: ignore[assignment]
            handler = logging.StreamHandler(sys.stderr)
            handler.setLevel(logging.DEBUG)
            handler.setFormatter(_SdkFormatter(invocation))
            logger = logging.getLogger(_SDK_LOGGER)
            self._log_level = logger.level
            logger.setLevel(logging.DEBUG)
            logger.addHandler(handler)
            self._log_handler = handler

    def finish(self) -> None:
        """Print the footer (and the panel under --debug) and undo whatever
        `__init__` installed. The SDK logger is restored even if printing
        fails."""
        try:
            if self._stdout is not None:
                sys.stdout = self._stdout.target
            color = style.enabled(sys.stderr)
            footer = render_footer(self._invocation.trace, color=color)
            if footer:
                print(footer, file=sys.stderr)
            if self._stdout is not None:
                elapsed_ms = (time.perf_counter() - self._started) * 1000
                panel = render_panel(
                    self._invocation.trace,
                    cache_dir=cache_dir(),
                    elapsed_ms=elapsed_ms,
                    stdout=self._stdout,
                    color=color,
                )
                print(self._invocation.redact(panel), file=sys.stderr)
        finally:
            if self._log_handler is not None:
                logger = logging.getLogger(_SDK_LOGGER)
                logger.removeHandler(self._log_handler)
                logger.setLevel(self._log_level)
                self._log_handler = None
