"""What one invocation asked of Discogs: its requests, sends, scans and 429s.

A `Trace` belongs to one `client.Invocation`, whose client reports every
request to `record()` (the SDK's `on_request` hook). Client-side scans call
`note_scan()`, and whatever handles a 429's exception `note_rate_limit()`.
It only counts: nothing here prints, logs or touches a stream, so any caller
can read `sends`, `refused` and `budget()` at any time. `trace_view` renders
one for the CLI.
"""

from __future__ import annotations

import math
import weakref
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from discogs_sdk import RateLimit, RateLimitError, RequestEvent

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


@dataclass
class Trace:
    """The accounting of one invocation. Read it; only its methods write."""

    events: list[RequestEvent] = field(default_factory=list)
    # HTTP sends so far, failed ones included, cache hits and misses not: what
    # `--max-requests` caps and the footer counts. Kept as `record()` adds each
    # event, never counted from `events`: a capped scan asks before every row.
    sends: int = 0
    # The requests the SDK refused because its `request_budget()` was spent.
    # Sending the last allowed request refuses nothing, and neither does a cache
    # hit after it. A count, so a batch can tell its own refusals from those of
    # an earlier one in the invocation.
    refusals: int = 0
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

    def record(self, event: RequestEvent) -> None:
        """SDK `on_request` hook: one event per logical request, whether it was
        served from the cache, answered by the network, failed in transport
        (`status_code` None, `source == "network"`), refused by `cache_only()`
        (`source == "miss"`), or refused by a spent `request_budget()`
        (`source == "refused"`)."""
        self.events.append(event)
        if event.source == "network":
            self.sends += event.attempts
        if event.source == "refused":
            self.refusals += 1
        if event.source == "network" and event.status_code == _TOO_MANY_REQUESTS:
            self.rate_limited.append(len(self.events) - 1)
            self.unpaired.append(len(self.events) - 1)

    @property
    def refused(self) -> bool:
        """Whether a spent `request_budget()` refused any request."""
        return self.refusals > 0

    def spent(self, max_requests: int | None) -> bool:
        """Whether the invocation has sent all a cap allows (None: no cap)."""
        return max_requests is not None and self.sends >= max_requests

    def note_scan(self, note: ScanNote) -> None:
        """Record the cost of one client-side filtered scan."""
        self.scans.append(note)

    def note_rate_limit(self, exc: RateLimitError) -> None:
        """Record the Retry-After of a 429, which its request event lacks: called
        wherever the exception is handled, whether it fails the command, a ref,
        or stops a scan, and safe to call twice for one exception (a username
        lookup that failed answers every later ref with the same one).

        The exception is paired with the first 429 event of the same request not
        yet paired, so `budget()` reports the delay of the last 429 Discogs sent
        even when an earlier ref's error is reported after a later 429 was
        handled. An exception with no such event (none recorded) is ignored."""
        if exc in self.noted:
            return
        self.noted.add(exc)
        for position, index in enumerate(self.unpaired):
            event = self.events[index]
            if (event.method, event.url) == (exc.method, exc.url):
                seconds = exc.retry_after_seconds
                # Rounded up as the error's `retry_after`, so a retry is never
                # suggested before the server asked.
                self.retry_after[index] = (
                    None if seconds is None else math.ceil(seconds)
                )
                del self.unpaired[position]
                return

    def last_ratelimit(self) -> RateLimit | None:
        """The rate-limit headers of the last network response that had any."""
        return next(
            (
                e.ratelimit
                for e in reversed(self.events)
                if e.source == "network" and e.ratelimit
            ),
            None,
        )

    def budget(self) -> dict[str, int | None] | None:
        """The `--budget-json` summary of this invocation, or None when nothing
        was requested (as for the footer).

        `requests` counts HTTP sends, failed transport sends included (what the
        footer counts); `cache_hits` and `cache_misses` the requests the cache
        answered or `--cached` refused; `rate_limited` the 429 responses.
        `cache_stale` counts the lookups `--max-age` rejected an entry of, too
        old or of unknown age, whether the request was then sent or refused: a
        cold miss is not one. `oldest_cache_hit_seconds` is the age of the oldest
        hit, in whole seconds rounded down, or None when any has no known age.
        `remaining` and `limit` come from the last response of this invocation
        that reported rate-limit headers, so a later cache hit or a response
        without them never erases them; `retry_after` is the Retry-After of the
        last 429, in whole seconds. Each is None when unknown, never 0."""
        events = self.events
        if not events:
            return None
        limited = self.rate_limited
        rl = self.last_ratelimit()
        ages = [e.cache_age_seconds for e in events if e.source == "cache"]
        known = [age for age in ages if age is not None]
        oldest = int(max(known)) if known and len(known) == len(ages) else None
        return {
            "requests": self.sends,
            "cache_hits": sum(e.source == "cache" for e in events),
            "cache_misses": sum(e.source == "miss" for e in events),
            "cache_stale": sum(e.cache_age_rejected for e in events),
            "oldest_cache_hit_seconds": oldest,
            "rate_limited": len(limited),
            "remaining": None if rl is None else rl.remaining,
            "limit": None if rl is None else rl.limit,
            "retry_after": self.retry_after.get(limited[-1]) if limited else None,
        }
