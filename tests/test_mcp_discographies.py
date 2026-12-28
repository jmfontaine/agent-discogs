"""`get_releases` and `get_versions` of the MCP server, over the real Discogs client:
the rows and the requests of the same `get ... --json` command, how each list goes on,
the marks and Marketplace numbers of the rows, and what stops or refuses a call.

The whole module skips where the `mcp` extra is not installed."""

from __future__ import annotations

import asyncio
import json
import re
import threading
from pathlib import Path
from typing import Any, get_args

import httpx2
import pytest
from click.testing import CliRunner

pytest.importorskip("mcp")

from agent_discogs.cli import cli
from agent_discogs.config import RELEASE_TYPES
from agent_discogs.discography import RELEASE_SORTS, VERSION_SORTS
from agent_discogs.mcp_server.contract import Answer
from agent_discogs.mcp_server.discographies import (
    ReleasesArguments,
    VersionsArguments,
)
from agent_discogs.mcp_server.tools import TOOLS
from tests.conftest import RealSdk, _FakeAPI, _paths, call_tool

ROOT = Path(__file__).resolve().parents[1]
ARTIST = "/artists/1/releases"
LABEL = "/labels/1/releases"
VERSIONS = "/masters/1/versions"
STATS = "/marketplace/stats/"
ROWS = 250  # three pages of a scan


class World:
    """Artist, label and master 1, each with 250 rows. Every tenth passes the filters:
    role `Remix`, year 1999, not unofficial. Rows of the artist with an odd number are
    masters, and each row of the label at 20, 40, ... repeats the one before. Release 2
    is of master 1, release 3 of none. Row 1 has no counts for the user.

    The stats: 1 has a price, 2 has copies without one, 3 has none, 4 is blocked, the
    others are as 1. `failing` maps a path, or a path and page, to its status."""

    def __init__(self) -> None:
        self.failing: dict[str | tuple[str, int], int] = {}

    def _row(self, key: str, number: int) -> dict[str, Any]:
        passes = number % 10 == 0
        stats = {"community": {"in_collection": 40 + number, "in_wantlist": 0}}
        if number > 1:
            stats["user"] = {"in_collection": number % 3, "in_wantlist": number % 2}
        row = {"id": number, "title": f"Row {number}", "stats": stats, "catno": "C1"}
        if key == "versions":
            kind = "LP" if passes else "LP, Unofficial Release"
            return row | {"format": kind, "released": "1994-05-00", "country": "US"}
        row |= {"year": 1999 if passes else 1985, "artist": "Ann"}
        return row | {"role": "Remix, Producer" if passes else "Main"}

    def _rows(self, path: str) -> list[dict[str, Any]]:
        key = path.rsplit("/", 1)[1]
        rows = [self._row(key, number) for number in range(1, ROWS + 1)]
        if path == ARTIST:
            for row in rows:
                row["type"] = "master" if row["id"] % 2 else "release"
        if path == LABEL:
            for number in range(20, ROWS + 1, 20):
                rows[number - 2] = rows[number - 1]
        return rows

    def __call__(self, path: str, params: dict[str, str]) -> object:
        page = int(params.get("page", 1))
        status = self.failing.get(path) or self.failing.get((path, page))
        if status is not None:
            headers = {"Retry-After": "7"} if status == 429 else {}
            return httpx2.Response(status, headers=headers, json={"message": "no"})
        if path.startswith(STATS):
            number = int(path.removeprefix(STATS))
            price = {"value": 9.5, "currency": params.get("curr_abbr", "EUR")}
            return {
                "num_for_sale": None if number in (3, 4) else 6,
                "lowest_price": None if number in (2, 3, 4) else price,
                "blocked_from_sale": number == 4,
            }
        if path in (ARTIST, LABEL, VERSIONS):
            per, rows = int(params["per_page"]), self._rows(path)
            pages = {"page": page, "pages": -(-ROWS // per), "items": ROWS}
            return {
                "pagination": pages | {"per_page": per},
                path.rsplit("/", 1)[1]: rows[(page - 1) * per : page * per],
            }
        master = {"/releases/2": 1}.get(path)
        return {"id": 2, "title": "Private \x1b[2J words", "master_id": master}


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, world: World) -> _FakeAPI:
    monkeypatch.setenv("DISCOGS_TOKEN", "fake")
    return _FakeAPI(monkeypatch, world)


def answer_of(tool: str, **arguments: Any) -> dict[str, Any]:
    result = call_tool(tool, arguments)
    assert not result.is_error, result.content[0].text
    return result.structured_content


def follow(continuation: dict[str, Any]) -> dict[str, Any]:
    return answer_of(continuation["tool"], **continuation["arguments"])


def refs(answer: dict[str, Any]) -> list[str]:
    return [row["ref"] for row in answer["results"]]


def test_a_client_discovers_what_each_list_takes() -> None:
    releases = TOOLS["get_releases"].listing().input_schema["properties"]
    versions = TOOLS["get_versions"].listing().input_schema["properties"]
    shared = {
        *("after", "cache", "desc", "limit", "max_age_seconds", "max_requests"),
        *("owned", "page", "ref", "sort", "wanted", "year"),
    }
    assert set(releases) == shared | {"role"}
    assert set(versions) == shared | {
        *("country", "currency", "format", "label", "market", "release_type"),
    }
    assert releases["sort"]["anyOf"][0]["enum"] == list(RELEASE_SORTS)
    assert versions["sort"]["anyOf"][0]["enum"] == list(VERSION_SORTS)
    kinds = VersionsArguments.model_fields["release_type"].annotation
    assert set(get_args(kinds)) == set(RELEASE_TYPES)


@pytest.mark.parametrize(
    ("tool", "arguments", "argv"),
    [
        ("get_releases", {"ref": "@a1"}, ["@a1"]),
        (
            "get_releases",
            {"ref": "@a1", "sort": "title", "desc": True, "page": 2, "limit": 7},
            ["@a1", "--sort", "title", "--desc", "--page", "2", "--limit", "7"],
        ),
        (
            "get_releases",
            {"ref": "@a1", "role": "remix", "sort": "year", "limit": 12},
            ["@a1", "--role", "remix", "--sort", "year", "--limit", "12"],
        ),
        ("get_releases", {"ref": "@l1", "limit": 60}, ["@l1", "--limit", "60"]),
        (
            "get_releases",
            {"ref": "@l1", "year": 1999, "limit": 12},
            ["@l1", "--year", "1999", "--limit", "12"],
        ),
        (
            "get_releases",
            {"ref": "@a1", "owned": True, "wanted": True},
            ["@a1", "--owned", "--wanted"],
        ),
        ("get_versions", {"ref": "@r2"}, ["@r2"]),
        (
            "get_versions",
            {
                "ref": "@m1",
                "country": "US",
                "format": "LP",
                "label": "Tone",
                "year": 1994,
                "sort": "released",
                "desc": True,
                "limit": 3,
            },
            [
                *("@m1", "--country", "US", "--format", "LP", "--label", "Tone"),
                *("--year", "1994", "--sort", "released", "--desc", "--limit", "3"),
            ],
        ),
        (
            "get_versions",
            {"ref": "@m1", "release_type": "official", "limit": 12},
            ["@m1", "--release-type", "official", "--limit", "12"],
        ),
        (
            "get_versions",
            {"ref": "@m1", "release_type": "unofficial"},
            ["@m1", "--release-type", "unofficial"],
        ),
        (
            "get_versions",
            {"ref": "@m1", "release_type": "unofficial", "format": "LP"},
            ["@m1", "--release-type", "unofficial", "--format", "LP"],
        ),
        (
            "get_versions",
            {"ref": "@m1", "owned": True, "wanted": True, "market": True},
            ["@m1", "--owned", "--wanted", "--market"],
        ),
        (
            "get_versions",
            {"ref": "@r2", "market": True, "currency": "JPY"},
            ["@r2", "--market", "--currency", "JPY"],
        ),
    ],
)
def test_the_rows_and_requests_are_those_of_the_command(
    tool: str, arguments: dict[str, Any], argv: list[str], api: _FakeAPI
) -> None:
    answer = answer_of(tool, cache="fresh", **arguments)
    sent = list(api.sends)
    api.sends.clear()
    noun = tool.removeprefix("get_")
    printed = CliRunner().invoke(cli, ["--fresh", "get", noun, *argv, "--json"])
    assert printed.exit_code == 0, printed.output
    document = json.loads(printed.stdout)
    pagination = document["pagination"]

    assert answer["results"] == document["results"]
    assert answer["results"]
    assert sent == api.sends
    assert answer["cost"]["requests"] == len(sent)
    assert (answer["complete"], answer["stop"]) == (True, None)
    assert answer["page"]["total_items"] == pagination["total_items"]
    onward = answer["next"]["arguments"]
    if cursor := pagination.get("next_cursor"):
        assert (onward["after"], "page" in onward) == (cursor, False)
    else:
        assert (onward["page"], "after" in onward) == (pagination["page"] + 1, False)
    if tool == "get_releases":
        dropped = pagination.get("duplicates_dropped", 0)
        assert answer["repeated_rows_dropped"] == dropped
    else:
        assert (answer["master"], onward["ref"]) == ("@m1", "@m1")
        assert answer["listing_complete"] is True


def test_masters_and_releases_stay_apart(api: _FakeAPI) -> None:
    first, second = answer_of("get_releases", ref="@a1", limit=2, owned=True)["results"]
    assert (first["ref"], first["type"]) == ("@m1", "master")
    assert (second["ref"], second["type"]) == ("@r2", "release")
    # A collection holds releases only, so a master is not marked at all.
    assert "owned" not in first
    assert second["owned"] == 2
    assert _paths(api.sends) == [ARTIST]


@pytest.mark.parametrize(
    ("tool", "arguments", "path"),
    [
        ("get_releases", {"ref": "@a1", "sort": "year", "limit": 100}, ARTIST),
        ("get_versions", {"ref": "@m1", "country": "US", "limit": 100}, VERSIONS),
    ],
)
def test_pages_follow_each_other_to_the_end(
    tool: str, arguments: dict[str, Any], path: str, api: _FakeAPI
) -> None:
    answer = answer_of(tool, **arguments)
    found = refs(answer)
    while answer["next"]:
        assert answer["next"]["tool"] == tool
        answer = follow(answer["next"])
        found += refs(answer)
    assert [int(ref[2:]) for ref in found] == list(range(1, ROWS + 1))
    assert _paths(api.sends) == [path] * 3
    assert {params["per_page"] for _path, params in api.sends} == {"100"}


def test_a_page_after_a_release_needs_neither_it_nor_a_cap(api: _FakeAPI) -> None:
    answer = answer_of("get_versions", ref="@r2", limit=2, max_requests=2)
    assert answer["next"]["arguments"] == {"ref": "@m1", "limit": 2, "page": 2}
    assert refs(follow(answer["next"])) == ["@r3", "@r4"]
    assert _paths(api.sends) == ["/releases/2", VERSIONS, VERSIONS]


@pytest.mark.parametrize(
    ("tool", "arguments", "passing"),
    [
        ("get_releases", {"ref": "@a1", "role": "remix"}, 25),
        ("get_releases", {"ref": "@l1", "year": 1999}, 25),
        ("get_versions", {"ref": "@m1", "release_type": "official"}, 25),
    ],
)
def test_a_capped_scan_goes_on_where_it_stopped(
    tool: str, arguments: dict[str, Any], passing: int, api: _FakeAPI
) -> None:
    given = {**arguments, "limit": 100, "max_requests": 1, "cache": "fresh"}
    answer = answer_of(tool, **given)
    assert (answer["complete"], answer["stop"]["reason"]) == (False, "max_requests")
    assert answer["page"]["total_items_is_upper_bound"] is True
    assert answer["next"]["arguments"] == {**given, "after": "2:100"}
    assert answer.get("listing_complete") in (None, False)
    found = refs(answer)
    while answer["next"]:
        answer = follow(answer["next"])
        found += refs(answer)
    assert [int(ref[2:]) for ref in found] == [10 * n for n in range(1, passing + 1)]
    assert len(api.sends) == 3


@pytest.mark.parametrize(
    ("page", "displayed"),
    [
        (999_999_997, [999_999_997, 999_999_998, 999_999_999]),
        (999_999_998, [999_999_998, 999_999_999, 999_999_999]),
        (999_999_999, [999_999_999, 999_999_999, 999_999_999]),
    ],
)
def test_the_last_page_number_still_goes_on(
    page: int, displayed: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page of a cursor only counts what was shown: a list of 30 rows can reach
    any number, and its row alone says where to go on."""

    kept = {"title": "A", "type": "release"}

    def _respond(_path: str, _params: dict[str, str]) -> object:
        rows = [
            {**kept, "id": n, "role": "Main" if n % 10 else "Remix"}
            for n in range(1, 31)
        ]
        pages = {"page": 1, "pages": 1, "items": 30, "per_page": 100}
        return {"pagination": pages, "releases": rows}

    api = _FakeAPI(monkeypatch, _respond)
    given = {"ref": "@a1", "role": "remix", "limit": 1}
    answers = [answer_of("get_releases", after=f"{page}:0", **given)]
    while onward := answers[-1]["next"]:
        answers.append(follow(onward))
    # The scan goes on after row 30, which nothing follows.
    assert [refs(answer) for answer in answers] == [["@r10"], ["@r20"], ["@r30"]]
    assert [answer["page"]["number"] for answer in answers] == displayed
    cursors = [answer["next"]["arguments"]["after"] for answer in answers[:-1]]
    assert cursors == [f"{displayed[1]}:10", f"{displayed[2]}:20"]
    assert len(api.sends) == 1


def test_a_rate_limit_in_a_scan_keeps_the_rows(api: _FakeAPI, world: World) -> None:
    world.failing[ARTIST, 2] = 429
    answer = answer_of("get_releases", ref="@a1", role="remix", limit=100)
    assert len(answer["results"]) == 10
    stop = answer["stop"]
    assert (stop["reason"], stop["retry_after"]) == ("rate_limited", 7)
    assert answer["next"]["arguments"]["after"] == "2:100"
    assert len(api.sends) == 2


def test_a_cap_spent_on_the_master_goes_on_from_it(api: _FakeAPI) -> None:
    given = {"limit": 2, "page": 3, "max_requests": 1, "cache": "fresh"}
    answer = answer_of("get_versions", ref="@r2", market=True, **given)
    assert (answer["results"], answer["master"]) == ([], "@m1")
    assert (answer["complete"], answer["listing_complete"]) == (False, False)
    assert (answer["stop"]["reason"], answer["market_read"]) == ("max_requests", None)
    assert answer["page"] == {
        "number": 3,
        "has_next": True,
        "total_items": None,
        "total_items_is_upper_bound": False,
        "total_pages": None,
    }
    assert answer["next"]["arguments"] == {**given, "ref": "@m1", "market": True}
    assert _paths(api.sends) == ["/releases/2"]
    assert refs(follow(answer["next"])) == ["@r5", "@r6"]
    assert _paths(api.sends) == ["/releases/2", VERSIONS]


def test_a_release_without_a_master_says_so(
    api: _FakeAPI, caplog: pytest.LogCaptureFixture
) -> None:
    result = call_tool("get_versions", {"ref": "@r3", "market": True})
    assert result.is_error
    answer = result.structured_content
    assert (answer["results"], answer["page"], answer["next"]) == ([], None, None)
    error = answer["error"]
    assert error["code"] == "invalid_argument"
    assert error["message"].startswith("@r3 is a release that Discogs links to no m")
    assert "`get_details`" in error["advice"]
    assert "Private" not in str(result) + caplog.text
    assert _paths(api.sends) == ["/releases/3"]


# The user's marks


def test_unknown_marks_are_null_and_unasked_ones_absent(api: _FakeAPI) -> None:
    given = {"ref": "@m1", "limit": 3}
    marked = answer_of("get_versions", owned=True, wanted=True, **given)
    marks = [(row["owned"], row["wanted"]) for row in marked["results"]]
    assert marks == [(None, None), (2, False), (0, True)]
    plain = answer_of("get_versions", **given)
    assert not {"owned", "wanted", "market", "error"} & set(plain["results"][0])
    # The marks come with the page: no username, collection or wantlist.
    assert _paths(api.sends) == [VERSIONS]


def test_marks_need_a_user_and_say_how_to_do_without(
    real_sdk: RealSdk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DISCOGS_TOKEN")
    monkeypatch.setenv("DISCOGS_CONSUMER_KEY", "key")
    monkeypatch.setenv("DISCOGS_CONSUMER_SECRET", "s3cret")
    for tool, ref in (("get_releases", "@a1"), ("get_versions", "@r2")):
        result = call_tool(tool, {"ref": ref, "wanted": True})
        error = result.structured_content["error"]
        assert (result.is_error, error["code"]) == (True, "auth_required")
        assert "name an app, not a user" in error["message"]
        assert "the call needs no user" in error["advice"]
        # A failed call has every field of an answer: none of them can say anything.
        listed = set((TOOLS[tool].listing().output_schema or {})["properties"])
        assert set(result.structured_content) == listed
        added = listed - set(Answer.model_fields)
        assert {result.structured_content[field] for field in added} == {None}
        assert result.structured_content["cost"]["requests"] == 0
    assert real_sdk.sends == []


# The Marketplace numbers


def test_numbers_keep_their_currency_and_their_absence(api: _FakeAPI) -> None:
    answer = answer_of("get_versions", ref="@m1", limit=4, market=True, currency="USD")
    assert [row["market"] for row in answer["results"]] == [
        {"for_sale": 6, "lowest": 9.5, "currency": "USD"},
        {"for_sale": 6},
        {"for_sale": 0},
        {"for_sale": 0, "blocked": True},
    ]
    assert answer["market_read"] == {
        "complete": True,
        "rows": 4,
        "rows_read": 4,
        "rows_missed": 0,
        "stop": None,
        "next": None,
    }
    assert [p for path, p in api.sends if path != VERSIONS] == [
        {"curr_abbr": "USD"}
    ] * 4


@pytest.mark.parametrize("cap", [1, 3])
def test_a_cap_after_the_page_leaves_a_whole_page(cap: int, api: _FakeAPI) -> None:
    given = {"ref": "@m1", "limit": 5, "market": True, "max_requests": cap}
    result = call_tool("get_versions", given)
    answer = result.structured_content
    assert not result.is_error
    assert len(api.sends) == cap
    assert (len(answer["results"]), answer["listing_complete"]) == (5, True)
    looked_up = [row["market"] is not None for row in answer["results"]]
    assert looked_up == [True] * (cap - 1) + [False] * (6 - cap)
    # The rows go on at page 2, their numbers with the same page again.
    assert answer["next"]["arguments"] == {**given, "page": 2}
    read = answer["market_read"]
    assert (read["complete"], read["rows_read"], read["rows"]) == (False, cap - 1, 5)
    assert read["next"]["arguments"] == given
    assert (answer["complete"], answer["stop"]) == (False, read["stop"])
    assert read["stop"]["reason"] == "max_requests"
    assert f"{6 - cap} of the 5 rows listed" in read["stop"]["advice"]
    assert "`market_read.next`" in result.content[0].text
    assert f"{cap - 1} of 5 rows have them" in result.content[0].text

    while read["next"]:
        answer = follow(read["next"])
        read = answer["market_read"]
    assert (answer["complete"], len(api.sends)) == (True, 6)
    assert all(row["market"] is not None for row in answer["results"])


@pytest.mark.parametrize("policy", [{"cache": "fresh"}, {"max_age_seconds": 0}])
def test_a_call_that_reuses_nothing_offers_no_way_to_repeat_it(
    policy: dict[str, Any], api: _FakeAPI
) -> None:
    given = {"ref": "@m1", "market": True, "max_requests": 2, **policy}
    answer = answer_of("get_versions", **given)
    read = answer["market_read"]
    assert (read["complete"], read["next"]) == (False, None)
    assert "would start over" in read["stop"]["advice"]
    assert answer["next"]["arguments"]["page"] == 2
    assert len(api.sends) == 2


def test_a_rate_limit_on_the_numbers_keeps_what_was_read(
    api: _FakeAPI, world: World
) -> None:
    world.failing[f"{STATS}3"] = 429
    answer = answer_of("get_versions", ref="@r2", market=True)
    assert [row["market"] is None for row in answer["results"]] == [
        *(False, False, True, True, True),
    ]
    stop = answer["stop"]
    assert (stop["reason"], stop["retry_after"]) == ("rate_limited", 7)
    assert stop["advice"].endswith("Wait 7 seconds first.")
    assert (answer["complete"], answer["listing_complete"]) == (False, True)
    stats = [f"{STATS}{number}" for number in (1, 2, 3)]
    assert _paths(api.sends) == ["/releases/2", VERSIONS, *stats]

    world.failing.clear()
    api.sends.clear()
    rest = follow(answer["market_read"]["next"])
    assert (rest["complete"], rest["market_read"]["complete"]) == (True, True)
    assert _paths(api.sends) == [f"{STATS}{number}" for number in (3, 4, 5)]


def test_a_scan_and_its_numbers_can_both_stop(api: _FakeAPI, world: World) -> None:
    given = {"ref": "@m1", "release_type": "official", "limit": 12, "market": True}
    answer = answer_of("get_versions", max_requests=1, **given)
    assert (len(answer["results"]), answer["listing_complete"]) == (10, False)
    assert answer["stop"]["advice"].endswith("Call the tool in `next` to go on.")
    assert answer["market_read"]["complete"] is False
    assert answer["next"]["arguments"]["after"] == "2:100"
    # The numbers left are those of these ten rows, not of the two not found yet.
    api.sends.clear()
    rest = follow(answer["market_read"]["next"])
    assert (refs(rest), len(api.sends)) == (refs(answer), 1)
    assert rest["market_read"]["rows_read"] == 1

    # After a 429 on the list, no number is asked for.
    world.failing[VERSIONS, 2] = 429
    api.sends.clear()
    answer = answer_of("get_versions", **given)
    assert answer["stop"]["reason"] == "rate_limited"
    assert answer["market_read"]["rows_read"] == 0
    for stop in (answer["stop"], answer["market_read"]["stop"]):
        assert stop["advice"].endswith("Wait 7 seconds first.")
    assert _paths(api.sends) == [VERSIONS]


def test_a_row_the_cache_cannot_price_has_its_error(api: _FakeAPI) -> None:
    given = {"ref": "@m1", "limit": 3}
    answer_of("get_versions", market=True, max_requests=2, **given)
    api.sends.clear()
    result = call_tool("get_versions", {**given, "market": True, "cache": "cached"})
    answer = result.structured_content
    assert not result.is_error
    first, second, third = answer["results"]
    assert (first["market"]["for_sale"], "error" in first) == (6, False)
    for row in (second, third):
        assert "market" not in row
        assert row["error"]["code"] == "cache_miss"
        assert f"cannot answer for {row['ref']}" in row["error"]["message"]
    read = answer["market_read"]
    assert (read["complete"], read["rows_read"], read["rows_missed"]) == (True, 3, 2)
    assert (answer["complete"], answer["stop"]) == (True, None)
    assert "the cache misses 2" in result.content[0].text
    assert api.sends == []


def test_no_row_has_no_numbers_to_read(api: _FakeAPI, world: World) -> None:
    given = {"ref": "@m1", "release_type": "official", "after": "3:250"}
    answer = answer_of("get_versions", market=True, **given)
    assert (answer["results"], answer["market_read"]) == ([], None)
    assert (answer["complete"], answer["next"]) == (True, None)
    assert len(api.sends) == 1
    assert world.failing == {}


# What fails


@pytest.mark.parametrize(
    ("tool", "ref", "failing", "status", "code"),
    [
        ("get_releases", "@a1", ARTIST, 404, "not_found"),
        ("get_releases", "@a1", ARTIST, 429, "rate_limited"),
        ("get_versions", "@r2", "/releases/2", 404, "not_found"),
        ("get_versions", "@m1", VERSIONS, 500, "api_error"),
        ("get_versions", "@m1", f"{STATS}2", 404, "not_found"),
    ],
)
def test_a_failure_of_the_one_ref_fails_the_call(
    tool: str,
    ref: str,
    failing: str,
    status: int,
    code: str,
    api: _FakeAPI,
    world: World,
) -> None:
    world.failing[failing] = status
    market = {"market": True} if tool == "get_versions" else {}
    result = call_tool(tool, {"ref": ref, **market})
    answer = result.structured_content
    assert result.is_error
    assert (answer["error"]["code"], answer["results"]) == (code, [])
    assert (answer["complete"], answer["next"]) == (False, None)
    assert answer["cost"]["requests"] == len(api.sends)
    assert api.sends[-1][0] == failing
    if code == "not_found":
        assert ref in answer["error"]["message"]
    if failing.startswith(STATS):
        # The master is there: what is missing may be the numbers of a row.
        assert "Marketplace numbers of one of them" in answer["error"]["message"]
        assert "`market`, `currency` and `max_requests`" in answer["error"]["advice"]


@pytest.mark.parametrize(
    ("tool", "arguments", "said"),
    [
        ("get_releases", {"ref": "@a1", "year": 1999}, "year: only a label's"),
        ("get_releases", {"ref": "@l1", "role": "Main"}, "role, sort, desc: "),
        ("get_releases", {"ref": "@l1", "sort": "year"}, "role, sort, desc: "),
        ("get_releases", {"ref": "@l1", "desc": True}, "role, sort, desc: "),
        ("get_releases", {"ref": "@a1", "desc": True}, "desc: it reverses"),
        ("get_releases", {"ref": "@a1", "sort": "catno"}, "sort: "),
        ("get_releases", {"ref": "@a1", "role": " "}, "role: a filter must not"),
        ("get_releases", {"ref": "@r1"}, "ref: "),
        ("get_releases", {"ref": "1"}, "ref: "),
        ("get_releases", {"ref": "@l1", "year": "1999"}, "year: "),
        ("get_releases", {"ref": "@a1", "role": "x", "page": 2}, "page: a list"),
        ("get_releases", {"ref": "@a1", "after": "2:100"}, "after: this list"),
        ("get_releases", {"ref": "@a1", "role": "x", "after": "2.1"}, "after: "),
        ("get_releases", {"ref": "@a1", "limit": 101}, "limit: "),
        ("get_releases", {"ref": "@a1", "max_requests": 5}, "max_requests: nothing"),
        ("get_versions", {"ref": "@m1", "max_requests": 5}, "max_requests: nothing"),
        ("get_versions", {"ref": "@a1"}, "ref: "),
        ("get_versions", {"ref": "@m1", "currency": "EUR"}, "currency: it is for"),
        (
            "get_versions",
            {"ref": "@m1", "market": True, "currency": "XXX"},
            "currency: ",
        ),
        ("get_versions", {"ref": "@m1", "desc": True}, "desc: it reverses"),
        ("get_versions", {"ref": "@m1", "country": ""}, "country: a filter"),
        ("get_versions", {"ref": "@m1", "release_type": "odd"}, "release_type: "),
        (
            "get_versions",
            {"ref": "@r2", "release_type": "official", "page": 2},
            "page: a list",
        ),
    ],
)
def test_what_no_list_has_sends_nothing(
    tool: str, arguments: dict[str, Any], said: str, real_sdk: RealSdk
) -> None:
    result = call_tool(tool, arguments)
    error = result.structured_content["error"]
    assert (result.is_error, error["code"]) == (True, "invalid_argument")
    assert error["message"].startswith(said)
    assert (real_sdk.sends, real_sdk.clients) == ([], [])


def test_a_call_given_up_before_it_starts_reads_nothing(api: _FakeAPI) -> None:
    given_up = threading.Event()
    given_up.set()
    with pytest.raises(asyncio.CancelledError):
        TOOLS["get_releases"].call({"ref": "@a1"}, given_up)
    assert api.sends == []


def test_a_broken_character_does_not_cost_the_page(real_sdk: RealSdk) -> None:
    body = (
        b'{"pagination": {"page": 1, "pages": 1, "items": 1, "per_page": 5},'
        b' "releases": [{"id": 1, "type": "release", "title": "a\\ud800b"}]}'
    )
    real_sdk.respond = lambda _request: httpx2.Response(200, content=body)
    (row,) = answer_of("get_releases", ref="@a1")["results"]
    assert row["title"] == "a?b"


def test_the_guide_shows_calls_and_answers_a_client_gets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DISCOGS_TOKEN", "fake")
    guide = (ROOT / "docs" / "mcp.md").read_text(encoding="utf-8")
    calls = re.findall(r"`(\{\"ref\": .*?\})`", guide)
    for arguments in map(json.loads, calls):
        of_versions = arguments["ref"][1] in "mr"
        (VersionsArguments if of_versions else ReleasesArguments)(**arguments)

    row = {
        "artist": "An Artist",
        "title": "The Downward Spiral",
        "year": 1994,
        "role": "Main",
    }
    version = {
        "id": 847868,
        "title": "The Downward Spiral",
        "released": "1994",
        "country": "US",
        "label": "Nothing Records",
        "format": "CD, Album",
    }

    def _respond(path: str, _params: dict[str, str]) -> object:
        if path.startswith(STATS):
            price = {"value": 0.79, "currency": "EUR"}
            return {"num_for_sale": 45, "lowest_price": price}
        pages = {"page": 1, "pages": 91, "items": 182, "per_page": 2}
        if path.startswith("/artists/"):
            release = {"label": "Nothing Records", "format": "CD, Album"}
            rows = [
                {"id": 3719, "type": "master", **row},
                {"id": 847868, "type": "release", **row, **release},
            ]
            return {"pagination": pages, "releases": rows}
        rows = [version, {**version, "id": 352665, "released": "2004"}]
        return {"pagination": pages, "versions": rows}

    _FakeAPI(monkeypatch, _respond)
    for tool in ("get_releases", "get_versions"):
        section = guide.split(f"### {tool}")[1].split("\n### ")[0]
        (given,) = map(json.loads, re.findall(r"call with `(\{.*?\})`", section))
        (shown,) = map(json.loads, re.findall(r"```json\n(.*?)```", section, re.DOTALL))
        answer = answer_of(tool, **given)
        assert {key: answer[key] for key in shown} == shown
