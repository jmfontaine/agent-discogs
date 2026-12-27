"""Tests for `--budget-json`: the machine-readable budget line on stderr,
checked against the requests the mock transport answered."""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner, Result

from agent_discogs.cli import cli
from tests.conftest import _FakeAPI

_PREFIX = "api-budget: "
_KEYS = [
    "requests",
    "cache_hits",
    "cache_misses",
    "cache_stale",
    "oldest_cache_hit_seconds",
    "rate_limited",
    "remaining",
    "limit",
    "retry_after",
]


class _Discogs:
    """Every release exists; each response reports one fewer request left
    this minute, from 59. A path in `throttled` is answered 429, with its
    Retry-After value (`None`: no header); a path in `down` fails to connect,
    one in `bare` answers without rate-limit headers, and one in `stopped`
    is interrupted (Ctrl-C) before its answer.
    An artist's releases are 300 rows, none credited Main, 100 a page, and
    the pages in `throttled_pages` are answered 429 with Retry-After 30."""

    def __init__(self) -> None:
        self.remaining = 60
        self.throttled: dict[str, str | None] = {}
        self.throttled_pages: set[int] = set()
        self.down: set[str] = set()
        self.bare: set[str] = set()
        self.stopped: set[str] = set()

    def __call__(self, path: str, params: dict[str, str]) -> object:
        if path in self.down:
            raise httpx2.ConnectError("refused")
        if path in self.stopped:
            raise KeyboardInterrupt
        self.remaining -= 1
        headers = {
            "X-Discogs-Ratelimit": "60",
            "X-Discogs-Ratelimit-Used": str(60 - self.remaining),
            "X-Discogs-Ratelimit-Remaining": str(self.remaining),
        }
        if path in self.bare:
            headers = {}
        page = int(params.get("page", 1))
        if path in self.throttled or (
            path.endswith("/releases") and page in self.throttled_pages
        ):
            after = self.throttled.get(path, "30")
            if after is not None:
                headers["Retry-After"] = after
            return httpx2.Response(429, json={}, headers=headers)
        if path.startswith("/artists/"):
            if path.endswith("/releases"):
                rows = [
                    {"id": i, "title": f"Row{i}", "type": "release", "role": "Remix"}
                    for i in range((page - 1) * 100, page * 100)
                ]
                pagination = {"page": page, "pages": 3, "items": 300}
                body: object = {"pagination": pagination, "releases": rows}
            else:
                body = {"id": 1, "name": "Artist"}
        else:
            release_id = int(path.rsplit("/", 1)[-1])
            body = {"id": release_id, "title": f"Release {release_id}"}
        return httpx2.Response(200, json=body, headers=headers)


@pytest.fixture
def discogs(monkeypatch: pytest.MonkeyPatch) -> tuple[_Discogs, _FakeAPI]:
    # The cache's clock, so that a hit is 0 seconds old however long a test takes.
    monkeypatch.setattr("time.monotonic", lambda: 1000.0)
    world = _Discogs()
    return world, _FakeAPI(monkeypatch, world)


def _run(*args: str) -> Result:
    return CliRunner().invoke(cli, ["--budget-json", *args])


def _summary(result: Result) -> dict[str, Any]:
    """The summary, which must be the last line of stderr."""
    lines = result.stderr.splitlines()
    assert lines[-1].startswith(_PREFIX), result.stderr
    assert sum(line.startswith(_PREFIX) for line in lines) == 1
    summary = json.loads(lines[-1].removeprefix(_PREFIX))
    assert list(summary) == _KEYS
    return summary


def _expected(**values: int | None) -> dict[str, int | None]:
    counts = {"requests": 0, "cache_hits": 0, "cache_misses": 0, "rate_limited": 0}
    unknown = ("oldest_cache_hit_seconds", "remaining", "limit", "retry_after")
    return counts | {"cache_stale": 0} | dict.fromkeys(unknown) | values


class TestCounts:
    def test_mixed_network_and_cache(self, discogs: tuple[_Discogs, _FakeAPI]) -> None:
        _, api = discogs
        CliRunner().invoke(cli, ["get", "release", "@r1"])
        result = _run("get", "release", "@r1", "@r2", "@r3", "--json")
        assert result.exit_code == 0
        assert len(api.sends) == 3
        assert _summary(result) == _expected(
            requests=2, cache_hits=1, oldest_cache_hit_seconds=0, remaining=57, limit=60
        )
        assert (
            result.stderr.splitlines()[0] == "api: 2 requests · 57/60 left this minute"
        )

    def test_stdout_and_exit_status_match_the_run_without_it(
        self, discogs: tuple[_Discogs, _FakeAPI]
    ) -> None:
        world, _ = discogs
        world.throttled["/releases/2"] = "30"
        argv = ["get", "release", "@r1", "@r2", "--json"]
        plain = CliRunner().invoke(cli, ["--fresh", *argv])
        world.remaining = 60
        result = _run("--debug", "--fresh", *argv)
        assert (result.exit_code, result.stdout) == (plain.exit_code, plain.stdout)
        assert plain.exit_code == 1
        assert _PREFIX not in plain.stderr
        assert "── debug" in result.stderr
        assert _summary(result) == _expected(
            requests=2, rate_limited=1, remaining=58, limit=60, retry_after=30
        )

    def test_a_failed_connection_is_a_request(
        self, discogs: tuple[_Discogs, _FakeAPI]
    ) -> None:
        world, api = discogs
        world.down.add("/releases/1")
        result = _run("get", "release", "@r1", "--json")
        assert result.exit_code == 1
        assert len(api.sends) == 1
        assert _summary(result) == _expected(requests=1)

    def test_a_cache_only_miss_sends_nothing(
        self, discogs: tuple[_Discogs, _FakeAPI]
    ) -> None:
        _, api = discogs
        result = _run("--cached", "get", "release", "@r1", "--json")
        assert result.exit_code == 1
        assert api.sends == []
        assert _summary(result) == _expected(cache_misses=1)

    def test_a_capped_scan(self, discogs: tuple[_Discogs, _FakeAPI]) -> None:
        _, api = discogs
        argv = ["get", "releases", "@a1", "--role", "Main", "--max-requests", "2"]
        result = _run(*argv, "--json")
        assert result.exit_code == 0
        assert json.loads(result.stdout)["pagination"]["stop_reason"] == "max_requests"
        assert len(api.sends) == 2
        assert _summary(result) == _expected(requests=2, remaining=58, limit=60)

    def test_a_cache_only_rerun_knows_no_allowance(
        self, discogs: tuple[_Discogs, _FakeAPI]
    ) -> None:
        _, api = discogs
        assert _summary(_run("get", "release", "@r1"))["remaining"] == 59
        result = _run("--cached", "get", "release", "@r1")
        assert result.exit_code == 0
        assert len(api.sends) == 1
        assert _summary(result) == _expected(cache_hits=1, oldest_cache_hit_seconds=0)

    @pytest.mark.usefixtures("discogs")
    def test_a_cache_hit_after_a_response_keeps_its_allowance(self) -> None:
        CliRunner().invoke(cli, ["get", "release", "@r2"])
        result = _run("get", "release", "@r1", "@r2")
        assert _summary(result) == _expected(
            requests=1, cache_hits=1, oldest_cache_hit_seconds=0, remaining=58, limit=60
        )

    def test_a_known_zero_survives_a_response_without_headers(
        self, discogs: tuple[_Discogs, _FakeAPI]
    ) -> None:
        world, _ = discogs
        world.remaining = 1
        world.bare.add("/releases/2")
        result = _run("get", "release", "@r1", "@r2")
        assert _summary(result) == _expected(requests=2, remaining=0, limit=60)

    def test_an_interrupted_stream_still_ends_with_its_summary(
        self, discogs: tuple[_Discogs, _FakeAPI]
    ) -> None:
        world, _ = discogs
        world.stopped.add("/releases/2")
        argv = ["get", "release", "@r1", "@r2", "@r3", "--jsonl"]
        plain = CliRunner().invoke(cli, ["--fresh", *argv])
        result = _run("--fresh", *argv)
        assert (result.exit_code, result.stdout) == (130, plain.stdout)
        assert [json.loads(line)["kind"] for line in result.stdout.splitlines()] == [
            "result",
            "incomplete",
            "incomplete",
        ]
        assert _summary(result)["requests"] == 1

    @pytest.mark.usefixtures("discogs")
    def test_no_request_no_summary(self) -> None:
        for argv in (["status"], ["skills"], ["get", "release", "@r1", "--limit", "5"]):
            result = _run(*argv)
            assert _PREFIX not in result.stderr, argv

    def test_one_ref_streams_with_its_summary(
        self, discogs: tuple[_Discogs, _FakeAPI]
    ) -> None:
        _, api = discogs
        result = _run("get", "release", "@r1", "--jsonl", "--progress")
        assert result.exit_code == 0
        assert [json.loads(line)["kind"] for line in result.stdout.splitlines()] == [
            "result"
        ]
        assert "progress 1/1 @r1: result" in result.stderr.splitlines()
        assert len(api.sends) == 1
        assert _summary(result) == _expected(requests=1, remaining=59, limit=60)

    @pytest.mark.parametrize(
        "argv", [["--jsonl", "get"], ["--progress", "--jsonl", "tracks"]]
    )
    def test_output_flags_before_the_command_never_suggest_it(
        self, discogs: tuple[_Discogs, _FakeAPI], argv: list[str]
    ) -> None:
        """`--budget-json` is valid where it was typed; the example names
        only the flags that move."""
        _, api = discogs
        result = _run(*argv, "@r1")
        assert result.exit_code == 2
        assert result.stdout == ""
        error = result.stderr.splitlines()[-1]
        assert error.startswith(f"Error: No such option '{argv[0]}'.")
        assert "'agent-discogs get release @r847868 --jsonl" in error
        assert "--budget-json" not in error
        assert _PREFIX not in result.stderr
        assert api.sends == []

    @pytest.mark.usefixtures("discogs")
    def test_after_the_command_it_is_a_usage_error(self) -> None:
        result = CliRunner().invoke(cli, ["get", "release", "@r1", "--budget-json"])
        assert result.exit_code == 2
        assert "agent-discogs --budget-json get" in result.stderr


class TestRetryAfter:
    @pytest.mark.parametrize(
        ("header", "expected"),
        [("30", 30), ("0.2", 1), ("0", 0), (None, None), ("soon", None)],
    )
    def test_a_rate_limit_error(
        self,
        discogs: tuple[_Discogs, _FakeAPI],
        header: str | None,
        expected: int | None,
    ) -> None:
        world, _ = discogs
        world.throttled["/releases/1"] = header
        result = _run("get", "release", "@r1", "--json")
        assert json.loads(result.stdout)["error"]["code"] == "rate_limited"
        assert _summary(result) == _expected(
            requests=1, rate_limited=1, remaining=59, limit=60, retry_after=expected
        )

    def test_a_partial_scan(self, discogs: tuple[_Discogs, _FakeAPI]) -> None:
        world, api = discogs
        world.throttled_pages.add(2)
        result = _run("get", "releases", "@a1", "--role", "Main", "--json")
        assert result.exit_code == 0
        assert json.loads(result.stdout)["pagination"]["stop_reason"] == "rate_limited"
        assert len(api.sends) == 2
        assert _summary(result) == _expected(
            requests=2, rate_limited=1, remaining=58, limit=60, retry_after=30
        )

    def test_the_latest_rate_limit_wins(
        self, discogs: tuple[_Discogs, _FakeAPI]
    ) -> None:
        """Several refs report their errors after the last one ran; the
        summary still gives the delay of the last 429 Discogs sent."""
        world, _ = discogs
        world.throttled |= {"/releases/1": "30", "/releases/2": "5"}
        argv = ["get", "release", "@r1", "@r2", "@r3"]
        assert _summary(_run(*argv))["retry_after"] == 5
        world.throttled |= {"/releases/1": "5", "/releases/2": None}
        assert _summary(_run("--fresh", *argv))["retry_after"] is None

    def test_a_later_success_keeps_the_delay(
        self, discogs: tuple[_Discogs, _FakeAPI]
    ) -> None:
        world, _ = discogs
        world.throttled["/releases/1"] = "30"
        result = _run("get", "release", "@r1", "@r2")
        assert _summary(result) == _expected(
            requests=2, rate_limited=1, remaining=58, limit=60, retry_after=30
        )
