"""Tests for an `Invocation`'s client: what it sends, reports and caches, and
how long it lives."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner
from discogs_sdk import AuthMode, Discogs, DiscogsAPIError

import agent_discogs.client as client_module
from agent_discogs import cli, trace
from agent_discogs.client import Invocation
from agent_discogs.config import CACHE_TTL
from tests.conftest import (
    USER_AGENT,
    FakeKeychain,
    RealSdk,
    _tracks_fake,
)

_ALBUM = {"id": 1, "title": "Album"}

_CONSUMER = {"DISCOGS_CONSUMER_KEY": "k", "DISCOGS_CONSUMER_SECRET": "s"}
_ACCESS = {"DISCOGS_ACCESS_TOKEN": "a", "DISCOGS_ACCESS_TOKEN_SECRET": "b"}


class TestClient:
    """`Invocation.client()` with the real `Discogs` class; only HTTP is
    faked."""

    @pytest.fixture(autouse=True)
    def _real_client(
        self, real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch
    ) -> Iterator[None]:
        self.sdk = real_sdk
        self.cache_dir = real_sdk.cache_home / "agent-discogs"
        self.status = 200
        real_sdk.respond = lambda _request: httpx2.Response(self.status, json=_ALBUM)
        monkeypatch.setattr(trace, "_trace", trace.Trace())
        with Invocation() as self.invocation:
            yield

    def _events(self) -> list[tuple[str, int | None]]:
        return [(e.source, e.status_code) for e in trace._trace.events]

    def test_one_client_per_invocation(self) -> None:
        first = self.invocation.client()
        assert self.invocation.client() is first
        with Invocation() as other:
            assert other.client() is not first

    def test_building_it_opens_no_cache(self) -> None:
        self.invocation.client()
        assert not self.cache_dir.exists()
        assert self.sdk.sends == []

    def test_repeat_request_is_served_from_the_cache_dir(self) -> None:
        assert self.invocation.client().releases.get(1).title == "Album"
        assert self.invocation.client().releases.get(1).title == "Album"
        assert self.sdk.sends == ["/releases/1"]
        assert (self.cache_dir / "cache.db").is_file()

    def test_names_agent_discogs_in_the_user_agent(self) -> None:
        assert self.invocation.client().releases.get(1).title == "Album"
        assert self.sdk.user_agents == [USER_AGENT]

    def test_serves_what_a_client_with_another_user_agent_cached(self) -> None:
        # The SDK keys its cache without the User-Agent, so the entries a
        # client with the SDK's default cached stay valid.
        with client_module.Discogs(
            cache=True, cache_dir=self.cache_dir, cache_ttl=CACHE_TTL, max_retries=0
        ) as earlier:
            assert earlier.releases.get(1).title == "Album"
        assert self.sdk.user_agents[0] != USER_AGENT
        assert self.invocation.client().releases.get(1).title == "Album"
        assert self.sdk.sends == ["/releases/1"]

    def test_every_request_reaches_the_trace(self) -> None:
        for _ in range(2):  # the attribute read is what sends the lookup
            assert self.invocation.client().releases.get(1).title == "Album"
        assert self._events() == [("network", 200), ("cache", 200)]
        assert trace.sends() == 1

    def test_a_server_error_is_sent_once_without_sleeping(self) -> None:
        self.status = 503
        release = self.invocation.client().releases.get(1)
        with pytest.raises(DiscogsAPIError) as failure:
            _ = release.title
        assert failure.value.status_code == 503
        assert self.sdk.sends == ["/releases/1"]
        assert self._events() == [("network", 503)]
        assert self.sdk.sleeps == []


class TestCredentials:
    """Which credentials an invocation selects, and what selecting them
    costs."""

    @pytest.mark.parametrize("stored", [None, "stored-token"])
    @pytest.mark.parametrize(
        ("env", "mode"),
        [
            ({}, "none"),
            ({"DISCOGS_TOKEN": ""}, "none"),
            ({"DISCOGS_TOKEN": "t"}, "token"),
            ({"DISCOGS_TOKEN": "t", **_CONSUMER, **_ACCESS}, "token"),
            ({**_CONSUMER, **_ACCESS}, "oauth"),
            (_CONSUMER, "consumer"),
            ({**_CONSUMER, "DISCOGS_ACCESS_TOKEN": "a"}, "consumer"),
            ({"DISCOGS_CONSUMER_KEY": "k"}, "none"),
            (_ACCESS, "none"),
        ],
        ids=[
            "nothing",
            "empty token",
            "token",
            "token over OAuth",
            "OAuth",
            "consumer",
            "consumer with half an access token",
            "half a consumer",
            "access token alone",
        ],
    )
    def test_the_environment_then_the_stored_token(
        self,
        env: dict[str, str],
        mode: AuthMode,
        stored: str | None,
        fake_keychain: FakeKeychain,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        if stored:
            fake_keychain.stored = stored
        found = Invocation().credentials()
        uses_stored = mode == "none" and stored is not None
        assert found.mode == ("token" if uses_stored else mode)
        assert found.stored_token == (stored if uses_stored else None)
        # The Keychain is read only when the environment selects nothing.
        assert len(fake_keychain.calls) == (1 if mode == "none" else 0)

    @pytest.mark.parametrize(
        ("argv", "built"), [(["status"], 0), (["get", "release", "@r1"], 1)]
    )
    @pytest.mark.parametrize("stored", [False, True])
    def test_only_a_request_builds_an_http_client(
        self,
        argv: list[str],
        built: int,
        stored: bool,
        fake_keychain: FakeKeychain,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        if stored:
            fake_keychain.stored = "stored-token"
        else:
            monkeypatch.setenv("DISCOGS_TOKEN", "t")
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
        clients: list[httpx2.Client] = []
        build = httpx2.Client

        def _spy(**kwargs: Any) -> httpx2.Client:
            transport = httpx2.MockTransport(
                lambda _request: httpx2.Response(200, json=_ALBUM)
            )
            clients.append(build(transport=transport, **kwargs))
            return clients[-1]

        monkeypatch.setattr(httpx2, "Client", _spy)
        result = CliRunner().invoke(cli, argv)
        assert result.exit_code == 0, result.output
        assert len(clients) == built


class TestInvocationLifetime:
    """The client lives for one `cli` invocation, built from its environment."""

    @pytest.fixture(autouse=True)
    def _real_client(self, real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch) -> None:
        self.sdk = real_sdk
        self.monkeypatch = monkeypatch
        self.status = 200
        self.tokens: list[str] = []
        self.log: list[str] = []

        def _respond(request: httpx2.Request) -> httpx2.Response:
            self.tokens.append(request.headers["authorization"])
            return httpx2.Response(self.status, json=_ALBUM)

        real_sdk.respond = _respond

    def _log_closes(self) -> None:
        """Append `close` to `self.log` when a built client is closed."""
        build = client_module._build

        def _build(invocation: Invocation) -> Discogs:
            discogs = build(invocation)
            close = discogs.close

            def _close() -> None:
                self.log.append("close")
                close()

            self.monkeypatch.setattr(discogs, "close", _close)
            return discogs

        self.monkeypatch.setattr(client_module, "_build", _build)

    @pytest.mark.parametrize("fresh", [True, False])
    def test_the_next_invocation_reads_its_own_environment(self, fresh: bool) -> None:
        self.monkeypatch.setenv("DISCOGS_TOKEN", "token-A")
        assert CliRunner().invoke(cli, ["get", "release", "@r1"]).exit_code == 0
        dir_b = self.sdk.cache_home / "b"
        self.monkeypatch.setenv("DISCOGS_TOKEN", "token-B")
        self.monkeypatch.setenv("XDG_CACHE_HOME", str(dir_b))
        flags = ["--fresh"] if fresh else []
        result = CliRunner().invoke(cli, [*flags, "get", "release", "@r1"])
        assert result.exit_code == 0, result.output
        assert self.tokens == ["Discogs token=token-A", "Discogs token=token-B"]
        assert dir_b.exists() is not fresh  # --fresh opens no cache
        assert (dir_b / "agent-discogs" / "cache.db").is_file() is not fresh

    def test_a_stored_token_when_the_environment_has_none(
        self, fake_keychain: FakeKeychain
    ) -> None:
        self.monkeypatch.delenv("DISCOGS_TOKEN")
        fake_keychain.stored = "stored-token"
        for _ in range(2):
            result = CliRunner().invoke(
                cli, ["--fresh", "get", "release", "@r1", "@r2"]
            )
            assert result.exit_code == 0, result.output
        assert self.tokens == ["Discogs token=stored-token"] * 4
        # Read once per invocation, never per request.
        reads = [c for c in fake_keychain.calls if "find-generic-password" in c["argv"]]
        assert len(reads) == 2

    @pytest.mark.parametrize(("status", "exit_code"), [(200, 0), (404, 1)])
    def test_closed_when_the_invocation_ends(self, status: int, exit_code: int) -> None:
        self.status = status
        self._log_closes()
        result = CliRunner().invoke(cli, ["get", "release", "@r1"])
        assert result.exit_code == exit_code
        assert self.log == ["close"]

    def test_closed_on_keyboard_interrupt(self) -> None:
        def _interrupt(_request: httpx2.Request) -> httpx2.Response:
            raise KeyboardInterrupt

        self.sdk.respond = _interrupt
        self._log_closes()
        result = CliRunner().invoke(cli, ["get", "release", "@r1"])
        assert result.exit_code == 130
        assert self.log == ["close"]

    def test_status_builds_none(self) -> None:
        self._log_closes()
        assert CliRunner().invoke(cli, ["status"]).exit_code == 0
        assert (self.sdk.clients, self.log) == ([], [])

    @pytest.mark.parametrize(
        ("argv", "exit_code", "stdout", "stderr"),
        [
            (["--help"], 0, "Commands:", ""),
            (["completion", "zsh"], 0, "#compdef agent-discogs", ""),
            (
                ["get", "release", "@r1", "--full"],
                1,
                "",
                "✗ --full requires --json.\n",
            ),
        ],
        ids=["help", "completion", "rejected flag"],
    )
    def test_what_sends_nothing_reads_no_credentials(
        self,
        fake_keychain: FakeKeychain,
        argv: list[str],
        exit_code: int,
        stdout: str,
        stderr: str,
    ) -> None:
        self.monkeypatch.delenv("DISCOGS_TOKEN")
        fake_keychain.stored = "stored-token"
        result = CliRunner().invoke(cli, argv)
        assert (result.exit_code, result.stderr) == (exit_code, stderr)
        assert stdout in result.stdout
        assert bool(result.stdout) is bool(stdout)
        assert (fake_keychain.calls, self.sdk.clients) == ([], [])

    def test_closed_after_the_footer_and_panel(self) -> None:
        self._log_closes()
        self.monkeypatch.setattr(trace, "finish", lambda: self.log.append("finish"))
        result = CliRunner().invoke(cli, ["get", "release", "@r1"])
        assert result.exit_code == 0
        assert self.log == ["finish", "close"]


def test_a_failing_close_changes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    closes: list[str] = []

    def _run(close: object) -> tuple[int, str, str]:
        client = _tracks_fake(lambda: None)
        client.close = close
        monkeypatch.setattr(client_module, "_build", lambda _invocation: client)
        result = CliRunner().invoke(cli, ["tracks", "@r123"])
        return result.exit_code, result.stdout, result.stderr

    def _fail() -> None:
        closes.append("close")
        msg = "cannot close"
        raise OSError(msg)

    clean = _run(lambda: None)
    assert _run(_fail) == clean
    assert closes == ["close"]
    assert clean[0] == 0
