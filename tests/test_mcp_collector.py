"""The MCP tools a collector shops with, `get_wantlist`, `get_seller_inventory` and
`get_lists`: what an answer holds, compared with what the CLI prints for the same
question, and how it tells data that could not be read from data that is not there.

The whole module skips where the `mcp` extra is not installed."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any, get_args

import httpx2
import pytest
from click.testing import CliRunner

pytest.importorskip("mcp")

import jsonschema  # comes with the MCP SDK

from agent_discogs.cli import cli
from agent_discogs.inventory import GRADES, INVENTORY_SORTS
from agent_discogs.mcp_server import lists, marketplace
from agent_discogs.mcp_server.contract import Answer
from agent_discogs.mcp_server.tools import TOOLS
from tests.conftest import RealSdk, _FakeAPI, _paths

ROOT = Path(__file__).resolve().parents[1]
_IDENTITY = "/oauth/identity"
_WANTS = "/users/me/wants"
_INVENTORY = "/users/seller/inventory"
_OWNED = "/users/me/collection/folders/0/releases"
_LISTS = "/users/me/lists"
_STATS = "/marketplace/stats/"

# Release: (copies for sale, lowest price, blocked from sale). Any other has none.
_MARKET = {
    2: (3, 12.5, False),
    4: (2, None, False),
    5: (1, 20.0, False),
    7: (2, 20.01, False),
    9: (4, 5.0, True),
}
# The record's and the sleeve's grade, the price and its currency, and the country of
# each listing. Listing `100 + i` is a copy of release `1 + i`, but listing 105 is of
# no release Discogs names, so no listing's own ID is that of its release.
_COPIES = [
    ("Mint (M)", "Generic", 30.0, "EUR", "Germany"),
    ("Near Mint (NM or M-)", "Very Good Plus (VG+)", 15.0, "EUR", "Germany"),
    ("Very Good Plus (VG+)", "Very Good (VG)", 15.01, "EUR", "France"),
    ("Very Good Plus (VG+)", "Near Mint (NM or M-)", 9.0, "USD", "France"),
    ("Very Good (VG)", "Very Good Plus (VG+)", 5.0, "EUR", "Germany"),
    ("Good (G)", "Good (G)", 1.0, "EUR", "Germany"),
]


class World:
    """Discogs as the user `me` sees it. They want releases 1 to `wants`, own release 4
    twice, release 104 once and `copies` others, and keep two lists; list 9 is another
    user's. `answers` maps a path, or a path and a page, to what is sent instead."""

    def __init__(self) -> None:
        self.wants = 10
        self.copies = 0
        self.answers: dict[Any, Any] = {}

    def __call__(self, path: str, params: dict[str, str]) -> object:
        page = int(params.get("page", 1))
        for key in ((path, page), path):
            if key in self.answers:
                return self.answers[key]
        if path == _IDENTITY:
            return {"id": 7, "username": "me"}
        if path.startswith(_STATS):
            number = int(path.removeprefix(_STATS))
            count, lowest, blocked = _MARKET.get(number, (0, None, False))
            price = {"value": lowest, "currency": params.get("curr_abbr", "USD")}
            return {
                "num_for_sale": count,
                "lowest_price": None if lowest is None else price,
                "blocked_from_sale": blocked,
            }
        if path == "/lists/123":
            return _LIST
        owned = [4, 104, 4, *range(1000, 1000 + self.copies)]
        key, rows = {
            _WANTS: ("wants", [_want(n) for n in range(1, self.wants + 1)]),
            _INVENTORY: ("listings", [_listing(i) for i in range(len(_COPIES))]),
            _OWNED: (
                "releases",
                [{"id": r, "instance_id": n} for n, r in enumerate(owned)],
            ),
            _LISTS: ("lists", _INDEX),
        }[path]
        per, size = int(params["per_page"]), len(rows)
        pages = {"page": page, "pages": -(-size // per), "items": size}
        return {
            "pagination": {**pages, "per_page": per},
            key: rows[(page - 1) * per : page * per],
        }


def _want(number: int) -> dict[str, Any]:
    release = {
        "id": number,
        "title": f"Album {number}",
        "year": 1990 + number,
        "artists": [{"id": 5, "name": "Artist"}],
        "labels": [{"id": 6, "name": "Label", "catno": f"L-{number}"}],
        "formats": [{"name": "Vinyl", "qty": "1", "descriptions": ["LP"]}],
    }
    own = {"notes": "sealed only", "rating": 4} if number == 2 else {}
    return {"id": number, "basic_information": release, **own}


def _listing(i: int) -> dict[str, Any]:
    condition, sleeve, price, currency, country = _COPIES[i]
    release = {"id": 1 + i, "title": f"Album {i}", "artist": "Artist", "format": "LP"}
    return {
        "id": 100 + i,
        "status": "For Sale",
        "condition": condition,
        "sleeve_condition": sleeve,
        "price": {"value": price, "currency": currency},
        "ships_from": country,
        "posted": "2024-09-18T10:00:00-07:00",
        "uri": f"https://www.discogs.com/sell/item/{100 + i}",
        "release": {} if i == 5 else release,
    }


_INDEX = [
    {
        "id": 123,
        "name": "Pressings",
        "description": "By [a3857]",
        "public": False,
        "date_added": "2016-05-31T09:36:21-07:00",
        "date_changed": "2016-06-02T09:36:21-07:00",
        "uri": "https://www.discogs.com/lists/me/123",
    },
    {"id": 124, "name": "Empty", "public": True},
]
_LIST = {
    "list_id": 123,
    "name": "Pressings",
    "description": "By [a3857]",
    "public": False,
    "url": "https://www.discogs.com/lists/pressings/123",
    "items": [
        {"type": "master", "id": 3719, "display_title": "M", "comment": "any"},
        {"type": "release", "id": 1, "display_title": "R", "comment": "line\nline"},
        {"type": "label", "id": 647, "display_title": "L", "comment": ""},
        {"type": "artist", "id": 3857, "display_title": "A"},
        {"type": "video", "id": 5, "display_title": "V", "comment": "see"},
        {"type": "release", "id": 1, "display_title": "R", "comment": "again"},
    ],
}


def _status(status: int) -> httpx2.Response:
    headers = {"Retry-After": "30"} if status == 429 else {}
    return httpx2.Response(status, json={"message": "no"}, headers=headers)


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, world: World) -> _FakeAPI:
    """`world`, for credentials that name a user. Calls share its cache."""
    monkeypatch.setenv("DISCOGS_TOKEN", "fake")
    return _FakeAPI(monkeypatch, world)


def result_of(name: str, arguments: dict[str, Any]) -> Any:
    """The result of a call, which fits the published schemas and says the same as text
    and as data."""
    tool = TOOLS[name]
    result: Any = tool.call(arguments, threading.Event())
    jsonschema.validate(result.structured_content, tool.listing().output_schema)
    assert json.loads(result.content[1].text) == result.structured_content
    if not result.is_error:
        jsonschema.validate(arguments, tool.listing().input_schema)
    return result


def ask(name: str, **arguments: Any) -> dict[str, Any]:
    result = result_of(name, arguments)
    assert not result.is_error, result.structured_content
    return result.structured_content


def error_of(name: str, **arguments: Any) -> dict[str, Any]:
    result = result_of(name, arguments)
    assert result.is_error
    answer = result.structured_content
    assert (answer["results"], answer["complete"], answer["next"]) == ([], False, None)
    return answer["error"]


def go_on(answer: dict[str, Any]) -> dict[str, Any]:
    return ask(answer["next"]["tool"], **answer["next"]["arguments"])


def printed(*argv: str) -> Any:
    """What `get ... --json` prints."""
    result = CliRunner().invoke(cli, ["get", *argv, "--json"])
    return json.loads(result.stdout)


def refs(answer: dict[str, Any]) -> list[Any]:
    return [row.get("ref") for row in answer["results"]]


def releases(*numbers: int) -> list[str]:
    return [f"@r{number}" for number in numbers]


def example(key: str) -> Any:
    """The row of `docs/mcp.md` that has `key`."""
    guide = (ROOT / "docs" / "mcp.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)```", guide, re.DOTALL)
    rows = [json.loads(block) for block in blocks]
    (row,) = [row for row in rows if key in row]
    return row


def test_the_choices_are_those_of_the_application() -> None:
    assert get_args(marketplace.Grade) == tuple(GRADES.values())
    assert get_args(marketplace.Sort) == INVENTORY_SORTS


@pytest.mark.usefixtures("api")
@pytest.mark.parametrize("page", [999_999_997, 999_999_999])
@pytest.mark.parametrize(
    ("name", "given"),
    [
        ("get_wantlist", {"for_sale": True}),
        ("get_seller_inventory", {"username": "seller", "ships_from": "germany"}),
    ],
)
def test_the_last_page_number_still_goes_on(
    name: str, given: dict[str, Any], page: int
) -> None:
    whole = ask(name, **given, limit=100, max_requests=50)["results"]
    answer = ask(name, **given, limit=1, after=f"{page}:0")
    rows = answer["results"]
    while answer["next"] is not None:
        answer = go_on(answer)
        rows += answer["results"]
    assert len(rows) > 2
    assert rows == whole


class TestWantlist:
    def test_a_page_is_the_one_the_cli_prints(self, api: _FakeAPI) -> None:
        answer = ask("get_wantlist", limit=3)
        assert answer["results"] == printed("wantlist", "--limit=3")["results"]
        assert answer["results"][1]["notes"] == "sealed only"
        assert (answer["page"]["total_items"], answer["page"]["total_pages"]) == (10, 4)
        assert (answer["complete"], answer["stop"]) == (True, None)
        assert answer["next"]["arguments"] == {"limit": 3, "page": 2}
        assert refs(go_on(answer)) == releases(4, 5, 6)
        assert _paths(api.sends) == [_IDENTITY, _WANTS, _WANTS]

    @pytest.mark.parametrize(
        ("asked", "argv", "kept"),
        [
            ({}, [], [2, 4, 5, 7]),
            ({"currency": "GBP"}, ["--currency=GBP"], [2, 4, 5, 7]),
            # Exactly the price is kept; no price, or a cent more, is not.
            (
                {"max_price": 20, "currency": "EUR"},
                ["--max-price=20", "--currency=EUR"],
                [2, 5],
            ),
            (
                {"max_price": 0, "currency": "EUR"},
                ["--max-price=0", "--currency=EUR"],
                [],
            ),
        ],
    )
    def test_what_is_for_sale_is_what_the_cli_prints(
        self, api: _FakeAPI, asked: dict[str, Any], argv: list[str], kept: list[int]
    ) -> None:
        answer = ask("get_wantlist", for_sale=True, max_requests=60, **asked)
        assert len(api.sends) == answer["cost"]["requests"] == 12
        document = printed("wantlist", "--for-sale", *argv)
        assert answer["results"] == document["results"]
        assert refs(answer) == releases(*kept)
        assert (answer["complete"], answer["next"]) == (True, None)
        if "currency" in asked:
            sent = [p for path, p in api.sends if path.startswith(_STATS)]
            assert {p["curr_abbr"] for p in sent} == {asked["currency"]}

    def test_the_least_cap_checks_one_want_a_call(self, api: _FakeAPI) -> None:
        """Even when nothing is cached for the call that goes on."""
        answer = ask("get_wantlist", for_sale=True, max_requests=3, cache="fresh")
        found = refs(answer)
        calls = 1
        while answer["next"] is not None:
            assert (answer["complete"], answer["stop"]["reason"]) == (
                *(False, "max_requests"),
            )
            assert answer["cost"]["requests"] == 3
            answer = go_on(answer)
            found += refs(answer)
            calls += 1
        assert (calls, found) == (10, releases(2, 4, 5, 7))
        checked = [p for p in _paths(api.sends) if p.startswith(_STATS)]
        assert checked == [f"{_STATS}{n}" for n in range(1, 11)]

    def test_the_default_cap_stops_in_the_middle_of_a_page(self, api: _FakeAPI) -> None:
        answer = ask("get_wantlist", for_sale=True)
        assert len(api.sends) == 10  # the username, the wants and 8 checks
        assert refs(answer) == releases(2, 4, 5, 7)
        assert answer["next"]["arguments"] == {"for_sale": True, "after": "2:8"}
        rest = result_of("get_wantlist", answer["next"]["arguments"])
        assert rest.structured_content["results"] == []
        assert "No want found, and nothing is left to read." in rest.content[0].text
        assert len(api.sends) == 12

    def test_nothing_found_so_far_is_no_absence(self, api: _FakeAPI) -> None:
        result = result_of("get_wantlist", {"for_sale": True, "max_requests": 3})
        assert result.structured_content["results"] == []
        assert "What was not read may still match." in result.content[0].text
        assert len(api.sends) == 3

    def test_a_want_the_cache_cannot_check_is_told_apart(self, api: _FakeAPI) -> None:
        ask("get_wantlist", for_sale=True, max_requests=6)  # wants 1 to 4
        del api.sends[:]
        result = result_of("get_wantlist", {"for_sale": True, "cache": "cached"})
        answer = result.structured_content
        assert not result.is_error
        assert refs(answer) == releases(2, 4, 5, 6, 7)
        assert ["market" in row for row in answer["results"]] == [
            *(True, True, False, False, False)
        ]
        error = answer["results"][2]["error"]
        assert error["code"] == "cache_miss"
        assert "for the Marketplace numbers of @r5" in error["message"]
        assert "3 of them could not be checked" in result.content[0].text
        assert api.sends == []

    def test_a_rate_limit_keeps_what_was_checked(
        self, api: _FakeAPI, world: World
    ) -> None:
        world.answers = {f"{_STATS}4": _status(429)}
        answer = ask("get_wantlist", for_sale=True)
        assert refs(answer) == releases(2)
        stop = answer["stop"]
        assert (stop["reason"], stop["retry_after"]) == ("rate_limited", 30)
        assert _paths(api.sends)[-1] == f"{_STATS}4"
        world.answers = {}
        assert refs(go_on(answer)) == releases(4, 5, 7)

    def test_an_empty_wantlist(self, api: _FakeAPI, world: World) -> None:
        world.wants = 0
        answer = ask("get_wantlist", for_sale=True)
        assert (answer["results"], answer["complete"]) == ([], True)
        assert answer["page"]["total_items"] == 0
        assert len(api.sends) == 2

    def test_a_failure_is_the_whole_calls(self, api: _FakeAPI, world: World) -> None:
        assert error_of("get_wantlist", cache="cached")["code"] == "cache_miss"
        world.answers = {_WANTS: _status(404)}
        error = error_of("get_wantlist")
        assert error["code"] == "not_found"
        assert "seller" not in error["message"]
        world.answers = {_WANTS: _status(403)}
        assert "what this call asks for" in error_of("get_wantlist")["message"]
        world.answers = {_WANTS: _status(429)}
        assert error_of("get_wantlist")["retry_after"] == 30
        assert _paths(api.sends) == [_IDENTITY, *[_WANTS] * 3]

    def test_the_guide_shows_a_row(self, api: _FakeAPI) -> None:
        shown = example("market")
        answer = ask("get_wantlist", for_sale=True, max_price=20, currency="EUR")
        assert set(shown) == set(answer["results"][0])
        assert answer["results"][0]["market"] == shown["market"]
        assert api.sends


class TestInventory:
    @pytest.mark.parametrize(
        ("asked", "kept", "requests"),
        [
            ({}, [100, 101, 102, 103, 104], [_INVENTORY]),
            (
                {"page": 2, "limit": 2, "sort": "price", "desc": True},
                [102, 103],
                [_INVENTORY],
            ),
            ({"limit": 1, "sort": "artist"}, [100], [_INVENTORY]),
            ({"condition": "VG+"}, [100, 101, 102, 103], [_INVENTORY]),
            # A generic sleeve has no grade.
            ({"sleeve": "VG+"}, [101, 103, 104], [_INVENTORY]),
            ({"ships_from": "germany", "limit": 2}, [100, 101], [_INVENTORY]),
            # Exactly the price is kept, and no price is converted.
            ({"max_price": 15, "currency": "EUR"}, [101, 104, 105], [_INVENTORY]),
            (
                {"in_wantlist": True, "after": "2:3"},
                [103, 104],
                [_IDENTITY, _WANTS, _INVENTORY],
            ),
            (
                {"owned": True, "limit": 6},
                [100, 101, 102, 103, 104, 105],
                [_INVENTORY, _IDENTITY, _OWNED],
            ),
            (
                {"in_wantlist": True, "owned": True, "condition": "VG+"},
                [100, 101, 102, 103],
                [_IDENTITY, _WANTS, _INVENTORY, _OWNED],
            ),
        ],
    )
    def test_a_page_is_the_one_the_cli_prints(
        self,
        api: _FakeAPI,
        asked: dict[str, Any],
        kept: list[int],
        requests: list[str],
    ) -> None:
        answer = ask("get_seller_inventory", username="seller", **asked)
        assert _paths(api.sends) == requests
        flags = [
            f"--{name.replace('_', '-')}" + ("" if value is True else f"={value}")
            for name, value in asked.items()
        ]
        document = printed("inventory", "seller", *flags)
        assert answer["results"] == document["results"]
        assert [row["listing"] for row in answer["results"]] == kept
        for read in ("wantlist", "collection"):
            shown = document.get(read)
            assert answer[read] == (shown and {**shown, "stop_reason": None})
        assert answer["skipped_currency"] == document["pagination"].get(
            "skipped_currency"
        )
        assert answer["complete"] is True
        sent = next(params for path, params in api.sends if path == _INVENTORY)
        assert sent.get("sort") == asked.get("sort")
        assert (sent.get("sort_order") == "desc") == asked.get("desc", False)

    def test_ownership_is_the_releases_not_the_listings(self, api: _FakeAPI) -> None:
        """The user owns releases 4 and 104. Listing 104 is a copy of release 5."""
        result = result_of(
            "get_seller_inventory", {"username": "seller", "owned": True, "limit": 6}
        )
        rows = {r["listing"]: r for r in result.structured_content["results"]}
        assert {n: row["owned"] for n, row in rows.items()} == {
            100: 0,
            101: 0,
            102: 0,
            103: 2,
            104: 0,
            105: None,  # Discogs names no release
        }
        assert "ref" not in rows[105]
        said = "Of a release the user owns: 1. Not known: 1."
        assert said in result.content[0].text
        assert len(api.sends) == 3

    def test_a_listing_in_another_currency_is_counted(self, api: _FakeAPI) -> None:
        asked = {"username": "seller", "max_price": 15, "currency": "EUR"}
        result = result_of("get_seller_inventory", asked)
        assert result.structured_content["skipped_currency"] == 1
        assert "Left out for their currency: 1." in result.content[0].text
        assert len(api.sends) == 1

    def test_only_the_users_data_needs_a_user(
        self, real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch, world: World
    ) -> None:
        """A consumer key and secret, through the client they build."""
        monkeypatch.delenv("DISCOGS_TOKEN")
        monkeypatch.setenv("DISCOGS_CONSUMER_KEY", "key")
        monkeypatch.setenv("DISCOGS_CONSUMER_SECRET", "s3cret")
        world.answers = {"/lists/123": {**_LIST, "public": True}}
        real_sdk.respond = lambda request: httpx2.Response(
            200, json=world(request.url.path, dict(request.url.params))
        )
        assert len(ask("get_seller_inventory", username="seller")["results"]) == 5
        (found,) = ask("get_lists", list_id=123)["results"]
        assert (found["public"], len(found["items"])) == (True, 6)
        assert [client.auth_mode for client in real_sdk.clients] == ["consumer"] * 2
        for name, extra in (
            ("get_seller_inventory", {"username": "seller", "in_wantlist": True}),
            ("get_seller_inventory", {"username": "seller", "owned": True}),
            ("get_wantlist", {}),
            ("get_lists", {}),
        ):
            error = error_of(name, **extra)
            assert error["code"] == "auth_required"
            assert "name an app, not a user" in error["message"]
            # Those in the environment win over a token `auth login` stores.
            assert "auth login" not in error["advice"]
        # The same key can read a public list but not someone else's private one.
        real_sdk.respond = lambda _request: _status(401)
        denied = error_of("get_lists", list_id=9)
        assert denied["code"] == "auth_required"
        assert "private list" in denied["advice"]
        assert "credentials are wrong" not in denied["advice"]
        assert real_sdk.sends == [_INVENTORY, "/lists/123", "/lists/9"]

    def test_a_part_of_the_wantlist_scans_nothing(
        self, api: _FakeAPI, world: World
    ) -> None:
        world.wants = 150
        asked = {"username": "seller", "in_wantlist": True, "max_requests": 2}
        result = result_of("get_seller_inventory", {**asked, "after": "2:3"})
        answer = result.structured_content
        assert answer["results"] == []
        assert answer["wantlist"] == {
            "complete": False,
            "wants_read": 100,
            "total_wants": 150,
            "stop_reason": "max_requests",
        }
        assert (answer["complete"], answer["page"]["total_items"]) == (False, None)
        assert "says nothing about the seller" in answer["stop"]["advice"]
        assert "What was not read may still match." in result.content[0].text
        # The call that goes on finds the first part in the cache.
        assert answer["next"]["arguments"] == {**asked, "after": "2:3"}
        rest = go_on(answer)
        assert rest["wantlist"]["complete"] is True
        assert [row["listing"] for row in rest["results"]] == [103, 104]
        assert _paths(api.sends) == [_IDENTITY, _WANTS, _WANTS, _INVENTORY]

    @pytest.mark.parametrize("policy", [{"cache": "fresh"}, {"max_age_seconds": 0}])
    @pytest.mark.parametrize(("wants", "cap"), [(150, 2), (10, 2), (10, 1)])
    def test_a_read_that_cannot_get_further_says_so(
        self, api: _FakeAPI, world: World, wants: int, cap: int, policy: dict[str, Any]
    ) -> None:
        """Whether the cap ended the wantlist or left nothing for the listings."""
        world.wants = wants
        asked = {"username": "seller", "in_wantlist": True, **policy}
        answer = ask("get_seller_inventory", **asked, max_requests=cap)
        assert answer["stop"]["reason"] == "max_requests"
        assert (answer["next"], answer["page"]["has_next"]) == (None, False)
        assert "with a higher `max_requests`" in answer["stop"]["advice"]
        assert "`next` to go on" not in answer["stop"]["advice"]
        assert _INVENTORY not in _paths(api.sends)
        assert ask("get_seller_inventory", **asked, max_requests=4)["results"]

    @pytest.mark.parametrize("age", [None, 60])
    def test_an_age_limit_warns_that_the_next_call_may_not_get_further(
        self, api: _FakeAPI, monkeypatch: pytest.MonkeyPatch, age: int | None
    ) -> None:
        now = [1000.0]
        monkeypatch.setattr("time.monotonic", lambda: now[0])
        asked = {"username": "seller", "in_wantlist": True, "max_requests": 2}
        asked |= {} if age is None else {"max_age_seconds": age}
        answer = ask("get_seller_inventory", **asked)
        assert answer["next"]["arguments"] == {**asked, "after": "1:0"}
        assert answer["page"]["has_next"] is True
        advice = answer["stop"]["advice"]
        assert ("If it stops here again, raise" in advice) == (age is not None)
        sent = [_IDENTITY, _WANTS]
        now[0] += 61
        rest = go_on(answer)
        if age is not None:  # what was read is too old: the same requests, and stop
            assert (rest["results"], rest["next"]) == ([], answer["next"])
            sent *= 2
            now[0] += 59
            rest = go_on(rest)
        assert [row["listing"] for row in rest["results"]] == [100, 101, 102, 103, 104]
        assert _paths(api.sends) == [*sent, _INVENTORY]

    def test_a_rate_limit_on_the_wantlist(self, api: _FakeAPI, world: World) -> None:
        world.answers = {_IDENTITY: _status(429)}
        answer = ask("get_seller_inventory", username="seller", in_wantlist=True)
        assert answer["wantlist"]["stop_reason"] == "rate_limited"
        assert answer["stop"]["retry_after"] == 30
        assert answer["next"]["arguments"]["after"] == "1:0"
        assert _paths(api.sends) == [_IDENTITY]

    def test_a_wantlist_that_changed_meanwhile(
        self, api: _FakeAPI, world: World
    ) -> None:
        world.wants = 150
        changed = {"page": 2, "pages": 2, "items": 149, "per_page": 100}
        world.answers = {(_WANTS, 2): {"pagination": changed, "wants": [_want(101)]}}
        answer = ask("get_seller_inventory", username="seller", in_wantlist=True)
        assert (answer["stop"]["reason"], answer["next"]) == ("listing_changed", None)
        advice = answer["stop"]["advice"]
        assert '`cache` set to "fresh" and without `max_age_seconds`' in advice
        assert _INVENTORY not in _paths(api.sends)

    def test_an_empty_wantlist_is_an_answer(self, api: _FakeAPI, world: World) -> None:
        world.wants = 0
        asked = {"username": "seller", "in_wantlist": True, "owned": True}
        result = result_of("get_seller_inventory", asked)
        answer = result.structured_content
        assert (answer["results"], answer["complete"]) == ([], True)
        assert (answer["stop"], answer["next"], answer["collection"]) == (
            *(None, None, None),
        )
        assert answer["wantlist"]["complete"] is True
        assert answer["page"]["total_items"] == 6
        assert "wantlist is empty" in result.content[0].text
        assert _paths(api.sends) == [_IDENTITY, _WANTS, _INVENTORY]

    def test_an_empty_wantlist_is_known_before_the_listings_are(
        self, api: _FakeAPI, world: World
    ) -> None:
        world.wants = 0
        asked = {"username": "seller", "in_wantlist": True, "max_requests": 2}
        result = result_of("get_seller_inventory", asked)
        answer = result.structured_content
        assert (answer["complete"], answer["wantlist"]["complete"]) == (False, True)
        assert "wantlist is empty" in result.content[0].text
        assert "may still match" not in result.content[0].text
        assert _paths(api.sends) == [_IDENTITY, _WANTS]

    def test_a_part_of_the_collection_leaves_the_rest_unknown(
        self, api: _FakeAPI, world: World
    ) -> None:
        world.copies = 150
        asked = {"username": "seller", "owned": True, "max_requests": 3}
        answer = ask("get_seller_inventory", **asked)
        # A copy in the part read counts, and no other release is said not owned.
        assert [row["owned"] for row in answer["results"]] == [
            None,
            None,
            None,
            2,
            None,
        ]
        assert answer["collection"] == {
            "complete": False,
            "records_read": 100,
            "total_records": 153,
            "stop_reason": "max_requests",
        }
        assert (answer["complete"], answer["stop"]["reason"]) == (False, "max_requests")
        assert "Repeat this call: it goes on" in answer["stop"]["advice"]
        # `next` is the listings that follow, and the same call decides these.
        assert answer["next"]["arguments"] == {**asked, "page": 2}
        assert "`next` is about the listings after these" in answer["stop"]["advice"]
        again = ask("get_seller_inventory", **asked)
        assert [row["owned"] for row in again["results"]] == [0, 0, 0, 2, 0]
        assert again["cost"]["requests"] == 1
        assert _paths(api.sends) == [_INVENTORY, _IDENTITY, _OWNED, _OWNED]

    @pytest.mark.parametrize(
        ("asked", "answers", "said"),
        [
            ({"max_requests": 1, "cache": "fresh"}, {}, "a higher `max_requests`"),
            ({}, {_OWNED: _status(429)}, "wait 30 seconds"),
            (
                {},
                {_OWNED: httpx2.Response(429, json={})},
                "wait a minute",
            ),
            (
                {},
                {
                    _OWNED: {
                        "pagination": {"page": 1, "pages": 1, "items": 9},
                        "releases": [{"id": 4, "instance_id": 1}],
                    }
                },
                '`cache` set to "fresh" and without `max_age_seconds`',
            ),
        ],
    )
    def test_the_advice_about_a_collection_follows_why_it_stopped(
        self,
        api: _FakeAPI,
        world: World,
        asked: dict[str, Any],
        answers: dict[Any, Any],
        said: str,
    ) -> None:
        world.answers = answers
        answer = ask(
            "get_seller_inventory", username="seller", owned=True, limit=6, **asked
        )
        assert len(answer["results"]) == 6
        assert answer["results"][0]["owned"] is None
        assert (answer["complete"], answer["next"]) == (False, None)
        assert said in answer["stop"]["advice"]
        assert "`next`" not in answer["stop"]["advice"]
        assert api.sends

    def test_a_scan_that_spent_the_cap_leaves_ownership_unknown(
        self, api: _FakeAPI, world: World
    ) -> None:
        first = {"page": 1, "pages": 2, "items": 101, "per_page": 100}
        rows = {"pagination": first, "listings": [_listing(3)]}
        world.answers = {(_INVENTORY, 1): rows}
        asked = {"username": "seller", "sleeve": "NM", "owned": True}
        answer = ask("get_seller_inventory", **asked, max_requests=1)
        assert answer["results"][0]["owned"] is None
        assert answer["next"]["arguments"]["after"] == "2:100"
        assert answer["collection"]["records_read"] == 0
        assert "Nor was the user's collection read whole" in answer["stop"]["advice"]
        assert len(api.sends) == 1

    @pytest.mark.parametrize("missing", [_IDENTITY, _WANTS, _INVENTORY, _OWNED])
    def test_only_a_missing_inventory_is_an_unknown_seller(
        self, api: _FakeAPI, world: World, missing: str
    ) -> None:
        world.answers = {missing: _status(404)}
        error = error_of(
            "get_seller_inventory", username="seller", in_wantlist=True, owned=True
        )
        assert (error["code"], error["retryable"]) == ("not_found", False)
        about_the_seller = "knows no seller" in error["message"]
        assert about_the_seller == (missing == _INVENTORY)
        nothing = "says nothing about the seller" in error["advice"]
        assert nothing == (missing != _INVENTORY)
        assert _paths(api.sends)[-1] == missing

    def test_the_guide_shows_a_row(self, api: _FakeAPI) -> None:
        shown = example("listing")
        answer = ask("get_seller_inventory", username="seller", owned=True)
        assert set(shown) == set(answer["results"][0])
        assert set(shown) == set(marketplace.Listing.model_fields)
        # The grades as they are sent, of the listing in France.
        row = answer["results"][2]
        assert [shown[k] for k in ("condition", "sleeve")] == [
            *(row["condition"], row["sleeve"])
        ]
        assert api.sends


class TestLists:
    def test_the_users_lists_are_those_the_cli_prints(self, api: _FakeAPI) -> None:
        answer = ask("get_lists", limit=1)
        assert answer["results"] == printed("lists", "--limit=1")["results"]
        assert answer["results"][0]["public"] is False
        assert answer["next"]["arguments"] == {"limit": 1, "page": 2}
        assert [found["id"] for found in go_on(answer)["results"]] == [124]
        assert _paths(api.sends) == [_IDENTITY, _LISTS, _LISTS]

    def test_a_list_keeps_its_order_comments_and_types(self, api: _FakeAPI) -> None:
        result = result_of("get_lists", {"list_id": 123})
        answer = result.structured_content
        (found,) = answer["results"]
        assert found == printed("list", "123")
        items = [
            (i.get("ref"), i.get("type"), i.get("comment")) for i in found["items"]
        ]
        assert items == [
            ("@m3719", None, "any"),
            ("@r1", None, "line\nline"),
            ("@l647", None, None),
            ("@a3857", None, None),
            (None, "video", "see"),
            ("@r1", None, "again"),
        ]
        assert (answer["page"], answer["next"], answer["complete"]) == (
            None,
            None,
            True,
        )
        assert "Items in list 123: 6." in result.content[0].text
        assert _paths(api.sends) == ["/lists/123"]

    def test_a_list_without_items_says_so(self, api: _FakeAPI, world: World) -> None:
        world.answers = {"/lists/124": {"list_id": 124, "name": "Empty", "items": []}}
        (found,) = ask("get_lists", list_id=124)["results"]
        assert found["items"] == []
        # The user's lists do not say what is in them.
        assert "items" not in ask("get_lists")["results"][1]
        assert len(api.sends) == 3

    @pytest.mark.parametrize(
        "sent", [{"list_id": 124, "name": "Cut"}, {**_LIST, "list_id": 125}]
    )
    def test_a_list_that_is_not_the_one_asked_for_is_no_empty_list(
        self, api: _FakeAPI, world: World, sent: dict[str, Any]
    ) -> None:
        world.answers = {"/lists/124": sent}
        error = error_of("get_lists", list_id=124)
        assert error["code"] == "bad_response"
        assert "for list 124" in error["message"]
        assert len(api.sends) == 1

    @pytest.mark.parametrize(
        ("status", "code", "said"),
        [
            (404, "not_found", "no list 9"),
            (403, "forbidden", "request for list 9"),
            (401, "auth_required", "for list 9"),
        ],
    )
    def test_a_list_these_credentials_cannot_read(
        self, api: _FakeAPI, world: World, status: int, code: str, said: str
    ) -> None:
        world.answers = {"/lists/9": _status(status)}
        error = error_of("get_lists", list_id=9)
        assert (error["code"], error["retryable"]) == (code, False)
        assert said in error["message"]
        if code != "forbidden":
            assert "private list of another user" in error["advice"]
        if code == "auth_required":
            assert "`get_details` for a public release" in error["advice"]
            assert '"fresh"' in error["advice"]
            assert "Never ask for a credential" in error["advice"]
        assert _paths(api.sends) == ["/lists/9"]

    def test_the_guide_shows_a_list(self, api: _FakeAPI) -> None:
        shown = example("items")
        found = lists.UserList.model_validate(shown)
        assert found.items
        assert set(shown) == set(ask("get_lists", list_id=123)["results"][0])
        assert api.sends


@pytest.mark.parametrize(
    ("name", "arguments", "said"),
    [
        ("get_wantlist", {"max_price": 5, "currency": "EUR"}, "only with `for_sale`"),
        ("get_wantlist", {"currency": "EUR"}, "only with `for_sale`"),
        ("get_wantlist", {"max_requests": 9}, "max_requests: nothing in this call"),
        ("get_wantlist", {"for_sale": True, "max_requests": 2}, "3 or more"),
        ("get_wantlist", {"for_sale": True, "max_price": 5}, "in which `currency`"),
        ("get_wantlist", {"for_sale": True, "currency": "EURO"}, "currency: "),
        ("get_wantlist", {"for_sale": True, "page": 2}, "page: a filtered list"),
        ("get_wantlist", {"after": "1:0"}, "after: only a filtered list"),
        ("get_wantlist", {"for_sale": True, "after": "2:3.4"}, "after: "),
        ("get_wantlist", {"limit": 101}, "limit: "),
        ("get_wantlist", {"page": 0}, "page: "),
        ("get_seller_inventory", {}, "username: "),
        ("get_seller_inventory", {"username": " "}, "username: a seller's"),
        ("get_seller_inventory", {"username": ".."}, "username: a seller's"),
        ("get_seller_inventory", {"username": "a\ud800"}, "username: a seller's"),
        (
            "get_seller_inventory",
            {"username": "s", "ships_from": "a\ud800"},
            "ships_from: a country",
        ),
        (
            "get_seller_inventory",
            {"username": "s", "condition": "Generic"},
            "condition: ",
        ),
        ("get_seller_inventory", {"username": "s", "sleeve": "vg"}, "sleeve: "),
        ("get_seller_inventory", {"username": "s", "ships_from": " "}, "ships_from: a"),
        (
            "get_seller_inventory",
            {"username": "s", "ships_from": "\x1c"},
            "ships_from: a country",
        ),
        ("get_seller_inventory", {"username": "s", "max_price": 5}, "each needs the"),
        (
            "get_seller_inventory",
            {"username": "s", "currency": "EUR"},
            "each needs the",
        ),
        (
            "get_seller_inventory",
            {"username": "s", "max_price": -1, "currency": "EUR"},
            "max_price: ",
        ),
        (
            "get_seller_inventory",
            {"username": "s", "max_price": float("nan"), "currency": "EUR"},
            "max_price: ",
        ),
        ("get_seller_inventory", {"username": "s", "sort": "seller"}, "sort: "),
        ("get_seller_inventory", {"username": "s", "desc": True}, "desc: needs `sort`"),
        (
            "get_seller_inventory",
            {"username": "s", "max_requests": 4},
            "nothing in this",
        ),
        (
            "get_seller_inventory",
            {"username": "s", "in_wantlist": True, "page": 1},
            "page: a filtered list",
        ),
        (
            "get_seller_inventory",
            {"username": "s", "owned": True, "after": "1:0"},
            "after: only a filtered list",
        ),
        ("get_lists", {"list_id": 0}, "list_id: "),
        ("get_lists", {"list_id": "@l647"}, "list_id: a list ID is a number alone"),
        ("get_lists", {"list_id": "123"}, "list_id: a list ID is a number alone"),
        ("get_lists", {"list_id": True}, "list_id: a list ID is a number alone"),
        ("get_lists", {"list_id": 123, "page": 1}, "page and limit: not with"),
        ("get_lists", {"list_id": 123, "limit": 5}, "page and limit: not with"),
        ("get_lists", {"max_requests": 5}, "an unknown argument"),
    ],
)
def test_what_a_tool_does_not_take_sends_nothing(
    api: _FakeAPI, name: str, arguments: dict[str, Any], said: str
) -> None:
    error = error_of(name, **arguments)
    assert error["code"] == "invalid_argument"
    assert said in error["message"]
    assert "\ud800" not in error["message"]
    assert api.sends == []


@pytest.mark.parametrize("name", ["get_wantlist", "get_seller_inventory", "get_lists"])
def test_a_client_learns_what_is_personal_and_what_it_costs(name: str) -> None:
    listing = TOOLS[name].listing()
    description = listing.description or ""
    assert "the user's own" in description
    assert "credentials that name a user" in description
    assert "one request" in description
    required = set((listing.output_schema or {})["required"])
    assert required >= set(Answer.model_fields)
