"""Tests for `errors.classify()`: the facts of a failure, found outside click.
`test_error_view.py` covers what the CLI says about them."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, get_args

import pytest
from discogs_sdk import (
    AuthenticationError,
    CacheError,
    CacheMissError,
    DiscogsAPIError,
    DiscogsConnectionError,
    DiscogsError,
    ForbiddenError,
    NotFoundError,
    RateLimit,
    RateLimitError,
    Release,
)

from agent_discogs.account import (
    UnknownFormatError,
    UserFeature,
    UserRequiredError,
    require_user,
)
from agent_discogs.client import Invocation, NoCacheLocationError
from agent_discogs.collection import CollectionChangedError
from agent_discogs.errors import Entity, Failure, classify
from agent_discogs.inventory import UnknownSellerError
from agent_discogs.keychain import KeychainError
from tests.conftest import FakeKeychain, request_event

if TYPE_CHECKING:
    from pathlib import Path

    from discogs_sdk import AuthMode

_URL = "https://api.discogs.com/releases/1"


class _OtherDiscogsError(DiscogsError):
    """A subclass no branch of classify() names."""


def _model_error() -> Exception:
    with pytest.raises(ValueError, match="validation error") as raised:
        Release.model_validate({"id": "one"})
    return raised.value


def _not_found(message: str = "x") -> NotFoundError:
    return NotFoundError("x", status_code=404, response_body={"message": message})


def _unauthorized() -> AuthenticationError:
    return AuthenticationError("x", status_code=401, response_body={})


def _rate_limited(
    seconds: float | None, ratelimit: RateLimit | None = None
) -> RateLimitError:
    return RateLimitError(
        "slow down",
        status_code=429,
        response_body={},
        retry_after=None if seconds is None else str(seconds),
        retry_after_seconds=seconds,
        ratelimit=ratelimit,
        method="GET",
        url=_URL,
    )


@pytest.mark.parametrize(
    ("exc", "failure"),
    [
        (_not_found(), Failure("not_found", retryable=False, status=404)),
        (
            _not_found("Fill out your seller settings."),
            Failure(
                "seller_settings_required",
                detail="Fill out your seller settings.",
                retryable=False,
                status=404,
            ),
        ),
        (
            UnknownSellerError("nobody"),
            Failure("not_found", reason="unknown_seller", retryable=False, status=404),
        ),
        (
            ForbiddenError("x", status_code=403, response_body={}),
            Failure("forbidden", retryable=False, status=403),
        ),
        (
            DiscogsAPIError("busy\n\x1b[2J", status_code=502, response_body={}),
            Failure("api_error", detail="busy \\x1b[2J", retryable=True, status=502),
        ),
        (
            DiscogsAPIError("x", status_code=409, response_body={}),
            Failure("api_error", detail="x", retryable=None, status=409),
        ),
        (
            DiscogsAPIError("x", status_code=400, response_body={}),
            Failure("api_error", detail="x", retryable=False, status=400),
        ),
        (
            DiscogsConnectionError("timed out", transient=True),
            Failure("connection_error", detail="timed out", retryable=True),
        ),
        (
            DiscogsConnectionError("bad proxy", transient=False),
            Failure("connection_error", detail="bad proxy", retryable=False),
        ),
        (
            CacheMissError("GET", f"{_URL}?curr_abbr=USD"),
            Failure("cache_miss", detail="GET /releases/1?curr_abbr=USD"),
        ),
        (
            KeychainError("read the stored token", "it is\nlocked"),
            Failure(
                "keychain_error",
                detail="it is locked",
                operation="read the stored token",
            ),
        ),
        (
            DiscogsError('GET /x: "results" is an object'),
            Failure(
                "bad_response",
                detail='GET /x: "results" is an object',
                retryable=True,
            ),
        ),
        (
            UnknownFormatError("the median", "holds no amount"),
            Failure(
                "bad_response",
                reason="unknown_format",
                detail=str(UnknownFormatError("the median", "holds no amount")),
                retryable=False,
                field="the median",
            ),
        ),
        (
            UserRequiredError("wantlist", "consumer"),
            Failure(
                "auth_required",
                reason="no_user",
                auth_mode="consumer",
                feature="wantlist",
            ),
        ),
        (
            CollectionChangedError(250, 1, 99, 100),
            Failure(
                "collection_changed",
                detail=str(CollectionChangedError(250, 1, 99, 100)),
            ),
        ),
        (ValueError("bad input"), Failure("invalid_argument", detail="bad input")),
        (RuntimeError("x"), Failure("unexpected", detail="RuntimeError: x")),
    ],
    ids=lambda value: value.code if isinstance(value, Failure) else None,
)
def test_the_facts_of_a_failure(exc: Exception, failure: Failure) -> None:
    with Invocation() as invocation:
        assert classify(invocation, exc) == failure


@pytest.mark.parametrize("mode", ["none", "consumer"])
@pytest.mark.parametrize("feature", get_args(UserFeature))
def test_what_needs_a_user(
    monkeypatch: pytest.MonkeyPatch, feature: UserFeature, mode: AuthMode
) -> None:
    if mode == "consumer":
        monkeypatch.setenv("DISCOGS_CONSUMER_KEY", "key")
        monkeypatch.setenv("DISCOGS_CONSUMER_SECRET", "secret")
    with Invocation() as invocation:
        with pytest.raises(UserRequiredError) as raised:
            require_user(invocation, feature)
        assert classify(invocation, raised.value) == Failure(
            "auth_required", reason="no_user", auth_mode=mode, feature=feature
        )


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (json.JSONDecodeError("Expecting value", "<html>", 0), "bad_response"),
        (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), "bad_response"),
        (_model_error(), "bad_response"),
        # A DiscogsError subclass is not a response failure, and an output that
        # cannot be encoded is not the caller's argument.
        (_OtherDiscogsError("x"), "unexpected"),
        (UnicodeEncodeError("ascii", "é", 0, 1, "bad"), "unexpected"),
    ],
)
def test_what_is_not_the_callers_input(exc: Exception, code: str) -> None:
    with Invocation() as invocation:
        assert classify(invocation, exc).code == code


def test_a_missing_list_keeps_its_id() -> None:
    entity = Entity("list", "123")
    with Invocation() as invocation:
        failure = classify(invocation, _not_found(), entity)
    assert (failure.code, failure.entity) == ("not_found", entity)


def test_a_missing_seller_is_not_another_404() -> None:
    entity = Entity("inventory", "nobody")
    with Invocation() as invocation:
        seller = classify(invocation, UnknownSellerError("nobody"), entity)
        other = classify(invocation, _not_found(), entity)
    assert (seller.code, seller.reason) == ("not_found", "unknown_seller")
    assert (other.code, other.reason) == ("not_found", None)


@pytest.mark.parametrize(
    ("variables", "mode"),
    [
        ({}, "none"),
        ({"DISCOGS_TOKEN": "tok-secret"}, "token"),
        (
            {
                "DISCOGS_CONSUMER_KEY": "key-secret",
                "DISCOGS_CONSUMER_SECRET": "other-secret",
            },
            "consumer",
        ),
    ],
)
def test_a_401_and_a_429_name_the_credentials_and_never_hold_them(
    monkeypatch: pytest.MonkeyPatch, variables: dict[str, str], mode: AuthMode
) -> None:
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    with Invocation() as invocation:
        rejected = classify(invocation, _unauthorized())
        limited = classify(invocation, _rate_limited(3))
    assert rejected == Failure(
        "auth_required", retryable=False, status=401, auth_mode=mode
    )
    # Without credentials a retry is rejected, whatever the wait.
    assert (limited.auth_mode, limited.retryable) == (mode, mode != "none")
    assert "secret" not in f"{rejected}{limited}"


def test_a_401_with_the_stored_token(fake_keychain: FakeKeychain) -> None:
    fake_keychain.stored = "tok-secret"
    with Invocation() as invocation:
        failure = classify(invocation, _unauthorized())
    assert (failure.auth_mode, failure.stored_token) == ("token", True)
    assert "tok-secret" not in repr(failure)


@pytest.mark.parametrize(("seconds", "retry_after"), [(1.5, 2), (0.0, 0), (None, None)])
def test_a_429_is_reported_by_its_own_invocation(
    capsys: pytest.CaptureFixture[str], seconds: float | None, retry_after: int | None
) -> None:
    with Invocation() as outer, Invocation() as inner:
        for invocation in (outer, inner):
            invocation.trace.record(request_event(url=_URL, status_code=429))
        failure = classify(inner, _rate_limited(seconds, RateLimit(60, 60, 0)))
        budgets = [invocation.trace.budget() for invocation in (outer, inner)]
    assert failure.retry_after == retry_after
    assert (failure.status, failure.limit, failure.remaining) == (429, 60, 0)
    assert [budget and budget.get("retry_after") for budget in budgets] == [
        None,
        retry_after,
    ]
    assert capsys.readouterr() == ("", "")


def test_a_connection_error_never_holds_the_credentials() -> None:
    exc = DiscogsConnectionError(
        "Illegal header value b'Discogs token=tok-secret'", transient=False
    )
    with Invocation() as invocation:
        assert "tok-secret" not in repr(classify(invocation, exc))


class TestCache:
    def test_no_place_for_it(self) -> None:
        with Invocation() as invocation:
            failure = classify(invocation, NoCacheLocationError())
        assert (failure.code, failure.reason) == ("cache_error", "no_location")
        assert (failure.path, failure.cache_optional) == (None, True)

    def test_a_cached_read_and_a_purge_need_it(self) -> None:
        exc = CacheError("x", operation="create the cache directory")
        with Invocation(cache_scope="cache_only") as cached:
            assert classify(cached, exc).cache_optional is False
        with Invocation() as purge:
            purge.manages_cache = True
            assert classify(purge, exc).cache_optional is False

    def test_a_database_that_fails(self, tmp_path: Path) -> None:
        operation = "vet the database file"
        exc = CacheError("x", operation=operation, path=tmp_path / "cache.db")
        exc.__cause__ = PermissionError("not a regular file")
        with Invocation() as invocation:
            assert classify(invocation, exc) == Failure(
                "cache_error",
                detail="PermissionError: not a regular file",
                operation=operation,
                path=str(tmp_path / "cache.db"),
                cache_optional=True,
            )
