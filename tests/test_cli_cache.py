"""Tests for the `cache` command and the `--cached` / `--fresh` cache flags."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest
from click.testing import CliRunner
from discogs_sdk import (
    CacheMissError,
)

from agent_discogs.cli import cli
from tests.conftest import (
    RealSdk,
    _tracks_fake,
    fake,
    fake_model,
    no_home,
    report_request,
    request_event,
)


class TestCacheCommand:
    def test_cache_clear(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "agent_discogs.client._build",
            lambda _invocation: fake(clear_cache=lambda: None),
        )
        result = CliRunner().invoke(cli, ["cache", "clear"])
        assert result.exit_code == 0
        assert "Cache cleared" in result.stdout

    def test_cache_help(self) -> None:
        result = CliRunner().invoke(cli, ["cache", "--help"])
        assert result.exit_code == 0
        assert "clear" in result.stdout


class _CacheScope:
    """Stand-in for `cache_only()` / `no_cache()`: records enter and exit."""

    def __init__(self, log: list[str], name: str) -> None:
        self.log, self.name = log, name

    def __call__(self) -> _CacheScope:
        return self

    def __enter__(self) -> None:
        self.log.append(f"enter {self.name}")

    def __exit__(self, *_exc: object) -> None:
        self.log.append(f"exit {self.name}")


class TestCacheFlags:
    @pytest.fixture(autouse=True)
    def _scoped_client(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A real invocation over a fake client, so the cache scope is entered
        the way a real run enters it."""
        self.log: list[str] = []
        self.scoped = _tracks_fake(lambda: self.log.append("request"))
        self.scoped.cache_only = _CacheScope(self.log, "cache_only")
        self.scoped.no_cache = _CacheScope(self.log, "no_cache")
        self.scoped.close = lambda: None
        monkeypatch.setattr(
            "agent_discogs.client._build", lambda _invocation: self.scoped
        )

    def test_both_flags_is_a_usage_error(self) -> None:
        result = CliRunner().invoke(cli, ["--cached", "--fresh", "status"])
        assert result.exit_code == 2
        assert "--cached and --fresh are mutually exclusive." in result.stderr
        assert self.log == []

    def test_flag_after_the_command_names_its_place(self) -> None:
        result = CliRunner().invoke(cli, ["cache", "--fresh"])
        assert result.exit_code == 2
        assert result.stdout == ""
        assert result.stderr.endswith(
            "\n\nError: No such option '--fresh'. It is a global option: put it"
            " before the command, as in 'agent-discogs --fresh cache ...'.\n"
        )
        assert self.log == []

    def test_scope_waits_for_a_client(self) -> None:
        result = CliRunner().invoke(cli, ["--cached", "status"])
        assert result.exit_code == 0
        assert self.log == []

    def test_cached_wraps_the_whole_command(self) -> None:
        result = CliRunner().invoke(cli, ["--cached", "tracks", "@r123", "@r456"])
        assert result.exit_code == 0
        assert self.log == [
            "enter cache_only",
            "request",
            "request",
            "exit cache_only",
        ]

    def test_fresh_wraps_the_whole_command(self) -> None:
        result = CliRunner().invoke(cli, ["--fresh", "tracks", "@r123", "@r456"])
        assert result.exit_code == 0
        assert self.log == ["enter no_cache", "request", "request", "exit no_cache"]

    def test_cache_miss_is_a_per_ref_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        price = fake_model(conditions={"Mint (M)": fake(value=50.0, currency="USD")})
        stats = fake_model(num_for_sale=10, lowest_price=None)

        def _get(release_id: int) -> object:
            if release_id == 1:
                raise CacheMissError("GET", "https://api.discogs.com/releases/1")
            report_request(request_event(source="cache", attempts=0))
            return fake(
                id=release_id,
                title=f"R{release_id}",
                price_suggestions=fake(get=lambda: price),
                marketplace_stats=fake(get=lambda: stats),
            )

        monkeypatch.setattr(self.scoped.releases, "get", _get)
        result = CliRunner().invoke(cli, ["--cached", "price", "@r10", "@r1", "@r20"])
        assert result.exit_code == 1
        out = result.stdout
        markers = [
            'Price Guide: @r10 "R10"',
            "✗ Not cached: GET /releases/1\n  Rerun without --cached",
            'Price Guide: @r20 "R20"',
        ]
        positions = [out.index(m) for m in markers]
        assert positions == sorted(positions)
        assert result.stderr == "api: 0 requests · cached\n"

        result = CliRunner().invoke(
            cli, ["--cached", "price", "--json", "@r10", "@r1", "@r20"]
        )
        assert result.exit_code == 1
        items = json.loads(result.stdout)
        assert [i.get("ref") for i in items] == ["@r10", "@r1", "@r20"]
        assert items[1]["error"]["code"] == "cache_miss"
        assert items[1]["error"]["message"] == "Not cached: GET /releases/1"


_HOUR = 3600.0


class TestCacheLifetime:
    """How long a response is reused, by the real client over its SQLite cache
    and a clock the test sets. The n-th response sent is titled `v<n>`, so a
    title tells a cached answer from a new one."""

    @pytest.fixture(autouse=True)
    def _real_client(self, real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = self.start = 1_800_000_000.0
        monkeypatch.setattr("time.time", lambda: self.now)
        real_sdk.respond = lambda _request: httpx2.Response(
            200, json={"id": 1, "title": f"v{len(real_sdk.sends)}"}
        )
        self.sdk = real_sdk

    def _title(self, *flags: str, command: tuple[str, ...] = ("get", "release")) -> str:
        """The title a command answers with, or its error's code."""
        result = CliRunner().invoke(cli, [*flags, *command, "@r1", "--json"])
        document = json.loads(result.stdout)
        if result.exit_code:
            return document["error"]["code"]
        return document["title"]

    def test_a_response_is_reused_for_six_hours_from_storage(self) -> None:
        assert self._title() == "v1"
        self.now = self.start + _HOUR
        assert self._title() == "v1"
        assert self._title(command=("tracks",)) == "v1"  # another command's read
        self.now = self.start + 6 * _HOUR - 1
        assert self._title() == "v1"
        assert self._title("--cached") == "v1"
        assert len(self.sdk.sends) == 1

        # The reads above did not extend it.
        self.now = self.start + 6 * _HOUR
        assert self._title("--cached") == "cache_miss"
        assert len(self.sdk.sends) == 1
        assert self._title() == "v2"

        self.now += 6 * _HOUR - 1
        assert self._title() == "v2"
        assert len(self.sdk.sends) == 2
        self.now += 1
        assert self._title("--cached") == "cache_miss"

    def test_an_entry_stored_for_an_hour_keeps_its_expiry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with monkeypatch.context() as earlier_version:
            earlier_version.setattr("agent_discogs.client.CACHE_TTL", _HOUR)
            assert self._title() == "v1"
        self.now = self.start + _HOUR - 1
        assert self._title() == "v1"
        self.now = self.start + _HOUR
        assert self._title("--cached") == "cache_miss"
        assert self._title() == "v2"
        assert len(self.sdk.sends) == 2

    def test_fresh_leaves_the_cached_response_and_clear_removes_it(self) -> None:
        assert self._title() == "v1"
        assert self._title("--fresh") == "v2"
        assert self._title() == "v1"
        assert CliRunner().invoke(cli, ["cache", "clear"]).exit_code == 0
        assert self._title("--cached") == "cache_miss"
        assert len(self.sdk.sends) == 2


def test_a_normal_read_sends_only_what_the_cache_lacks(real_sdk: RealSdk) -> None:
    def _release(request: httpx2.Request) -> httpx2.Response:
        release_id = int(request.url.path.rsplit("/", 1)[-1])
        return httpx2.Response(200, json={"id": release_id, "title": "Sides"})

    real_sdk.respond = _release
    assert CliRunner().invoke(cli, ["get", "release", "@r1"]).exit_code == 0
    both = ["get", "release", "@r1", "@r2", "--json"]

    # From the same cache, which holds @r1 only: --cached sends nothing.
    cached = CliRunner().invoke(cli, ["--cached", *both])
    assert cached.exit_code == 1
    hit, miss = json.loads(cached.stdout)
    assert (hit["ref"], miss["ref"]) == ("@r1", "@r2")
    assert miss["error"]["code"] == "cache_miss"
    assert real_sdk.sends == ["/releases/1"]

    normal = CliRunner().invoke(cli, both)
    assert normal.exit_code == 0, normal.output
    assert [release["ref"] for release in json.loads(normal.stdout)] == ["@r1", "@r2"]
    assert real_sdk.sends == ["/releases/1", "/releases/2"]

    # What the normal read fetched is cached; --fresh sends both again.
    assert CliRunner().invoke(cli, ["--cached", *both]).exit_code == 0
    assert CliRunner().invoke(cli, ["--fresh", *both]).exit_code == 0
    assert real_sdk.sends[2:] == ["/releases/1", "/releases/2"]


_NOWHERE = (
    "Cache error: could not locate the cache: there is no home directory and "
    "XDG_CACHE_HOME is not an absolute path"
)
_SET_XDG = (
    "Set XDG_CACHE_HOME to an absolute path (export XDG_CACHE_HOME=/path/to/cache)."
)


class TestNoHomeDirectory:
    """No home directory, and XDG_CACHE_HOME unset or relative: the cache has
    no location. What needs no cache still works; what needs it says what to
    set."""

    @pytest.fixture(autouse=True, params=["unset", "relative"])
    def _real_client(
        self,
        request: pytest.FixtureRequest,
        real_sdk: RealSdk,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        if request.param == "unset":
            monkeypatch.delenv("XDG_CACHE_HOME")
        else:
            monkeypatch.setenv("XDG_CACHE_HOME", "relative/cache")
        monkeypatch.setattr(Path, "home", no_home)
        real_sdk.respond = lambda _request: httpx2.Response(
            200, json={"id": 1, "title": "Sides"}
        )
        self.sdk = real_sdk

    def test_status_shows_an_unknown_cache(self) -> None:
        result = CliRunner().invoke(cli, ["status"])
        assert result.exit_code == 0, result.output
        assert result.stdout.splitlines()[2] == (
            "Cache: unknown (no home directory) (6h TTL)"
        )

    def test_a_fresh_read_works(self) -> None:
        result = CliRunner().invoke(cli, ["--fresh", "get", "release", "@r1"])
        assert result.exit_code == 0, result.output
        assert result.stdout.startswith('@r1 [release] "Sides"')
        assert self.sdk.sends == ["/releases/1"]

    def test_a_backup_needs_no_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("DISCOGS_TOKEN", "fake")
        self.sdk.respond = lambda request: httpx2.Response(
            200,
            json={"id": 1, "username": "me"}
            if request.url.path == "/oauth/identity"
            else {"pagination": {"page": 1, "pages": 1, "items": 0}, "wants": []},
        )
        result = CliRunner().invoke(
            cli, ["backup", "wantlist", "--output", str(tmp_path / "out")]
        )
        assert result.exit_code == 0, result.output
        assert result.stdout.startswith("Wantlist: 0 wants saved to ")

    @pytest.mark.parametrize(
        ("flags", "hint"),
        [([], f"{_SET_XDG} --fresh skips the cache."), (["--cached"], _SET_XDG)],
        ids=["no flag", "cached"],
    )
    def test_a_read_that_needs_the_cache(self, flags: list[str], hint: str) -> None:
        result = CliRunner().invoke(cli, [*flags, "get", "release", "@r1"])
        assert result.exit_code == 1
        assert result.stdout == ""
        assert result.stderr == f"✗ {_NOWHERE}\n  {hint}\n"
        result = CliRunner().invoke(cli, [*flags, "get", "release", "@r1", "--json"])
        assert result.exit_code == 1
        assert json.loads(result.stdout) == {
            "error": {"code": "cache_error", "message": _NOWHERE, "hint": hint}
        }
        assert self.sdk.sends == []

    @pytest.mark.parametrize("flags", [[], ["--fresh"], ["--cached"]])
    def test_cache_clear_fails(self, flags: list[str]) -> None:
        result = CliRunner().invoke(cli, [*flags, "cache", "clear"])
        assert result.exit_code == 1
        assert result.stdout == ""
        assert result.stderr == f"✗ {_NOWHERE}\n  {_SET_XDG}\n"
        result = CliRunner().invoke(cli, [*flags, "cache", "clear", "--json"])
        assert result.exit_code == 1
        assert json.loads(result.stdout)["error"]["code"] == "cache_error"


def test_fresh_cache_clear_purges_the_cache(real_sdk: RealSdk) -> None:
    real_sdk.respond = lambda _request: httpx2.Response(
        200, json={"id": 1, "title": "Sides"}
    )
    assert CliRunner().invoke(cli, ["get", "release", "@r1"]).exit_code == 0
    hit = CliRunner().invoke(cli, ["--cached", "get", "release", "@r1"])
    assert hit.exit_code == 0, hit.output
    result = CliRunner().invoke(cli, ["--fresh", "cache", "clear"])
    assert result.exit_code == 0, result.output
    assert result.stdout == "Cache cleared.\n"
    miss = CliRunner().invoke(cli, ["--cached", "get", "release", "@r1"])
    assert miss.exit_code == 1
    assert miss.stderr.startswith("✗ Not cached: GET /releases/1\n")
    assert real_sdk.sends == ["/releases/1"]
