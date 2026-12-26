"""Tests for the lookups of one entity made by a caller that is no CLI command:
`entities`, and `releases.read_stats()` and `releases.read_price()`. What the
CLI prints of them is in the tests of `get`."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

import httpx2
import pytest
from discogs_sdk import DiscogsAPIError, ForbiddenError, NotFoundError

from agent_discogs import formatting, projections
from agent_discogs.account import UserRequiredError
from agent_discogs.client import Invocation
from agent_discogs.entities import (
    read_artist,
    read_label,
    read_list,
    read_lists,
    read_master,
)
from agent_discogs.releases import read_price, read_stats
from tests.conftest import _FakeAPI, _paths

_RELEASE = "/releases/1"
_STATS = "/marketplace/stats/1"
_SUGGESTIONS = "/marketplace/price_suggestions/1"


class _World:
    """One artist, label, master, release and list, all numbered 1, and the
    lists of the user `me`. `failing` maps a path to the status it answers."""

    def __init__(self) -> None:
        self.failing: dict[str, int] = {}
        self.lists: list[dict[str, Any]] = [{"id": 1, "name": "Mine", "public": False}]
        self.items: list[dict[str, Any]] = [
            {"id": 5, "type": "release", "display_title": "Row", "comment": ""}
        ]

    def __call__(self, path: str, params: dict[str, str]) -> object:
        if path in self.failing:
            return httpx2.Response(self.failing[path], json={"message": "no"})
        page = {"page": int(params.get("page", 1)), "pages": 1, "per_page": 5}
        bodies: dict[str, object] = {
            "/artists/1": {"id": 1, "name": "Ann", "profile": "Sings."},
            "/labels/1": {"id": 1, "name": "Tone"},
            "/lists/1": {"id": 1, "name": "Mine", "items": self.items},
            "/masters/1": {"id": 1, "title": "Work", "year": 1999},
            "/oauth/identity": {"id": 7, "username": "me"},
            "/users/me/lists": {
                "pagination": {**page, "items": len(self.lists)},
                "lists": self.lists,
            },
            _RELEASE: {
                "id": 1,
                "title": "Work",
                "community": {"have": 4, "want": 2, "rating": {}},
            },
            _STATS: {
                "num_for_sale": 3,
                "lowest_price": {
                    "value": 2.5,
                    "currency": params.get("curr_abbr", "USD"),
                },
            },
            _SUGGESTIONS: {"Mint (M)": {"value": 9.0, "currency": "USD"}},
        }
        return bodies[path]


@pytest.fixture
def world() -> _World:
    return _World()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, world: _World) -> _FakeAPI:
    monkeypatch.setenv("DISCOGS_TOKEN", "fake")
    return _FakeAPI(monkeypatch, world)


class TestOneRequest:
    @pytest.mark.parametrize(
        ("read", "path", "render", "shown"),
        [
            (read_artist, "/artists/1", formatting.format_artist, "Ann"),
            (read_label, "/labels/1", formatting.format_label, "Tone"),
            (read_list, "/lists/1", formatting.format_list, "Row"),
            (read_master, "/masters/1", formatting.format_master, "Work"),
        ],
    )
    def test_is_sent_before_the_result_is_returned(
        self,
        api: _FakeAPI,
        read: Callable[[Invocation, int], Any],
        path: str,
        render: Callable[[Any], str],
        shown: str,
    ) -> None:
        # Bypassing the cache, so reading it again would send.
        with Invocation(cache_scope="no_cache") as invocation:
            found = read(invocation, 1)
            assert _paths(api.sends) == [path]
            assert shown in render(found)
        assert _paths(api.sends) == [path]

    @pytest.mark.parametrize("status", [403, 404])
    def test_someone_elses_private_list(
        self, api: _FakeAPI, world: _World, status: int
    ) -> None:
        world.failing["/lists/1"] = status
        with (
            Invocation() as invocation,
            pytest.raises((ForbiddenError, NotFoundError)) as raised,
        ):
            read_list(invocation, 1)
        assert raised.value.status_code == status
        assert _paths(api.sends) == ["/lists/1"]

    @pytest.mark.usefixtures("api")
    def test_a_list_without_items(self, world: _World) -> None:
        world.items = []
        with Invocation() as invocation:
            assert read_list(invocation, 1).items == []


class TestLists:
    def test_a_page_costs_the_username_and_the_page(self, api: _FakeAPI) -> None:
        with Invocation() as invocation:
            result = read_lists(invocation, page=1, limit=5)
        assert [row.name for row in result.items] == ["Mine"]
        assert (result.total_items, result.has_next) == (1, False)
        assert _paths(api.sends) == ["/oauth/identity", "/users/me/lists"]
        assert api.sends[1][1] == {"page": "1", "per_page": "5"}

    @pytest.mark.usefixtures("api")
    def test_no_lists(self, world: _World) -> None:
        world.lists = []
        with Invocation() as invocation:
            result = read_lists(invocation)
        assert (result.items, result.total_items, result.stop) == ([], 0, None)

    def test_a_page_out_of_range_sends_nothing(self, api: _FakeAPI) -> None:
        with Invocation() as invocation, pytest.raises(ValueError, match="--limit"):
            read_lists(invocation, limit=0)
        assert api.sends == []

    def test_no_user_sends_nothing(
        self, api: _FakeAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DISCOGS_TOKEN")
        with Invocation() as invocation, pytest.raises(UserRequiredError):
            read_lists(invocation)
        assert api.sends == []


class TestStats:
    def test_the_release_then_its_stats(self, api: _FakeAPI) -> None:
        with Invocation(cache_scope="no_cache") as invocation:
            found = read_stats(invocation, 1, currency="EUR")
            assert api.sends == [(_RELEASE, {}), (_STATS, {"curr_abbr": "EUR"})]
            assert found.market.for_sale == 3
            shown = formatting.format_stats(found.release, found.market)
            assert "for sale: 3 from EUR 2.50" in shown
        assert len(api.sends) == 2

    @pytest.mark.parametrize(("path", "sends"), [(_RELEASE, 1), (_STATS, 2)])
    def test_half_the_numbers_are_a_failure(
        self, api: _FakeAPI, world: _World, path: str, sends: int
    ) -> None:
        world.failing[path] = 500
        with Invocation() as invocation, pytest.raises(DiscogsAPIError):
            read_stats(invocation, 1)
        assert len(api.sends) == sends

    def test_an_unknown_currency_sends_nothing(self, api: _FakeAPI) -> None:
        unknown: Any = "XXX"
        with (
            Invocation() as invocation,
            pytest.raises(ValueError, match="unknown currency 'XXX'"),
        ):
            read_stats(invocation, 1, currency=unknown)
        assert api.sends == []


class TestPrice:
    @pytest.mark.parametrize(
        ("details", "sends"),
        [
            (None, [_SUGGESTIONS, _STATS]),
            ("first", [_RELEASE, _SUGGESTIONS, _STATS]),
            ("last", [_SUGGESTIONS, _STATS, _RELEASE]),
        ],
    )
    def test_the_release_is_read_only_when_asked(
        self,
        api: _FakeAPI,
        details: Literal["first", "last"] | None,
        sends: list[str],
    ) -> None:
        with Invocation(cache_scope="no_cache") as invocation:
            found = read_price(invocation, 1, details=details)
            assert _paths(api.sends) == sends
            assert (found.release is None) is (details is None)
            if found.release is not None:
                shown = projections.project_price(
                    found.release, found.suggestions, found.stats
                )
                assert shown["title"] == "Work"
        assert _paths(api.sends) == sends

    @pytest.mark.parametrize(
        ("details", "sends"),
        [
            (None, [_SUGGESTIONS]),
            ("first", [_RELEASE, _SUGGESTIONS]),
            ("last", [_SUGGESTIONS]),
        ],
    )
    def test_no_seller_settings(
        self,
        api: _FakeAPI,
        world: _World,
        details: Literal["first", "last"] | None,
        sends: list[str],
    ) -> None:
        world.failing[_SUGGESTIONS] = 404
        with Invocation() as invocation, pytest.raises(NotFoundError):
            read_price(invocation, 1, details=details)
        assert _paths(api.sends) == sends
