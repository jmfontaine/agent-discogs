"""Tests for `stored_token`, called by a caller that is no CLI command.
`test_cli_auth.py` covers what the CLI makes of it."""

from __future__ import annotations

import httpx2
import pytest
from discogs_sdk import DiscogsConnectionError, RateLimitError

from agent_discogs import account, stored_token
from agent_discogs.client import CacheScope, Invocation
from agent_discogs.errors import classify
from agent_discogs.keychain import KeychainError
from agent_discogs.stored_token import StoredTokenError
from tests.conftest import FakeKeychain, RealSdk

_ENTERED = "s3cr3t-T0k3n"
_IDENTITY = "/oauth/identity"


@pytest.fixture
def discogs(real_sdk: RealSdk) -> RealSdk:
    """Discogs accepts any token."""
    real_sdk.respond = lambda _request: httpx2.Response(
        200, json={"id": 1, "username": "vinyl_fan"}
    )
    return real_sdk


def _refused(entered: str, scope: CacheScope | None = None) -> StoredTokenError:
    """The refusal to store `entered`, which never quotes it."""
    with (
        Invocation(cache_scope=scope) as invocation,
        pytest.raises(StoredTokenError) as caught,
    ):
        stored_token.store(invocation, entered)
    error = caught.value
    assert _ENTERED not in f"{error!r} {error}"
    assert (error.__cause__, error.__context__) == (None, None)
    failure = classify(invocation, error)
    assert failure.code == "invalid_argument"
    assert _ENTERED not in repr(failure)
    return error


class TestStore:
    def test_checks_the_token_every_time_then_stores_it(
        self, discogs: RealSdk, fake_keychain: FakeKeychain
    ) -> None:
        for sent in (1, 2):  # never answered from the cache
            with Invocation() as invocation:
                username = stored_token.store(invocation, f" {_ENTERED}\n")
            assert username == "vinyl_fan"
            assert discogs.sends == [_IDENTITY] * sent
        assert fake_keychain.stored == _ENTERED

    def test_a_rejected_token_is_not_stored(
        self, real_sdk: RealSdk, fake_keychain: FakeKeychain
    ) -> None:
        real_sdk.respond = lambda _request: httpx2.Response(401, json={})
        assert _refused(_ENTERED).problem == "rejected"
        assert real_sdk.sends == [_IDENTITY]
        assert fake_keychain.calls == []

    def test_a_failed_check_stores_nothing(
        self, real_sdk: RealSdk, fake_keychain: FakeKeychain
    ) -> None:
        real_sdk.respond = lambda _request: httpx2.Response(429, json={})
        with Invocation() as invocation, pytest.raises(RateLimitError):
            stored_token.store(invocation, _ENTERED)
        assert fake_keychain.calls == []

    def test_a_connection_error_is_classified_without_the_token(
        self, real_sdk: RealSdk, fake_keychain: FakeKeychain
    ) -> None:
        def _quote_the_request(request: httpx2.Request) -> httpx2.Response:
            message = f"Illegal header value {request.headers['Authorization']!r}"
            raise httpx2.ConnectError(message, request=request)

        real_sdk.respond = _quote_the_request
        with (
            Invocation() as invocation,
            pytest.raises(DiscogsConnectionError) as caught,
        ):
            stored_token.store(invocation, _ENTERED)
        failure = classify(invocation, caught.value)
        assert failure.code == "connection_error"
        assert _ENTERED not in repr(failure)
        assert fake_keychain.calls == []

    def test_a_keychain_that_refuses_the_token(
        self, discogs: RealSdk, fake_keychain: FakeKeychain
    ) -> None:
        fake_keychain.fail("security: denied")
        with Invocation() as invocation, pytest.raises(KeychainError) as caught:
            stored_token.store(invocation, _ENTERED)
        assert _ENTERED not in str(caught.value)
        assert discogs.sends == [_IDENTITY]
        assert fake_keychain.stored is None

    @pytest.mark.parametrize(
        ("entered", "scope", "problem"),
        [
            (" \n", None, "empty"),
            (f"{_ENTERED} {_ENTERED}", None, "malformed"),
            (f"{_ENTERED}\x1b", None, "malformed"),
            (_ENTERED, "cache_only", "cache_only"),
        ],
    )
    def test_refuses_before_any_request(
        self,
        discogs: RealSdk,
        fake_keychain: FakeKeychain,
        entered: str,
        scope: CacheScope | None,
        problem: str,
    ) -> None:
        assert _refused(entered, scope).problem == problem
        assert discogs.sends == []
        assert fake_keychain.calls == []


def test_nothing_is_sent_without_a_keychain(discogs: RealSdk) -> None:
    assert _refused(_ENTERED).problem == "no_keychain"
    with pytest.raises(StoredTokenError) as caught:
        stored_token.remove()
    assert caught.value.problem == "no_keychain"
    assert discogs.sends == []


def test_remove_says_whether_a_token_was_stored(fake_keychain: FakeKeychain) -> None:
    fake_keychain.stored = _ENTERED
    assert stored_token.remove() is True
    assert stored_token.remove() is False
    assert fake_keychain.stored is None


def test_the_environment_wins_over_the_stored_token(
    monkeypatch: pytest.MonkeyPatch, discogs: RealSdk, fake_keychain: FakeKeychain
) -> None:
    fake_keychain.stored = _ENTERED
    assert stored_token.overriding_mode() == "token"
    with Invocation() as invocation:
        found = account.identify(invocation)
    assert found == account.Identity("vinyl_fan", "token", stored=False)
    monkeypatch.delenv("DISCOGS_TOKEN")
    assert stored_token.overriding_mode() is None
    with Invocation() as invocation:
        found = account.identify(invocation)
    assert found == account.Identity("vinyl_fan", "token", stored=True)
    assert _ENTERED not in repr(found)
    assert discogs.sends == [_IDENTITY] * 2
