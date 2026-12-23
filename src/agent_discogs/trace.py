"""Per-invocation request trace: the budget footer, the --debug panel and
the `--budget-json` summary.

One process-wide collector, reset by `begin()` at the top of every invocation
and drained by `finish()` when the click context closes. `record()` is the
SDK's `on_request` hook; `note_scan()` is called by client-side scans and
`note_rate_limit()` wherever a 429's exception is handled. Everything printed
here goes to stderr so stdout stays a pure data channel.
"""

from __future__ import annotations

import logging
import math
import sys
import time
import weakref
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from agent_discogs import sanitize, style
from agent_discogs.config import CACHE_TTL_LABEL, UNKNOWN_CACHE_DIR, cache_dir

if TYPE_CHECKING:
    import click
    from discogs_sdk import RateLimitError, RequestEvent

# Remaining requests at which the footer warns: a sixth of the authenticated
# minute, enough notice to pause before the next uncached command meets a 429.
# Scans have no fixed cost to size it by: they run until the page fills.
LOW_BUDGET = 10
# Discogs' per-minute limit for requests carrying credentials. It reports 25 on
# a request it treats as anonymous, which it also rejects (401).
_AUTHENTICATED_LIMIT = 60

_SDK_LOGGER = "discogs_sdk"
_TOO_MANY_REQUESTS = 429


@dataclass
class ScanNote:
    """What one `fetch_filtered_page` call spent and kept, and why it stopped
    short (`"max_requests"`, `"rate_limited"` or `"listing_changed"`), or
    None."""

    api_calls: int
    rows: int
    kept: int
    stop: str | None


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


@dataclass
class Trace:
    events: list[RequestEvent] = field(default_factory=list)
    # HTTP sends so far, kept as `record()` adds each event, so `sends()`
    # never walks `events`: a capped scan asks before every row.
    sends: int = 0
    refused: bool = False
    scans: list[ScanNote] = field(default_factory=list)
    # The indexes in `events` of the 429 responses, of those not yet paired
    # with their exception, and the Retry-After in whole seconds (None: none
    # usable) of each one paired. The exceptions `note_rate_limit()` has
    # seen are held weakly: a 429's traceback holds the frames that handled
    # it, so keeping it would keep their data alive.
    rate_limited: list[int] = field(default_factory=list)
    unpaired: list[int] = field(default_factory=list)
    retry_after: dict[int, int | None] = field(default_factory=dict)
    noted: weakref.WeakSet[RateLimitError] = field(default_factory=weakref.WeakSet)
    started: float = 0.0
    debug: bool = False
    stdout: _CountingWriter | None = None
    log_handler: logging.Handler | None = None
    log_level: int = logging.NOTSET


_trace = Trace()


class _SdkFormatter(logging.Formatter):
    """An SDK log line, without a credential a failed request quotes."""

    def format(self, record: logging.LogRecord) -> str:
        return sanitize.hide_header(super().format(record))


def begin(ctx: click.Context, *, debug: bool) -> None:
    """Reset the trace for this invocation and arrange for `finish()` to run
    when `ctx` closes, i.e. after the subcommand, success or failure."""
    global _trace  # noqa: PLW0603  # one invocation per process; reset for tests
    _trace = Trace(started=time.perf_counter(), debug=debug)
    if debug:
        _trace.stdout = _CountingWriter(sys.stdout)
        sys.stdout = _trace.stdout  # type: ignore[assignment]
        handler = logging.StreamHandler(sys.stderr)
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(_SdkFormatter("[sdk] %(message)s"))
        logger = logging.getLogger(_SDK_LOGGER)
        _trace.log_level = logger.level
        logger.setLevel(logging.DEBUG)
        logger.addHandler(handler)
        _trace.log_handler = handler
    ctx.call_on_close(finish)


def record(event: RequestEvent) -> None:
    """SDK `on_request` hook: one event per logical request, whether it was
    served from the cache, answered by the network, failed in transport
    (`status_code` None, `source == "network"`), refused by `cache_only()`
    (`source == "miss"`), or refused by a spent `request_budget()`
    (`source == "refused"`)."""
    _trace.events.append(event)
    if event.source == "network":
        _trace.sends += event.attempts
    if event.source == "refused":
        _trace.refused = True
    if event.source == "network" and event.status_code == _TOO_MANY_REQUESTS:
        _trace.rate_limited.append(len(_trace.events) - 1)
        _trace.unpaired.append(len(_trace.events) - 1)


def note_scan(note: ScanNote) -> None:
    """Record the cost of one client-side filtered scan."""
    _trace.scans.append(note)


def note_rate_limit(exc: RateLimitError) -> None:
    """Record the Retry-After of a 429, which its request event lacks: called
    wherever the exception is handled, whether it fails the command, a ref,
    or stops a scan, and safe to call twice for one exception (a username
    lookup that failed answers every later ref with the same one).

    The exception is paired with the first 429 event of the same request not
    yet paired, so `budget()` reports the delay of the last 429 Discogs sent
    even when an earlier ref's error is reported after a later 429 was
    handled. An exception with no such event (none recorded) is ignored."""
    if exc in _trace.noted:
        return
    _trace.noted.add(exc)
    for position, index in enumerate(_trace.unpaired):
        event = _trace.events[index]
        if (event.method, event.url) == (exc.method, exc.url):
            seconds = exc.retry_after_seconds
            # Rounded up as the error's `retry_after`, so a retry is never
            # suggested before the server asked.
            _trace.retry_after[index] = None if seconds is None else math.ceil(seconds)
            del _trace.unpaired[position]
            return


def budget() -> dict[str, int | None] | None:
    """The `--budget-json` summary of this invocation, or None when nothing
    was requested (as for the footer).

    `requests` counts HTTP sends, failed transport sends included (what the
    footer counts); `cache_hits` and `cache_misses` the requests the cache
    answered or `--cached` refused; `rate_limited` the 429 responses.
    `remaining` and `limit` come from the last response of this invocation
    that reported rate-limit headers, so a later cache hit or a response
    without them never erases them; `retry_after` is the Retry-After of the
    last 429, in whole seconds. Each is None when unknown, never 0."""
    events = _trace.events
    if not events:
        return None
    limited = _trace.rate_limited
    rl = next(
        (
            e.ratelimit
            for e in reversed(events)
            if e.source == "network" and e.ratelimit
        ),
        None,
    )
    return {
        "requests": _trace.sends,
        "cache_hits": sum(e.source == "cache" for e in events),
        "cache_misses": sum(e.source == "miss" for e in events),
        "rate_limited": len(limited),
        "remaining": None if rl is None else rl.remaining,
        "limit": None if rl is None else rl.limit,
        "retry_after": _trace.retry_after.get(limited[-1]) if limited else None,
    }


def _count_sends(events: Sequence[RequestEvent]) -> int:
    """HTTP sends behind `events`: each network event carries its attempts,
    a failed transport send included; cache hits and misses send nothing."""
    return sum(e.attempts for e in events if e.source == "network")


def sends() -> int:
    """HTTP sends this invocation has made so far: what `--max-requests` caps
    and the footer counts. A running count, equal to `_count_sends()` of the
    events recorded."""
    return _trace.sends


def budget_spent() -> bool:
    """Whether the SDK refused a request of this invocation because its
    `request_budget()` was spent. Sending the last allowed request refuses
    nothing, and neither does a cache hit after it."""
    return _trace.refused


def render_footer(events: Sequence[RequestEvent], *, color: bool = False) -> str | None:
    """The budget line, or None when nothing was requested.

    Counts HTTP sends, failed transport sends included: each network event
    carries its `attempts`. Cache hits and `--cached` misses send nothing, so
    a run of only those reports zero. The budget comes from the last network
    response that reported rate-limit headers, so cache hits never move it,
    and so does the warning: a token is suggested only when the limit Discogs
    reported is below the authenticated one, whatever credentials are set.
    `color` dims the line and paints the warning.
    """
    if not events:
        return None
    network = [e for e in events if e.source == "network"]
    n = _count_sends(network)
    if n == 0:
        return style.paint("api: 0 requests · cached", "dim", color=color)
    line = f"api: {n} request" + ("" if n == 1 else "s")
    rl = next((e.ratelimit for e in reversed(network) if e.ratelimit), None)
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
    trace: Trace, *, cache_dir: Path | None, elapsed_ms: float, color: bool = False
) -> str:
    """The `--debug` panel: one row per response, from the cache or the
    network, then scan, cache and output statistics. A `--cached` miss, a
    transport failure and a request `--max-requests` refused have no response
    and get no row. Takes plain values;
    never touches the client or the network. `cache_dir` is None when it
    could not be resolved. `color` dims the rule and each row's timing."""
    rule = style.paint("── debug ".ljust(56, "─"), "dim", color=color)
    lines = [rule, f"total     {elapsed_ms:.0f}ms"]
    responses = [e for e in trace.events if e.status_code is not None]
    paths = [_request_path(e.url) for e in responses]
    width = max((len(p) for p in paths), default=0)
    for event, path in zip(responses, paths, strict=True):
        cost = "cache" if event.source == "cache" else f"{event.elapsed_ms:.0f}ms"
        cost = style.paint(cost, "dim", color=color)
        lines.append(f"{event.method} {path:<{width}}   {event.status_code}   {cost}")
    for scan in trace.scans:
        end = "not capped" if scan.stop is None else _SCAN_ENDS[scan.stop]
        lines.append(
            f"scan      {scan.api_calls} API calls, {scan.rows} rows fetched, "
            f"{scan.kept} kept, {end}"
        )
    lines.append(_cache_line(cache_dir))
    if trace.stdout is not None:
        out = trace.stdout
        lines.append(
            f"output    {out.chars} chars, {out.lines} lines, ≈{out.chars // 4} tokens"
        )
    return "\n".join(lines)


def finish() -> None:
    """Print the footer (and the panel under --debug) to stderr and undo
    whatever `begin()` installed. The SDK logger is restored even if printing
    fails."""
    try:
        if _trace.stdout is not None:
            sys.stdout = _trace.stdout.target
        footer = render_footer(_trace.events, color=style.enabled(sys.stderr))
        if footer:
            print(footer, file=sys.stderr)
        if _trace.debug:
            elapsed_ms = (time.perf_counter() - _trace.started) * 1000
            panel = render_panel(
                _trace,
                cache_dir=cache_dir(),
                elapsed_ms=elapsed_ms,
                color=style.enabled(sys.stderr),
            )
            print(panel, file=sys.stderr)
    finally:
        if _trace.log_handler is not None:
            logger = logging.getLogger(_SDK_LOGGER)
            logger.removeHandler(_trace.log_handler)
            logger.setLevel(_trace.log_level)
            _trace.log_handler = None
