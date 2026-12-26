"""Tests for `marketplace` read by a caller that is no CLI command: which of
the user's wants are for sale and what a seller lists; and for `get wantlist`
and `get inventory` showing the same for the same requests."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner
from discogs_sdk import NotFoundError, RateLimitError

from agent_discogs.account import UserRequiredError
from agent_discogs.cli import cli
from agent_discogs.client import Invocation
from agent_discogs.entities import read_artist
from agent_discogs.errors import Entity, classify
from agent_discogs.inventory import UnknownSellerError
from agent_discogs.marketplace import (
    MIN_FOR_SALE_REQUESTS,
    read_inventory,
    read_wants,
)
from agent_discogs.pagination import ScanStop
from tests.conftest import _FakeAPI, _paths, json_error

_IDENTITY = "/oauth/identity"
_WANTS = "/users/me/wants"
_INVENTORY = "/users/seller/inventory"
_OWNED = "/users/me/collection/folders/0/releases"
_STATS = "/marketplace/stats/"

# Release id: (copies for sale, lowest price, blocked from sale); any other
# release has no copy for sale.
_MARKET = {
    2: (3, 12.5, False),
    5: (1, 20.0, False),
    7: (2, 25.0, False),
    9: (4, 5.0, True),
}


class _Market:
    """The user `me` wants releases 1 to `wants`, with the Marketplace numbers
    of `_MARKET`, and owns release 4 twice. `seller` lists 150 copies: listing
    `i` (0-based) has the id `1 + i`, and is a copy of release `152 - i`, so a
    listing's own id is always another release's. The first half are VG+ at
    EUR 10, the others G at USD 5; one in three ships from Germany. `answers`
    replaces the answer of page N of a list (`(path, N)`) or of one path."""

    def __init__(
        self, wants: int = 10, answers: dict[Any, httpx2.Response] | None = None
    ) -> None:
        self.wants, self.answers = wants, answers or {}

    def __call__(self, path: str, params: dict[str, str]) -> object:
        page, per = int(params.get("page", 1)), int(params.get("per_page", 100))
        answer = self.answers.get((path, page)) or self.answers.get(path)
        if answer is not None:
            return answer
        if path == _IDENTITY:
            return {"id": 7, "username": "me"}
        if path.startswith("/artists/"):
            return {"id": 1, "name": "Artist"}
        if path.startswith(_STATS):
            count, lowest, blocked = _MARKET.get(
                int(path.rsplit("/", 1)[-1]), (0, None, False)
            )
            price = {"value": lowest, "currency": params.get("curr_abbr", "USD")}
            return {
                "num_for_sale": count,
                "lowest_price": None if lowest is None else price,
                "blocked_from_sale": blocked,
            }
        key, rows = {
            _WANTS: ("wants", [self._want(i + 1) for i in range(self.wants)]),
            _INVENTORY: ("listings", [self._listing(i) for i in range(150)]),
            _OWNED: ("releases", [{"id": 4, "instance_id": n} for n in range(2)]),
        }[path]
        size = len(rows)
        pages = {"page": page, "pages": -(-size // per), "items": size}
        return {
            "pagination": {**pages, "per_page": per},
            key: rows[(page - 1) * per : page * per],
        }

    @staticmethod
    def _want(release_id: int) -> dict[str, Any]:
        return {"id": release_id, "basic_information": {"id": release_id}}

    @staticmethod
    def _listing(i: int) -> dict[str, Any]:
        good = i < 75
        return {
            "id": 1 + i,
            "status": "For Sale",
            "condition": "Very Good Plus (VG+)" if good else "Good (G)",
            "sleeve_condition": "Very Good (VG)" if good else "Generic",
            "price": {"value": 10.0, "currency": "EUR"}
            if good
            else {"value": 5.0, "currency": "USD"},
            "ships_from": "France" if i % 3 else "Germany",
            "release": {"id": 152 - i, "title": f"Album {i}"},
        }


def _too_many() -> httpx2.Response:
    return httpx2.Response(429, json={}, headers={"Retry-After": "30"})


def _not_found() -> httpx2.Response:
    return httpx2.Response(404, json={"message": "Not found."})


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch) -> Callable[..., _FakeAPI]:
    """Discogs as the user `me` sees it."""

    def _serve(market: _Market | None = None) -> _FakeAPI:
        monkeypatch.setenv("DISCOGS_TOKEN", "fake")
        return _FakeAPI(monkeypatch, market or _Market())

    return _serve


def _fresh() -> Invocation:
    return Invocation(cache_scope="no_cache")


def _cli(api: _FakeAPI, *argv: str) -> tuple[Any, list[Any]]:
    """The result of `--fresh get ... --json`, and what it sent."""
    api.sends.clear()
    result = CliRunner().invoke(cli, ["--fresh", "get", *argv, "--json"])
    return result, list(api.sends)


def _checked(api: _FakeAPI) -> list[int]:
    """The releases whose Marketplace numbers were asked for."""
    paths = [path for path in _paths(api.sends) if path.startswith(_STATS)]
    return [int(path.rsplit("/", 1)[-1]) for path in paths]


class TestWants:
    @pytest.mark.parametrize(
        ("asked", "argv", "kept"),
        [
            ({"limit": 3, "page": 2}, ["--limit=3", "--page=2"], [4, 5, 6]),
            ({"for_sale": True}, ["--for-sale"], [2, 5, 7]),
            (
                {"for_sale": True, "max_price": 20, "currency": "EUR"},
                ["--for-sale", "--max-price=20", "--currency=EUR"],
                [2, 5],
            ),
            (
                {"for_sale": True, "limit": 1, "after": "2:2"},
                ["--for-sale", "--limit=1", "--after=2:2"],
                [5],
            ),
        ],
    )
    def test_the_cli_shows_what_is_read(
        self,
        serve: Callable[..., _FakeAPI],
        asked: dict[str, Any],
        argv: list[str],
        kept: list[int],
    ) -> None:
        api = serve()
        with _fresh() as invocation:
            found = read_wants(invocation, **asked)
        sent = list(api.sends)
        assert _paths(sent)[:2] == [_IDENTITY, _WANTS]
        assert found.username == "me"
        assert [want.id for want in found.page.items] == kept
        result, cli_sent = _cli(api, "wantlist", *argv)
        document = json.loads(result.stdout)
        rows = document["results"]
        assert [row["ref"] for row in rows] == [f"@r{i}" for i in kept]
        assert document["pagination"].get("next_cursor") == found.page.next_cursor
        assert cli_sent == sent
        if asked.get("for_sale"):
            shown = [row["market"] for row in rows]
            markets = [found.markets[i] for i in kept]
            assert [m["for_sale"] for m in shown] == [m.for_sale for m in markets]
            assert [m["lowest"] for m in shown] == [
                m.lowest.value for m in markets if m.lowest is not None
            ]

    def test_a_capped_scan_resumes_without_skipping_or_repeating(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """The least cap checks one want per run, even on a cold cache."""
        api = serve()
        kept: list[int] = []
        after = None
        for run in range(1, 12):
            with _fresh() as invocation:
                found = read_wants(
                    invocation,
                    for_sale=True,
                    after=after,
                    max_requests=MIN_FOR_SALE_REQUESTS,
                )
            kept += [want.id for want in found.page.items]
            after = found.page.next_cursor
            if after is None:
                break
            assert found.page.stop == ScanStop("max_requests", max_requests=3)
            assert len(api.sends) == 3 * run
        assert run == 10
        assert kept == [2, 5, 7]
        assert _checked(api) == list(range(1, 11))

    def test_a_429_keeps_what_was_checked(self, serve: Callable[..., _FakeAPI]) -> None:
        serve(_Market(answers={f"{_STATS}4": _too_many()}))
        with _fresh() as invocation:
            page = read_wants(invocation, for_sale=True).page
        assert [want.id for want in page.items] == [2]
        assert page.stop == ScanStop("rate_limited", retry_after=30)
        # Want 4, not checked, is where the next one starts.
        serve()
        with _fresh() as invocation:
            rest = read_wants(invocation, for_sale=True, after=page.next_cursor).page
        assert [want.id for want in rest.items] == [5, 7]
        assert rest.stop is None

    def test_a_want_not_in_the_cache_stays_undecided(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        api = serve()
        with Invocation() as invocation:
            read_wants(invocation, limit=100)
            read_wants(invocation, for_sale=True, max_requests=6)  # wants 1 to 4
        api.sends.clear()
        with Invocation(cache_scope="cache_only") as invocation:
            found = read_wants(invocation, for_sale=True)
        assert [want.id for want in found.page.items] == [2, 5, 6, 7, 8]
        assert list(found.markets) == [2]
        assert list(found.misses) == [5, 6, 7, 8]
        miss = found.misses[5]
        assert (miss.code, miss.entity) == ("cache_miss", Entity("want", "@r5"))
        result = CliRunner().invoke(
            cli, ["--cached", "get", "wantlist", "--for-sale", "--json"]
        )
        assert result.exit_code == 1
        rows = json.loads(result.stdout)["results"]
        assert [row["ref"] for row in rows if "error" in row] == [
            failure.entity.ref for failure in found.misses.values() if failure.entity
        ]
        assert api.sends == []

    def test_a_cap_an_earlier_read_spent(self, serve: Callable[..., _FakeAPI]) -> None:
        api = serve()
        with _fresh() as invocation:
            for artist_id in (1, 2, 3):
                read_artist(invocation, artist_id)
            found = read_wants(invocation, for_sale=True, after="2:4", max_requests=3)
        assert found.username is None
        assert found.page.items == []
        assert found.page.stop == ScanStop("max_requests", max_requests=3)
        assert found.page.next_cursor == "2:4"
        assert len(api.sends) == 3


def _flags(asked: dict[str, Any]) -> list[str]:
    """The flags of `get inventory` that ask for the same."""
    return [
        f"--{name.replace('_', '-')}" + ("" if value is True else f"={value}")
        for name, value in asked.items()
    ]


class TestInventory:
    @pytest.mark.parametrize(
        ("asked", "requests"),
        [
            ({}, [_INVENTORY]),
            ({"page": 3, "sort": "price", "desc": True}, [_INVENTORY]),
            ({"condition": "VG+", "sleeve": "vg"}, [_INVENTORY]),
            ({"ships_from": "germany", "limit": 60}, [_INVENTORY] * 2),
            (
                {"max_price": 15.0, "currency": "EUR", "limit": 80},
                [_INVENTORY] * 2,
            ),
            ({"in_wantlist": True}, [_IDENTITY, _WANTS, *[_INVENTORY] * 2]),
            ({"owned": True}, [_INVENTORY, _IDENTITY, _OWNED]),
            (
                {"in_wantlist": True, "owned": True, "limit": 50},
                [_IDENTITY, _WANTS, *[_INVENTORY] * 2, _OWNED],
            ),
        ],
    )
    def test_the_cli_shows_what_is_read(
        self,
        serve: Callable[..., _FakeAPI],
        asked: dict[str, Any],
        requests: list[str],
    ) -> None:
        api = serve()
        with _fresh() as invocation:
            found = read_inventory(invocation, "seller", **asked)
        sent = list(api.sends)
        assert _paths(sent) == requests
        assert found.page.items
        result, cli_sent = _cli(api, "inventory", "seller", *_flags(asked))
        document = json.loads(result.stdout)
        assert [row["listing"] for row in document["results"]] == [
            listing.id for listing in found.page.items
        ]
        pagination = document["pagination"]
        assert pagination.get("next_cursor") == found.page.next_cursor
        assert pagination.get("skipped_currency", 0) == found.skipped_currency
        assert cli_sent == sent

    def test_listings_match_by_their_release(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """Release 4 is wanted and owned; listing 4 is of release 149."""
        serve()
        with _fresh() as invocation:
            found = read_inventory(
                invocation, "seller", in_wantlist=True, owned=True, limit=100
            )
        assert {row.release.id: row.id for row in found.page.items} == {
            release_id: 153 - release_id for release_id in range(3, 11)
        }
        assert found.ownership is not None
        owned = {r.id: found.ownership.owned(r.release.id) for r in found.page.items}
        assert owned[149] == 2
        assert sum(count or 0 for count in owned.values()) == 2

    def test_no_user_is_needed_without_their_data(
        self, serve: Callable[..., _FakeAPI], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        api = serve()
        monkeypatch.delenv("DISCOGS_TOKEN")
        with _fresh() as invocation:
            assert read_inventory(invocation, "seller", condition="G").page.items
            sent = list(api.sends)
            with pytest.raises(UserRequiredError):
                read_inventory(invocation, "seller", in_wantlist=True)
            with pytest.raises(UserRequiredError):
                read_inventory(invocation, "seller", owned=True)
            with pytest.raises(UserRequiredError):
                read_wants(invocation)
        assert api.sends == sent

    @pytest.mark.parametrize(
        ("wants", "cap", "stop"),
        [
            (_too_many(), None, ScanStop("rate_limited", retry_after=30)),
            (None, 2, ScanStop("max_requests", max_requests=2)),
        ],
    )
    def test_a_part_of_the_wantlist_scans_nothing(
        self,
        serve: Callable[..., _FakeAPI],
        wants: httpx2.Response | None,
        cap: int | None,
        stop: ScanStop,
    ) -> None:
        api = serve(_Market(150, {(_WANTS, 2): wants} if wants else None))
        with _fresh() as invocation:
            found = read_inventory(
                invocation, "seller", in_wantlist=True, after="2:7", max_requests=cap
            )
        assert found.wants is not None
        assert (found.wants.read, found.wants.stop) == (100, stop)
        assert (found.page.items, found.page.total_items) == ([], None)
        assert (found.page.stop, found.page.next_cursor) == (stop, "2:7")
        assert _INVENTORY not in _paths(api.sends)

    def test_a_cap_spent_before_the_wantlist(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        api = serve()
        with _fresh() as invocation:
            read_artist(invocation, 1)
            found = read_inventory(
                invocation, "seller", in_wantlist=True, max_requests=1
            )
        assert found.wants is not None
        assert found.wants.stop == ScanStop("max_requests", max_requests=1)
        assert found.page.next_cursor == "1:0"
        assert len(api.sends) == 1

    def test_an_empty_wantlist_answers_from_one_page(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        api = serve(_Market(0))
        with _fresh() as invocation:
            found = read_inventory(invocation, "seller", in_wantlist=True)
        assert found.wants is not None
        assert found.wants.stop is None
        assert (found.page.items, found.page.total_items) == ([], 150)
        assert (found.page.stop, found.page.next_cursor) == (None, None)
        assert _paths(api.sends) == [_IDENTITY, _WANTS, _INVENTORY]

    def test_a_later_429_keeps_the_page(self, serve: Callable[..., _FakeAPI]) -> None:
        serve(_Market(answers={(_INVENTORY, 2): _too_many()}))
        with _fresh() as invocation:
            found = read_inventory(
                invocation, "seller", condition="VG+", limit=100, owned=True
            )
        assert len(found.page.items) == 75
        assert found.page.stop == ScanStop("rate_limited", retry_after=30)
        # Nothing more was asked, so no listing is known to be owned or not.
        assert found.ownership is not None
        assert found.ownership.owned(4) is None
        with _fresh() as invocation:
            serve(_Market(answers={_INVENTORY: _too_many()}))
            with pytest.raises(RateLimitError):
                read_inventory(invocation, "seller", condition="VG+")

    @pytest.mark.parametrize(
        ("missing", "error", "reason"),
        [
            (_WANTS, NotFoundError, None),
            (_INVENTORY, UnknownSellerError, "unknown_seller"),
            (_OWNED, NotFoundError, None),
        ],
    )
    def test_only_a_missing_inventory_is_an_unknown_seller(
        self,
        serve: Callable[..., _FakeAPI],
        missing: str,
        error: type[Exception],
        reason: str | None,
    ) -> None:
        api = serve(_Market(answers={missing: _not_found()}))
        with _fresh() as invocation:
            with pytest.raises(error) as raised:
                read_inventory(invocation, "seller", in_wantlist=True, owned=True)
            failure = classify(invocation, raised.value, Entity("inventory", "seller"))
        sent = list(api.sends)
        assert _paths(sent)[-1] == missing
        assert (failure.code, failure.reason) == ("not_found", reason)
        result, cli_sent = _cli(api, "inventory", "seller", "--in-wantlist", "--owned")
        shown = json_error(result)
        assert shown["code"] == "not_found"
        assert ("Check the username" in shown["hint"]) == (reason is not None)
        assert result.stderr == f"api: {len(sent)} requests\n"
        assert cli_sent == sent


class TestRejectedBeforeAnyRequest:
    @pytest.mark.parametrize(
        ("asked", "message"),
        [
            ({"max_price": 5, "currency": "EUR"}, "are for the wants for sale"),
            ({"max_requests": 9}, "are for the wants for sale"),
            ({"for_sale": True, "max_requests": 2}, r"at least 3 requests \(2 given"),
            ({"for_sale": True, "max_price": 5}, "needs its currency"),
            ({"for_sale": True, "currency": "EURO"}, "unknown currency 'EURO'"),
            ({"for_sale": True, "page": 2}, "from a cursor, not by page"),
            ({"after": "1:0"}, "this one goes by page"),
        ],
    )
    def test_wants(
        self, serve: Callable[..., _FakeAPI], asked: dict[str, Any], message: str
    ) -> None:
        api = serve()
        with Invocation() as invocation, pytest.raises(ValueError, match=message):
            read_wants(invocation, **asked)
        assert api.sends == []

    @pytest.mark.parametrize(
        ("asked", "message"),
        [
            ({"username": " "}, "username is blank"),
            ({"condition": "Generic"}, "condition 'Generic' is no Discogs grade"),
            ({"sleeve": "shiny"}, "sleeve 'shiny' is no Discogs grade"),
            ({"ships_from": ""}, "country to filter by is blank"),
            ({"max_price": 5}, "needs its currency"),
            ({"max_price": -1, "currency": "EUR"}, "must be 0 or more"),
            ({"max_price": float("nan"), "currency": "EUR"}, "must be 0 or more"),
            ({"currency": "EUR"}, "a currency is for a highest price"),
            ({"sort": "seller"}, "unknown sort key 'seller'"),
            ({"max_requests": 4}, "a request cap is for a filter or"),
            ({"owned": True, "max_requests": 0}, "must be 1 or more"),
            ({"in_wantlist": True, "page": 2}, "from a cursor, not by page"),
            ({"owned": True, "after": "1:0"}, "this one goes by page"),
        ],
    )
    def test_inventory(
        self, serve: Callable[..., _FakeAPI], asked: dict[str, Any], message: str
    ) -> None:
        api = serve()
        arguments: dict[str, Any] = {"username": "seller", **asked}
        with Invocation() as invocation, pytest.raises(ValueError, match=message):
            read_inventory(invocation, **arguments)
        assert api.sends == []
