"""`--wait`: the SDK's opt-in pacing, over the client an invocation builds, on a
clock the tests advance (a sleep advances it too)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner, Result
from discogs_sdk import _base_client

from agent_discogs.cli import cli
from tests.conftest import RealSdk, _continuation, json_error, text_error

Answer = Callable[[str, dict[str, str]], httpx2.Response]


def _answer(body: object, *, left: int = 59, **response: object) -> httpx2.Response:
    """A response whose rate-limit headers say `left` requests remain."""
    status = response.pop("status", 200)
    assert isinstance(status, int)
    headers = {"X-Discogs-Ratelimit": "60", "X-Discogs-Ratelimit-Remaining": str(left)}
    headers |= {k.replace("_", "-"): str(v) for k, v in response.items()}
    return httpx2.Response(status, json=body, headers=headers)


def _release(path: str) -> dict[str, object]:
    n = int(path.rpartition("/")[2])
    return {"id": n, "title": f"R{n}", "tracklist": []}


def _discography(params: dict[str, str]) -> dict[str, Any]:
    """300 rows, one in each 100 by role Main."""
    page = int(params["page"])
    rows = [
        {"id": n, "title": f"Row{n}", "type": "release"}
        | (
            {"role": "Main", "format": "LP"}
            if n % 100 == 50
            else {"role": "Remix", "format": "LP, Unofficial Release"}
        )
        for n in range((page - 1) * 100, page * 100)
    ]
    pages = {"page": page, "pages": 3, "items": 300, "per_page": 100}
    return {"pagination": pages, "releases": rows}


class Paced:
    """The CLI over `sdk`; `at` is when each request was sent, on a clock only
    a sleep advances."""

    def __init__(self, sdk: RealSdk, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 0.0
        self.at: list[tuple[str, float]] = []
        self.sleeps = sdk.sleeps
        self.answer: Answer = lambda path, _params: _answer(_release(path), left=0)
        self.interrupt = False

        def sleep(seconds: float) -> None:
            sdk.sleeps.append(seconds)
            if self.interrupt:
                raise KeyboardInterrupt
            self.now += seconds

        def respond(request: httpx2.Request) -> httpx2.Response:
            self.at.append((request.url.path, self.now))
            return self.answer(request.url.path, dict(request.url.params))

        monkeypatch.setattr("time.sleep", sleep)
        monkeypatch.setattr(_base_client, "_clock", lambda: self.now)
        sdk.respond = respond

    def run(self, argv: str) -> Result:
        self.at.clear()
        self.sleeps.clear()
        return CliRunner().invoke(cli, argv.split())


@pytest.fixture
def paced(real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch) -> Paced:
    return Paced(real_sdk, monkeypatch)


class TestSpentAllowance:
    """Every response says no request is left."""

    def test_the_next_cold_lookup_waits(self, paced: Paced) -> None:
        plain = paced.run("get release @r1 @r2 --json")
        assert paced.at == [("/releases/1", 0), ("/releases/2", 0)]
        assert paced.sleeps == []

        waited = paced.run("--fresh --wait get release @r1 @r2 --json")
        assert waited.exit_code == 0, waited.output
        assert paced.at == [("/releases/1", 0), ("/releases/2", 60)]
        assert paced.sleeps == [60]
        # stdout holds the command's data only, and a wait is no request.
        assert waited.stdout == plain.stdout
        assert waited.stderr.startswith("api: 2 requests")

    def test_a_cache_hit_does_not_wait(self, paced: Paced) -> None:
        paced.run("get release @r2")
        result = paced.run("--wait get release @r1 @r2 --json")
        assert result.exit_code == 0
        assert paced.at == [("/releases/1", 0)]
        assert paced.sleeps == []

    def test_a_cached_miss_does_not_wait(self, paced: Paced) -> None:
        result = paced.run("--cached --wait get release @r1 @r2 --json")
        assert result.exit_code == 1
        codes = [item["error"]["code"] for item in json.loads(result.stdout)]
        assert codes == ["cache_miss", "cache_miss"]
        assert (paced.at, paced.sleeps) == ([], [])

    @pytest.mark.parametrize("command", ["tracks @r1 @r2", "get stats @r1 @r2"])
    def test_a_request_the_cap_refuses_does_not_wait(
        self, paced: Paced, command: str
    ) -> None:
        result = paced.run(f"--wait {command} --max-requests 1 --json")
        assert result.exit_code == 0
        assert len(paced.at) == 1
        assert paced.sleeps == []
        assert "max_requests" in result.stdout

    @pytest.mark.parametrize("scan", ["get releases @a1 --role Main", "search x"])
    def test_a_scan_and_its_continuation(self, paced: Paced, scan: str) -> None:
        """The scan stops at its cap without waiting, and the command it
        prints keeps --wait."""

        def answer(path: str, params: dict[str, str]) -> httpx2.Response:
            if path == "/artists/1":
                return _answer({"id": 1, "name": "Band"}, left=0)
            body = _discography(params)
            if path == "/database/search":
                rows = body.pop("releases")
                body["results"] = [
                    r | {"format": r["format"].split(", ")} for r in rows
                ]
            return _answer(body, left=0)

        paced.answer = answer
        header = 1 if "@a1" in scan else 0
        limit = "--limit 100"
        result = paced.run(f"--wait {scan} {limit} --max-requests {1 + header}")
        assert result.exit_code == 0, result.output
        assert [when for _, when in paced.at] == [60.0 * n for n in range(1 + header)]
        assert len(paced.sleeps) == header
        assert "scan stopped at --max-requests" in result.stdout
        assert "Continue scan: " in result.stdout
        assert re.findall(r"Row\d+", result.stdout) == ["Row50"]
        continuation = _continuation(result)
        assert continuation[0] == "--wait"
        paced.now = 0.0
        resumed = paced.run(" ".join(continuation))
        assert resumed.exit_code == 0, resumed.output
        assert paced.at
        assert len(paced.sleeps) == len(paced.at) - 1
        assert re.findall(r"Row\d+", resumed.stdout)[0] == "Row150"

    def test_a_page_of_a_listing_keeps_wait(self, paced: Paced) -> None:
        paced.answer = lambda _path, params: _answer(
            {
                "pagination": {"page": 1, "pages": 3, "items": 300, "per_page": 5},
                "results": [{"id": 1, "type": "artist", "title": "Band"}],
            }
            | {"echo": params["page"]}
        )
        for flags in ("--wait", "--cached --wait", "--fresh --wait"):
            result = paced.run(f"{flags} search artist x")
            assert " ".join(_continuation(result)).startswith(f"{flags} search")

    def test_an_interrupted_wait_sends_nothing_more(self, paced: Paced) -> None:
        paced.interrupt = True
        result = paced.run("--wait get release @r1 @r2")
        assert result.exit_code == 130
        assert paced.at == [("/releases/1", 0)]
        assert "Traceback" not in result.stdout
        assert "Traceback" not in result.stderr
        result = paced.run("--fresh --wait get release @r1 @r2 --jsonl")
        assert result.exit_code == 130
        records = [json.loads(line) for line in result.stdout.splitlines()]
        assert [r["kind"] for r in records] == ["result", "incomplete"]
        assert records[1]["stop_reason"] == "interrupted"
        assert "Traceback" not in result.stderr
        assert len(paced.at) == 1

    def test_debug_shows_the_wait(self, paced: Paced) -> None:
        result = paced.run("--debug --wait get release @r1 @r2")
        assert "waiting 60.0s" in result.stderr
        assert "waiting" not in result.stdout

    def test_a_first_request_never_waits(self, paced: Paced) -> None:
        """Each command starts from nothing: what the one before was told is
        not known."""
        paced.run("--wait get release @r1")
        result = paced.run("--wait get release @r2")
        assert result.exit_code == 0
        assert (len(paced.at), paced.sleeps) == (1, [])


class TestFailures:
    @pytest.mark.parametrize(
        ("left", "headers", "wait"),
        [(0, {"Retry_After": 7}, 7), (12, {}, 60), (0, {"Retry_After": 900}, 60)],
    )
    def test_a_429_fails_its_ref_and_delays_the_next(
        self, paced: Paced, left: int, headers: dict[str, object], wait: float
    ) -> None:
        def answer(path: str, _params: dict[str, str]) -> httpx2.Response:
            if path == "/releases/1":
                body = {"message": "Too many."}
                return _answer(body, left=left, status=429, **headers)
            return _answer(_release(path))

        paced.answer = answer
        result = paced.run("--wait get release @r1 @r2 @r3 --json")
        assert result.exit_code == 1
        # The refused request is not sent again.
        assert [path for path, _ in paced.at] == [f"/releases/{n}" for n in (1, 2, 3)]
        assert [when for _, when in paced.at] == [0, wait, wait]
        first, second, _ = json.loads(result.stdout)
        assert first["error"]["code"] == "rate_limited"
        assert first["error"].get("retry_after") == headers.get("Retry_After")
        assert second["title"] == "R2"

    def test_a_429_partway_through_a_scan_keeps_its_rows(self, paced: Paced) -> None:
        def answer(_path: str, params: dict[str, str]) -> httpx2.Response:
            if params["page"] == "2":
                return _answer({"message": "No."}, left=0, status=429, Retry_After=9)
            return _answer(_discography(params))

        paced.answer = answer
        argv = "--wait get releases @a1 --role Main --json"
        result = paced.run(argv)
        assert result.exit_code == 0
        document = json.loads(result.stdout)
        assert [row["title"] for row in document["results"]] == ["Row50"]
        assert document["pagination"]["stop_reason"] == "rate_limited"
        assert (len(paced.at), paced.sleeps) == (2, [])

    @pytest.mark.parametrize("status", [500, 503])
    def test_a_server_error_is_not_retried(self, paced: Paced, status: int) -> None:
        paced.answer = lambda _path, _params: _answer(
            {"message": "Oops"}, status=status
        )
        result = paced.run("--wait get release @r1 --json")
        assert json_error(result)["status"] == status
        assert (len(paced.at), paced.sleeps) == (1, [])

    def test_a_failed_connection_is_not_retried(self, paced: Paced) -> None:
        def answer(_path: str, _params: dict[str, str]) -> httpx2.Response:
            raise httpx2.ConnectError("refused")

        paced.answer = answer
        assert "Connection error" in text_error(paced.run("--wait tracks @r1"))
        assert (len(paced.at), paced.sleeps) == (1, [])


def test_after_the_command_it_says_where_it_goes(paced: Paced) -> None:
    result = paced.run("get release @r1 --wait")
    assert result.exit_code == 2
    assert "'agent-discogs --wait get ...'" in result.stderr
    assert paced.at == []
