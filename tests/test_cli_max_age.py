"""CLI tests for `--max-age`: what is reused, fetched and stored at each age,
over the real client and its SQLite cache, on a clock the tests set."""

from __future__ import annotations

import json
import shlex
import sqlite3
from pathlib import Path
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner, Result

from agent_discogs.cli import cli
from agent_discogs.client import Invocation
from tests.conftest import RealSdk

_MINUTE = 60
_RELEASE = "/releases/352665"
_SUGGESTIONS = "/marketplace/price_suggestions/352665"
_STATS = "/marketplace/stats/352665"
_PRICE = ("price", "@r352665")


class Shop:
    """A clock, and a release whose price grows by 1 with each request answered,
    so each answer shows when it was fetched. A path in `failing` is answered
    with that status, and `rows` releases are listed for any artist."""

    def __init__(self, sdk: RealSdk, monkeypatch: pytest.MonkeyPatch) -> None:
        self.sdk = sdk
        self.now = 1_700_000_000.0
        self.failing: dict[str, int] = {}
        self.rows = 7
        self.answered = 0
        monkeypatch.setattr("time.time", lambda: self.now)
        sdk.respond = self._respond

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path in self.failing:
            return httpx2.Response(self.failing[path], json={"message": "no"})
        self.answered += 1
        amount = {"currency": "EUR", "value": float(self.answered)}
        if path.startswith("/marketplace/price"):
            body: dict[str, Any] = {"Mint (M)": amount}
        elif path.startswith("/marketplace/stats"):
            body = {"num_for_sale": self.answered, "lowest_price": amount}
        elif path.endswith("/releases"):
            body = {
                "pagination": {"page": 1, "pages": 2, "items": self.rows},
                "releases": [
                    {"id": n, "title": f"T{n}", "type": "release", "role": "Main"}
                    for n in range(1, 6)
                ],
            }
        else:
            number = int(path.rsplit("/", 1)[-1])
            title = f"Title {self.answered}"
            body = {"id": number, "title": title, "name": title}
        return httpx2.Response(200, json=body)

    def run(self, *args: str) -> tuple[Result, list[str]]:
        """The result of one command and the paths it sent."""
        start = len(self.sdk.sends)
        result = CliRunner().invoke(cli, list(args))
        return result, self.sdk.sends[start:]

    def budget(self, *args: str) -> tuple[Result, dict[str, Any]]:
        result, _ = self.run("--budget-json", *args)
        return result, json.loads(result.stderr.splitlines()[-1].partition(" ")[2])

    def store(self, path: str, age: float) -> None:
        """Put the answer for `path` in the cache, `age` seconds before now."""
        now = self.now
        self.now -= age
        with Invocation() as invocation:
            release = invocation.client().releases.get(int(path.rsplit("/", 1)[-1]))
            if path.startswith("/marketplace/price"):
                _ = release.price_suggestions.get().conditions
            elif path.startswith("/marketplace/stats"):
                _ = release.marketplace_stats.get().num_for_sale
            else:
                _ = release.id
        self.now = now

    def forget_storage_times(self) -> None:
        """Leave every entry of unknown age, as an earlier version did."""
        with sqlite3.connect(self.sdk.cache_home / "agent-discogs/cache.db") as db:
            assert db.execute("UPDATE cache_entries SET stored_at = NULL").rowcount
        db.close()


@pytest.fixture
def shop(real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch) -> Shop:
    return Shop(real_sdk, monkeypatch)


@pytest.fixture
def aged(shop: Shop) -> Shop:
    """The three responses of one price lookup, at 2, 8 and 25 minutes."""
    for path, minutes in ((_RELEASE, 2), (_SUGGESTIONS, 8), (_STATS, 25)):
        shop.store(path, minutes * _MINUTE)
    shop.sdk.sends.clear()
    return shop


def _count(result: Result) -> int:
    """The copies for sale a `price --json` reports: which stats it read."""
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)["market"]["for_sale"]


class TestEachLookup:
    def test_only_the_response_past_the_limit_is_fetched(self, aged: Shop) -> None:
        result, budget = aged.budget("--max-age", "10m", *_PRICE)
        assert result.exit_code == 0, result.output
        assert aged.sdk.sends == [_STATS]
        found = (budget["requests"], budget["cache_hits"], budget["cache_misses"])
        assert found == (1, 2, 0)
        assert budget["cache_stale"] == 1
        assert budget["oldest_cache_hit_seconds"] == 8 * _MINUTE
        assert "For sale: 4 " in result.stdout  # the fourth answer, not the third

        # The replacement is stored: every reader finds it.
        again, budget = aged.budget("--max-age", "10m", *_PRICE)
        assert again.stdout == result.stdout
        assert (budget["requests"], budget["cache_stale"]) == (0, 0)
        assert aged.run(*_PRICE)[0].stdout == result.stdout
        assert aged.sdk.sends == [_STATS]

    def test_without_a_limit_everything_unexpired_is_reused(self, aged: Shop) -> None:
        result, budget = aged.budget(*_PRICE)
        assert "For sale: 3 " in result.stdout
        assert aged.sdk.sends == []
        assert (budget["cache_hits"], budget["cache_stale"]) == (3, 0)
        assert budget["oldest_cache_hit_seconds"] == 25 * _MINUTE

    @pytest.mark.parametrize(
        ("age", "sent"),
        [(600, []), (600.5, [_RELEASE]), (601, [_RELEASE])],
        ids=["at the limit", "just above", "above"],
    )
    @pytest.mark.parametrize("limit", ["600s", "10m"])
    def test_the_limit_itself_qualifies(
        self, shop: Shop, age: float, sent: list[str], limit: str
    ) -> None:
        shop.store(_RELEASE, age)
        shop.sdk.sends.clear()
        _, sends = shop.run("--max-age", limit, "get", "release", "@r352665")
        assert sends == sent

    def test_an_entry_of_unknown_age_is_replaced(self, shop: Shop) -> None:
        argv = ("get", "release", "@r352665")
        shop.store(_RELEASE, 0)
        shop.forget_storage_times()
        result, budget = shop.budget(*argv)
        assert "Title 1" in result.stdout
        assert (budget["cache_hits"], budget["cache_stale"]) == (1, 0)
        assert budget["oldest_cache_hit_seconds"] is None
        result, budget = shop.budget("--max-age", "6h", *argv)
        assert "Title 2" in result.stdout
        assert (budget["requests"], budget["cache_stale"]) == (1, 1)
        assert shop.run("--max-age", "6h", *argv)[1] == []

    def test_an_expired_or_missing_entry_is_no_age_rejection(self, shop: Shop) -> None:
        shop.store(_RELEASE, 6 * 60 * _MINUTE)
        for path in (_RELEASE, "/releases/1"):
            ref = path.rsplit("/", 1)[-1]
            _, budget = shop.budget("--max-age", "24h", "get", "release", f"@r{ref}")
            assert (budget["requests"], budget["cache_stale"]) == (1, 0)
            assert budget["oldest_cache_hit_seconds"] is None

    def test_a_header_lookup_and_a_page_are_checked_apart(self, shop: Shop) -> None:
        argv = ("get", "releases", "@a3857")
        shop.now -= 20 * _MINUTE
        assert shop.run(*argv)[1] == ["/artists/3857", "/artists/3857/releases"]
        shop.now += 15 * _MINUTE
        assert shop.run("--max-age", "10m", "get", "artist", "@a3857")[1] == [
            "/artists/3857"
        ]
        shop.now += 5 * _MINUTE
        result, sends = shop.run("--max-age", "10m", *argv)
        assert sends == ["/artists/3857/releases"]
        assert 'Releases by @a3857 "Title 3"' in result.stdout


class TestFailures:
    @pytest.mark.parametrize("status", [429, 500])
    def test_a_failed_refresh_never_shows_the_old_answer(
        self, aged: Shop, status: int
    ) -> None:
        aged.failing[_STATS] = status
        result, budget = aged.budget("--max-age", "10m", *_PRICE, "--json")
        assert result.exit_code == 1
        assert set(json.loads(result.stdout)) == {"error"}
        assert (budget["requests"], budget["cache_stale"]) == (1, 1)
        # The rejected entry stays for a reader that accepts it.
        assert _count(aged.run(*_PRICE, "--json")[0]) == 3

    def test_cached_sends_nothing_and_keeps_the_entry(self, aged: Shop) -> None:
        result, budget = aged.budget("--cached", "--max-age", "10m", *_PRICE)
        assert result.exit_code == 1
        assert result.stdout == ""
        assert result.stderr.startswith(f"✗ Not cached: GET {_STATS}\n")
        assert aged.sdk.sends == []
        assert (budget["cache_misses"], budget["cache_stale"]) == (1, 1)
        assert _count(aged.run("--cached", *_PRICE, "--json")[0]) == 3

    def test_a_cached_response_of_unknown_age_is_a_miss(self, shop: Shop) -> None:
        shop.store(_RELEASE, 0)
        shop.forget_storage_times()
        argv = ("--cached", "--max-age", "1h", "get", "release", "@r352665")
        assert shop.budget(*argv)[1]["cache_stale"] == 1
        # A cold miss is no age rejection.
        assert shop.budget(*argv[:-1], "@r1")[1]["cache_stale"] == 0
        assert shop.sdk.sends == [_RELEASE]

    def test_a_cap_counts_only_what_is_sent(self, shop: Shop) -> None:
        for number, minutes in ((1, 5), (2, 20), (3, 5), (4, 20)):
            shop.store(f"/releases/{number}", minutes * _MINUTE)
        shop.sdk.sends.clear()
        argv = ("--max-age", "10m", "get", "release", "@r1", "@r2", "@r3", "@r4")
        result, sends = shop.run(*argv, "--max-requests", "1")
        assert sends == ["/releases/2"]
        assert "Stopped at --max-requests 1: input 4 of 4, @r4" in result.stdout
        assert "Title 4" not in result.stdout  # what the cache held for @r4
        assert "raise" not in result.stdout  # the rest of the refs is the way on
        # Run again, it goes on from what the first run stored.
        assert shop.run(*argv, "--max-requests", "1")[1] == ["/releases/4"]

    def test_a_cap_on_one_ref_says_when_a_rerun_helps(self, shop: Shop) -> None:
        argv = ("--max-age", "30s", "get", "stats", "@r352665", "--max-requests", "1")
        result, sends = shop.run(*argv)
        assert sends == [_RELEASE]
        assert result.stdout.endswith(
            "is unfinished. Run the command again while the responses already read "
            "are cached and within --max-age 30s. If it stops here again, raise "
            "--max-requests.\n"
        )
        shop.now += 31
        assert shop.run(*argv)[1] == [_RELEASE]
        shop.now += 30
        assert shop.run(*argv)[1] == [_STATS]


class TestFlag:
    @pytest.mark.parametrize(
        "value",
        [
            *("", "10", "m", "-10m", "+10m", "1.5h", "10 m", "10M", "1h30m", "1d"),
            *("٣m", "10m\n", "9" * 5000 + "s", "inf", "nan"),
        ],
    )
    def test_a_malformed_duration_is_refused(self, shop: Shop, value: str) -> None:
        result, sends = shop.run("--max-age", value, *_PRICE)
        assert result.exit_code == 2
        assert "a whole number and a unit: 30s, 10m or 1h" in result.stderr
        assert sends == []

    def test_every_value_is_checked_and_the_last_one_wins(self, shop: Shop) -> None:
        for values in (("-1m", "10m"), ("10m", "-1m")):
            flags = [word for value in values for word in ("--max-age", value)]
            result, sends = shop.run(*flags, *_PRICE)
            assert result.exit_code == 2
            assert "'-1m' is not a duration" in result.stderr
            assert sends == []
        shop.store(_RELEASE, 5 * _MINUTE)
        shop.sdk.sends.clear()
        argv = ("get", "release", "@r352665")
        assert shop.run("--max-age", "1m", "--max-age", "10m", *argv)[1] == []
        assert shop.run("--max-age", "10m", "--max-age", "1m", *argv)[1] == [_RELEASE]

    def test_it_excludes_fresh(self, shop: Shop) -> None:
        for flags in (["--fresh", "--max-age", "1h"], ["--max-age", "1h", "--fresh"]):
            result, sends = shop.run(*flags, *_PRICE)
            assert result.exit_code == 2
            assert "--fresh and --max-age are mutually exclusive" in result.stderr
            assert sends == []

    def test_a_continuation_keeps_it_as_typed(self, shop: Shop) -> None:
        argv = ("get", "releases", "@a3857")
        shop.run(*argv)
        shop.now += 20 * _MINUTE
        result, _ = shop.run("--max-age", "10m", *argv)
        line = next(
            text for text in result.stdout.splitlines() if text.startswith("Next page:")
        )
        words = shlex.split(line.partition(": ")[2])
        assert words == [
            *("agent-discogs", "--max-age", "10m"),
            *("get", "releases", "@a3857", "--page", "2"),
        ]
        shop.store("/releases/1", 0)
        _, budget = shop.budget(*words[1:])
        assert budget["cache_stale"] == 0

    def test_fresh_still_neither_reads_nor_stores(self, aged: Shop) -> None:
        assert _count(aged.run("--fresh", *_PRICE, "--json")[0]) == 5
        assert _count(aged.run("--cached", *_PRICE, "--json")[0]) == 3


def test_debug_shows_the_age_of_each_hit(aged: Shop) -> None:
    result, _ = aged.run("--debug", "--max-age", "10m", *_PRICE)
    rows = [r for r in result.stderr.splitlines() if r.startswith("GET ")]
    ends = {row.split()[1].split("?")[0]: row.split("200", 1)[1] for row in rows}
    assert ends[_RELEASE].strip() == "cache, 120s old"
    assert ends[_SUGGESTIONS].strip() == "cache, 480s old"
    assert "cache" not in ends[_STATS]
    aged.forget_storage_times()
    result, _ = aged.run("--debug", *_PRICE)
    assert result.stderr.count("cache, age unknown") == 3
    assert result.stdout == aged.run(*_PRICE)[0].stdout


@pytest.mark.parametrize("argv", [["status"], ["profile", "show"], ["cache", "clear"]])
def test_what_reads_no_response_takes_it(shop: Shop, argv: list[str]) -> None:
    result, sends = shop.run("--max-age", "10m", *argv)
    assert (result.exit_code, sends) == (0, [])


def test_a_resumed_run_keeps_its_limit(shop: Shop, tmp_path: Path) -> None:
    argv = ("get", "release", "@r1", "--jsonl", "--resume", str(tmp_path / "run"))
    assert shop.run("--max-age", "10m", *argv)[0].exit_code == 0
    assert shop.run("--max-age", "10m", *argv)[1] == []
    result, sends = shop.run(*argv)
    assert result.exit_code == 1
    assert "its options differ (--max-age)" in result.stdout
    assert sends == []
