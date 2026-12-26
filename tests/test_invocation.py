"""Tests for an `Invocation` opened by a caller that is no CLI command: what one
operation looks up once and counts, what the next one never inherits, and what
closing it releases."""

from __future__ import annotations

import httpx2
import pytest
from discogs_sdk import (
    AuthenticationError,
    CacheMissError,
    DiscogsAPIError,
    RateLimitError,
)

import agent_discogs.client as client_module
from agent_discogs import account, collection
from agent_discogs.client import Invocation
from agent_discogs.errors import classify
from agent_discogs.keychain import KeychainError
from agent_discogs.pagination import PageResult
from tests.conftest import FakeKeychain, RealSdk, fake

_IDENTITY = "/oauth/identity"


class Account:
    """Discogs as two users see it, told apart by their token: `ann` has a
    folder, a custom field and two copies of one release of master 9; `bob`
    names his differently and owns another release of it. `failing` maps a path
    to the status it answers."""

    def __init__(self, sdk: RealSdk) -> None:
        self.failing: dict[str, int] = {}
        sdk.respond = self._respond

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path in self.failing:
            headers = {"Retry-After": "7"}
            body = {"message": "no"}
            return httpx2.Response(self.failing[path], json=body, headers=headers)
        token = request.headers["authorization"].rpartition("=")[2]
        name, release = {"token-A": ("ann", 1), "token-B": ("bob", 2)}[token]
        if path == _IDENTITY:
            return httpx2.Response(200, json={"id": release, "username": name})
        base = f"/users/{name}"
        records = [
            {
                "id": release,
                "instance_id": 10 + n,
                "folder_id": 5,
                "basic_information": {"id": release, "title": "T", "master_id": 9},
            }
            for n in range(2)
        ]
        bodies: dict[str, object] = {
            base: {"id": release, "username": name},
            f"{base}/collection/folders": {
                "folders": [{"id": 5, "name": f"{name} shelf", "count": 2}]
            },
            f"{base}/collection/fields": {
                "fields": [
                    {"id": 3, "name": f"{name} note", "type": "textarea", "position": 1}
                ]
            },
            f"{base}/collection/folders/0/releases": {
                "pagination": {"page": 1, "pages": 1, "items": 2, "per_page": 100},
                "releases": records,
            },
        }
        return httpx2.Response(200, json=bodies[path])


@pytest.fixture
def discogs(real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch) -> Account:
    monkeypatch.setenv("DISCOGS_TOKEN", "token-A")
    return Account(real_sdk)


def _page(*release_ids: int) -> PageResult:
    items = [fake(id=n, type="release") for n in release_ids]
    return PageResult(items=items, page=1, total_items=len(items), total_pages=1)


def _state(invocation: Invocation) -> tuple[object, ...]:
    """Everything the user's own data gives one operation."""
    user = account.user(invocation)
    owned = collection.ownership_of(invocation, _page(1, 2), max_requests=None)
    assert owned is not None
    fields = collection.custom_fields(invocation, user)
    return (
        account.username(invocation),
        collection.folder_names(invocation, user),
        [f.name for f in fields.values()],
        [owned.owned(1), owned.owned(2)],
    )


class TestLookups:
    """One lookup per invocation, even past the HTTP cache (`no_cache`)."""

    @pytest.mark.usefixtures("discogs")
    def test_each_account_answers_for_its_own_invocation(
        self, real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        paths = [
            _IDENTITY,
            "/users/{}/collection/folders/0/releases",
            "/users/{}/collection/fields",
            "/users/{}/collection/folders",
        ]
        with Invocation(cache_scope="no_cache") as first:
            ann = _state(first)
            assert _state(first) == ann
        assert ann == ("ann", {5: "ann shelf"}, ["ann note"], [2, 0])
        assert real_sdk.sends == [p.format("ann") for p in paths]
        real_sdk.sends.clear()
        monkeypatch.setenv("DISCOGS_TOKEN", "token-B")
        with Invocation(cache_scope="no_cache") as second:
            bob = _state(second)
        assert bob == ("bob", {5: "bob shelf"}, ["bob note"], [0, 2])
        assert real_sdk.sends == [p.format("bob") for p in paths]

    def test_a_failed_identity_request_is_not_sent_again(
        self, discogs: Account, real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        discogs.failing[_IDENTITY] = 401
        with Invocation() as first:
            for _ in range(2):
                with pytest.raises(AuthenticationError):
                    account.username(first)
        assert real_sdk.sends == [_IDENTITY]
        del discogs.failing[_IDENTITY]
        monkeypatch.setenv("DISCOGS_TOKEN", "token-B")
        with Invocation() as second:
            assert account.username(second) == "bob"
        assert real_sdk.sends == [_IDENTITY] * 2

    def test_a_429_on_the_folder_names_ends_the_name_reads(
        self, discogs: Account, real_sdk: RealSdk
    ) -> None:
        folders = "/users/ann/collection/folders"
        discogs.failing[folders] = 429
        with Invocation(cache_scope="no_cache") as invocation:
            for _ in range(2):
                found = collection.master_copies(invocation, 9, folders=True)
                assert found.releases == [(1, 2, ["folder 5"])]
        assert real_sdk.sends.count(folders) == 1

    def test_a_failed_collection_read_is_tried_again(
        self, discogs: Account, real_sdk: RealSdk
    ) -> None:
        listing = "/users/ann/collection/folders/0/releases"
        discogs.failing[listing] = 502
        with Invocation() as invocation:
            with pytest.raises(DiscogsAPIError):
                collection.master_copies(invocation, 9, folders=False)
            del discogs.failing[listing]
            for _ in range(2):
                found = collection.master_copies(invocation, 9, folders=False)
                assert len(found.records) == 2
        assert real_sdk.sends == [_IDENTITY, listing, listing]


class TestAccounting:
    """Each invocation counts the requests its own client sent, whatever
    another one open at the same time sends."""

    @pytest.mark.usefixtures("discogs")
    def test_a_nested_operation_spends_none_of_the_outer_budget(
        self, real_sdk: RealSdk
    ) -> None:
        with Invocation() as outer, outer.client().request_budget(2):
            assert account.username(outer) == "ann"
            with Invocation(cache_scope="no_cache") as inner:
                collection.master_copies(inner, 9, folders=True)
                assert inner.trace.sends == len(real_sdk.sends) - 1 == 3
            assert outer.trace.sends == 1
            # The last allowed send is not yet a refusal; the next request is.
            real_sdk.sends.clear()
            collection.master_copies(outer, 9, folders=False)
            assert (outer.trace.sends, outer.trace.refused) == (2, False)
            collection.master_copies(outer, 9, folders=True)
            assert (outer.trace.sends, outer.trace.refused) == (2, True)
        assert (inner.trace.sends, inner.trace.refused) == (3, False)
        assert len(real_sdk.sends) == 1

    @pytest.mark.usefixtures("discogs")
    def test_a_cap_counts_the_sends_of_its_own_operation(
        self, real_sdk: RealSdk
    ) -> None:
        with Invocation() as outer:
            with Invocation(cache_scope="no_cache") as inner:
                collection.master_copies(inner, 9, folders=True)
            real_sdk.sends.clear()
            owned = collection.ownership_of(outer, _page(1), max_requests=2)
        assert owned is not None
        assert owned.complete
        assert real_sdk.sends == [_IDENTITY, "/users/ann/collection/folders/0/releases"]
        assert outer.trace.sends == 2

    def test_a_429_is_reported_by_the_operation_that_got_it(
        self, discogs: Account
    ) -> None:
        discogs.failing[_IDENTITY] = 429
        with Invocation() as outer, Invocation() as inner:
            with pytest.raises(RateLimitError) as failure:
                account.username(inner)
            classify(inner, failure.value)
        assert outer.trace.budget() is None
        budget = inner.trace.budget()
        assert budget is not None
        assert (budget["rate_limited"], budget["retry_after"]) == (1, 7)

    @pytest.mark.usefixtures("discogs")
    def test_a_cache_only_miss_sends_nothing(self) -> None:
        with (
            Invocation(cache_scope="cache_only") as invocation,
            pytest.raises(CacheMissError),
        ):
            account.username(invocation)
        budget = invocation.trace.budget()
        assert budget is not None
        assert (budget["requests"], budget["cache_misses"]) == (0, 1)


class TestKeychain:
    @pytest.fixture(autouse=True)
    def _real_client(self, real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch) -> None:
        self.sdk = real_sdk
        monkeypatch.delenv("DISCOGS_TOKEN")

    def test_opening_one_reads_nothing(self, fake_keychain: FakeKeychain) -> None:
        with Invocation(cache_scope="cache_only", paced=True):
            pass
        assert fake_keychain.calls == []
        assert self.sdk.clients == []
        assert not (self.sdk.cache_home / "agent-discogs").exists()

    def test_a_token_is_read_once_and_a_failure_is_not_kept(
        self, fake_keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_keychain.stored = "stored"
        read = client_module.keychain.read
        attempts: list[None] = []

        def _read() -> str | None:
            attempts.append(None)
            if len(attempts) == 1:
                msg = "read"
                raise KeychainError(msg, "locked")
            return read()

        monkeypatch.setattr(client_module.keychain, "read", _read)
        with Invocation() as invocation:
            # Not the identity lookup's own failure, so it is not kept as one.
            with pytest.raises(KeychainError):
                account.username(invocation)
            assert invocation.username is None
            assert [invocation.credentials().stored_token for _ in range(2)] == [
                "stored"
            ] * 2
        assert len(fake_keychain.calls) == 1


_OAUTH = {
    "DISCOGS_CONSUMER_KEY": "key-A",
    "DISCOGS_CONSUMER_SECRET": "secret-A",
    "DISCOGS_ACCESS_TOKEN": "access-A",
    "DISCOGS_ACCESS_TOKEN_SECRET": "access-secret-A",
}


class TestPinnedCredentials:
    """The credentials found first are the ones sent, whatever happens to the
    environment before the client is built."""

    @pytest.fixture(autouse=True)
    def _real_client(self, real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch) -> None:
        self.sent: list[str] = []
        real_sdk.respond = self._respond
        monkeypatch.delenv("DISCOGS_TOKEN")

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        self.sent.append(request.headers.get("authorization", ""))
        return httpx2.Response(200, json={"id": 1, "username": "ann"})

    @pytest.mark.parametrize("later", [{}, {"DISCOGS_TOKEN": "token-B"}])
    @pytest.mark.parametrize(
        ("first", "mode", "values"),
        [
            ({"DISCOGS_TOKEN": "token-A"}, "token", ["token-A"]),
            (dict(list(_OAUTH.items())[:2]), "consumer", ["key-A", "secret-A"]),
            (_OAUTH, "oauth", ["key-A", "secret-A", "access-A", "access-secret-A"]),
        ],
        ids=["token", "consumer", "oauth"],
    )
    def test_a_later_change_is_not_sent(
        self,
        monkeypatch: pytest.MonkeyPatch,
        first: dict[str, str],
        mode: str,
        values: list[str],
        later: dict[str, str],
    ) -> None:
        for name, value in first.items():
            monkeypatch.setenv(name, value)
        with Invocation(cache_scope="no_cache") as invocation:
            found = invocation.credentials()
            for name in first:
                monkeypatch.delenv(name)
            for name, value in later.items():
                monkeypatch.setenv(name, value)
            assert invocation.client().auth_mode == mode
            assert account.username(invocation) == "ann"
        assert found.mode == mode
        assert all(value in self.sent[0] for value in values)
        assert "token-B" not in self.sent[0]
        assert not any(value in repr(found) for value in values)

    @pytest.mark.parametrize("variable", [None, "token-B"])
    def test_a_token_given_to_check_is_kept(
        self, monkeypatch: pytest.MonkeyPatch, variable: str | None
    ) -> None:
        if variable:
            monkeypatch.setenv("DISCOGS_TOKEN", variable)
        with Invocation(cache_scope="no_cache") as invocation:
            invocation.token_client("token-A").close()
            assert "token-A" not in repr(invocation.credentials())
            assert account.username(invocation) == "ann"
        assert self.sent == ["Discogs token=token-A"]

    def test_credentials_set_after_none_were_found_are_refused(
        self, monkeypatch: pytest.MonkeyPatch, real_sdk: RealSdk
    ) -> None:
        with Invocation() as invocation:
            assert invocation.credentials().mode == "none"
            monkeypatch.setenv("DISCOGS_TOKEN", "token-B")
            with pytest.raises(RuntimeError, match="credentials changed"):
                invocation.client()
        assert real_sdk.sends == []


@pytest.mark.usefixtures("discogs")
class TestClosing:
    @pytest.fixture(autouse=True)
    def _real_client(self, real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch) -> None:
        self.sdk = real_sdk
        self.closed = 0
        build = client_module._build

        def _build(invocation: Invocation) -> object:
            built = build(invocation)
            close = built.close

            def _close() -> None:
                self.closed += 1
                close()

            monkeypatch.setattr(built, "close", _close)
            return built

        monkeypatch.setattr(client_module, "_build", _build)

    def test_after_success(self) -> None:
        with Invocation() as invocation:
            assert account.username(invocation) == "ann"
            assert self.closed == 0
        invocation.close()  # a second close does nothing
        assert self.closed == 1
        with pytest.raises(RuntimeError, match="closed"):
            invocation.client()

    def test_after_a_failure(self) -> None:
        def _operation(invocation: Invocation) -> None:
            with invocation:
                invocation.client()
                raise KeyError("caller")

        with pytest.raises(KeyError, match="caller"):
            _operation(Invocation(cache_scope="cache_only"))
        assert self.closed == 1

    def test_without_a_client(self) -> None:
        with Invocation():
            pass
        assert self.closed == 0

    def test_a_fresh_operation_inside_a_cache_only_one(self) -> None:
        with Invocation() as warm:
            assert account.username(warm) == "ann"
        with Invocation(cache_scope="cache_only") as outer:
            assert account.username(outer) == "ann"
            with Invocation(cache_scope="no_cache") as inner:
                assert account.username(inner) == "ann"
            assert self.closed == 2
            # Nothing cached the profile: still cache-only, it sends nothing.
            with pytest.raises(CacheMissError):
                _ = account.user(outer).name
        assert self.sdk.sends == [_IDENTITY] * 2

    def test_cold_then_warm(self) -> None:
        for _ in range(2):
            with Invocation() as invocation:
                assert account.username(invocation) == "ann"
        assert self.sdk.sends == [_IDENTITY]


def test_a_429_is_no_username_either(discogs: Account, real_sdk: RealSdk) -> None:
    """The remembered failure keeps its type and its wait."""
    discogs.failing[_IDENTITY] = 429
    with Invocation() as invocation:
        for _ in range(2):
            with pytest.raises(RateLimitError) as failure:
                account.username(invocation)
            assert failure.value.retry_after == "7"
    assert real_sdk.sends == [_IDENTITY]
