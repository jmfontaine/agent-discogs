"""Tests for the accounting of one invocation: its sends, 429s and budget."""

from __future__ import annotations

from typing import NoReturn

import pytest
from discogs_sdk import RateLimit, RateLimitError, RequestEvent

from agent_discogs.client import Invocation
from agent_discogs.trace import Trace
from tests.conftest import request_event


class TestSends:
    def test_counts_network_attempts_only(self) -> None:
        trace = Trace()
        events = [
            request_event(),
            # A transport failure: no status code, every attempt was a send.
            request_event(status_code=None, attempts=3),
            request_event(source="cache", attempts=0),
            request_event(source="miss", status_code=None, attempts=0),
        ]
        counts = []
        for event in events:
            trace.record(event)
            counts.append(trace.sends)
        assert counts == [1, 4, 4, 4]

    def test_does_not_walk_the_events(self) -> None:
        class Unwalkable(list[RequestEvent]):
            def __iter__(self) -> NoReturn:
                raise AssertionError("counting sends walked the events")

        trace = Trace(events=Unwalkable())
        trace.record(request_event())
        trace.record(request_event())
        assert trace.sends == 2


def _too_many(url: str, retry_after: float | None) -> RateLimitError:
    return RateLimitError(
        "slow",
        status_code=429,
        response_body={},
        retry_after=None if retry_after is None else str(retry_after),
        retry_after_seconds=retry_after,
        method="GET",
        url=url,
    )


class TestSeparateInvocations:
    """Two invocations whose lifetimes overlap count their own requests."""

    def test_interleaved_events_never_mix(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        url = "https://api.discogs.com/artists/1"
        limit = RateLimit(60, 60, 0)
        with Invocation() as outer:
            outer.trace.record(request_event(ratelimit=RateLimit(60, 10, 50)))
            with Invocation() as inner:
                assert inner.trace.budget() is None
                inner.trace.record(request_event(source="cache", attempts=0))
                outer.trace.record(request_event(status_code=None, attempts=2))
                inner.trace.record(
                    request_event(source="refused", status_code=None, attempts=0)
                )
                inner.trace.record(
                    request_event(url=url, status_code=429, ratelimit=limit)
                )
                inner.trace.note_rate_limit(_too_many(url, 12.5))
                # Another invocation's 429 is not this one's.
                outer.trace.note_rate_limit(_too_many(url, 99))
                spent = {
                    "requests": 1,
                    "cache_hits": 1,
                    "cache_misses": 0,
                    "cache_stale": 0,
                    "oldest_cache_hit_seconds": None,
                    "rate_limited": 1,
                    "remaining": 0,
                    "limit": 60,
                    "retry_after": 13,
                }
                assert inner.trace.budget() == spent
                assert (inner.trace.sends, inner.trace.refused) == (1, True)
                assert (outer.trace.sends, outer.trace.refused) == (3, False)
            # Closing one leaves both readable, and the other still counting.
            outer.trace.record(request_event(source="miss", status_code=None))
        assert inner.trace.budget() == spent
        assert outer.trace.budget() == {
            "requests": 3,
            "cache_hits": 0,
            "cache_misses": 1,
            "cache_stale": 0,
            "oldest_cache_hit_seconds": None,
            "rate_limited": 0,
            "remaining": 50,
            "limit": 60,
            "retry_after": None,
        }
        assert capsys.readouterr() == ("", "")
