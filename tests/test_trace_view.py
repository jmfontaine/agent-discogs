"""Tests for the budget footer and the --debug panel."""

from __future__ import annotations

import io
import logging
import sys
from contextlib import nullcontext
from pathlib import Path

import pytest
from discogs_sdk import RateLimit, RequestEvent

from agent_discogs import trace_view
from agent_discogs.client import Invocation
from agent_discogs.trace import ScanNote, Trace
from agent_discogs.trace_view import (
    LOW_BUDGET,
    _CountingWriter,
    _tilde,
    render_footer,
    render_panel,
)
from tests.conftest import request_event


def _traced(*events: RequestEvent) -> Trace:
    trace = Trace()
    for event in events:
        trace.record(event)
    return trace


class TestRenderFooter:
    def test_no_events_is_silent(self) -> None:
        assert render_footer(Trace()) is None

    def test_only_cache_hits(self) -> None:
        events = [request_event(source="cache"), request_event(source="cache")]
        assert render_footer(_traced(*events)) == "api: 0 requests · cached"

    def test_cache_miss_reports_zero_spend(self) -> None:
        miss = request_event(
            source="miss", status_code=None, attempts=0, elapsed_ms=0.0
        )
        assert render_footer(_traced(miss)) == "api: 0 requests · cached"

    def test_transport_failure_counts_as_a_send(self) -> None:
        failed = request_event(status_code=None)
        ok = request_event(ratelimit=RateLimit(60, 2, 58))
        assert (
            render_footer(_traced(ok, failed))
            == "api: 2 requests · 58/60 left this minute"
        )

    def test_singular_and_plural(self) -> None:
        rl = RateLimit(60, 1, 59)
        one = [request_event(ratelimit=rl)]
        assert render_footer(_traced(*one)) == "api: 1 request · 59/60 left this minute"
        three = [request_event(ratelimit=RateLimit(60, 17, 43)) for _ in range(3)]
        assert (
            render_footer(_traced(*three)) == "api: 3 requests · 43/60 left this minute"
        )

    def test_budget_comes_from_last_network_event_with_headers(self) -> None:
        events = [
            request_event(ratelimit=RateLimit(60, 10, 50)),
            request_event(ratelimit=RateLimit(60, 11, 49)),
            request_event(ratelimit=None),  # documented "some exceptions" response
            request_event(source="cache"),
        ]
        assert (
            render_footer(_traced(*events))
            == "api: 3 requests · 49/60 left this minute"
        )

    def test_no_headers_at_all_is_a_bare_count(self) -> None:
        events = [request_event(), request_event()]
        assert render_footer(_traced(*events)) == "api: 2 requests"

    def test_warns_at_threshold_only(self) -> None:
        at = [request_event(ratelimit=RateLimit(60, 50, LOW_BUDGET))]
        above = [request_event(ratelimit=RateLimit(60, 49, LOW_BUDGET + 1))]
        assert render_footer(_traced(*at)) == (
            f"api: 1 request · {LOW_BUDGET}/60 left this minute"
            " ⚠ pause ~60s before uncached calls"
        )
        assert render_footer(_traced(*above)) == (
            f"api: 1 request · {LOW_BUDGET + 1}/60 left this minute"
        )

    def test_anonymous_limit_suggests_a_token(self) -> None:
        events = [request_event(ratelimit=RateLimit(25, 22, 3))]
        assert render_footer(_traced(*events)) == (
            "api: 1 request · 3/25 left this minute"
            " ⚠ set DISCOGS_TOKEN for 60/min, or pause ~60s"
        )


class TestCountingWriter:
    def test_counts_across_writes_and_forwards(self) -> None:
        target = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", newline="")
        writer = _CountingWriter(target)
        writer.write("hello\n")
        writer.write("wor")
        writer.write("ld\n\n")
        writer.flush()
        assert (writer.chars, writer.lines) == (13, 3)
        assert target.buffer.getvalue() == b"hello\nworld\n\n"
        # Other attributes are the target's: what click and print() read.
        assert writer.encoding == "cp1252"


class TestRenderPanel:
    def test_rows(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        cache_dir = tmp_path / ".cache" / "agent-discogs"
        cache_dir.mkdir(parents=True)
        (cache_dir / "cache.db").write_bytes(b"x" * 2048)
        (cache_dir / "cache.db-wal").write_bytes(b"x" * 1024)

        stdout = _CountingWriter(io.StringIO())
        stdout.write("a" * 842 + "\n" * 12)
        trace = Trace(
            events=[
                request_event(
                    url="https://api.discogs.com/database/search?q=nin&type=artist",
                    elapsed_ms=190.4,
                ),
                request_event(
                    url="https://api.discogs.com/masters/3719",
                    source="cache",
                    cache_age_seconds=480.9,
                ),
                request_event(
                    url="https://api.discogs.com/masters/3719/versions",
                    status_code=503,
                    elapsed_ms=8.0,
                ),
                # No response, so no row, and their paths do not widen the rest.
                request_event(
                    url="https://api.discogs.com/artists/3857/releases?sort=year&page=2",
                    status_code=None,
                ),
                request_event(
                    url="https://api.discogs.com/labels/647/releases?per_page=100&page=2",
                    source="miss",
                    status_code=None,
                    attempts=0,
                ),
            ],
            scans=[
                ScanNote(2, 200, 5, stop=None),
                ScanNote(3, 30, 1, stop="max_requests"),
                ScanNote(4, 400, 2, stop="rate_limited"),
            ],
        )
        panel = render_panel(
            trace, cache_dir=cache_dir, elapsed_ms=412.6, stdout=stdout
        )
        assert panel.splitlines() == [
            "── debug ───────────────────────────────────────────────",
            "total     413ms",
            "GET /database/search?q=nin&type=artist   200   190ms",
            "GET /masters/3719                        200   cache, 480s old",
            "GET /masters/3719/versions               503   8ms",
            "scan      2 API calls, 200 rows fetched, 5 kept, not capped",
            "scan      3 API calls, 30 rows fetched, 1 kept, stopped at --max-requests",
            "scan      4 API calls, 400 rows fetched, 2 kept, stopped by a 429",
            "cache     ~/.cache/agent-discogs  3.0 KB  ttl 6h",
            "output    854 chars, 12 lines, ≈213 tokens",
        ]

    def test_missing_cache_dir_and_no_output_counter(self, tmp_path: Path) -> None:
        panel = render_panel(
            Trace(), cache_dir=tmp_path / "missing" / "cache", elapsed_ms=0
        )
        lines = panel.splitlines()
        assert lines[1] == "total     0ms"
        assert lines[-1].startswith("cache     ")
        assert lines[-1].endswith("  0 B  ttl 6h")
        assert not any(line.startswith("output") for line in lines)

    def test_megabytes(self, tmp_path: Path) -> None:
        (tmp_path / "cache.db").write_bytes(b"\0" * (3 * 1024 * 1024 + 100_000))
        panel = render_panel(Trace(), cache_dir=tmp_path, elapsed_ms=0)
        assert "  3.1 MB  " in panel

    @pytest.mark.parametrize(
        ("error", "size"),
        [
            (PermissionError, "unknown"),
            (NotADirectoryError, "unknown"),
            # Gone since the glob: the other file's size is the total.
            (FileNotFoundError, "1.0 KB"),
        ],
    )
    def test_a_stat_failure(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        error: type[OSError],
        size: str,
    ) -> None:
        (tmp_path / "cache.db").write_bytes(b"x" * 2048)
        (tmp_path / "cache.db-wal").write_bytes(b"x" * 1024)
        real_stat = Path.stat

        def stat(self: Path, **kwargs: bool) -> object:
            if self.name == "cache.db":
                raise error(str(self))
            return real_stat(self, **kwargs)

        monkeypatch.setattr(Path, "stat", stat)
        panel = render_panel(Trace(), cache_dir=tmp_path, elapsed_ms=0)
        expected = f"cache     {_tilde(tmp_path)}  {size}  ttl 6h"
        assert panel.splitlines()[-1] == expected


class TestReport:
    @pytest.mark.parametrize("fails", [False, True])
    def test_debug_gives_stdout_and_the_sdk_logger_back(
        self, monkeypatch: pytest.MonkeyPatch, fails: bool
    ) -> None:
        def _broken(*_args: object, **_kwargs: object) -> str:
            raise ValueError("panel")

        if fails:
            monkeypatch.setattr(trace_view, "render_panel", _broken)
        target = io.StringIO()
        monkeypatch.setattr("sys.stdout", target)
        monkeypatch.setattr("sys.stderr", io.StringIO())
        logger = logging.getLogger("discogs_sdk")
        level = logger.level
        report = trace_view.Report(Invocation(), debug=True)
        print("counted")
        assert sys.stdout is not target
        with pytest.raises(ValueError, match="panel") if fails else nullcontext():
            report.finish()
        assert sys.stdout is target
        assert target.getvalue() == "counted\n"
        assert (logger.handlers, logger.level) == ([], level)
