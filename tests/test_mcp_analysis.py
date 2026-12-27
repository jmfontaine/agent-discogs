"""`analyze_collection` and `get_collection_value`, the tools of the MCP server that
analyze the user's collection: each view against the CLI's over the same collection,
what a partial read may say, which copies a draw picks, and what is refused before a
request.

The whole module skips where the `mcp` extra is not installed."""

from __future__ import annotations

import json
import random
import re
from collections.abc import Callable
from typing import Any, get_args

import httpx2
import pytest

pytest.importorskip("mcp")

from agent_discogs.collection import COPY_KINDS, COUNT_KEYS
from agent_discogs.mcp_server.analysis import Arguments
from agent_discogs.mcp_server.tools import TOOLS
from tests.conftest import (
    _FOLDER_LIST,
    _RECORDS,
    _USER,
    _VALUE_PATH,
    REPO_ROOT,
    _Collection,
    _FakeAPI,
    _paths,
    fresh_json,
)

_IDENTITY = "/oauth/identity"
Ask = Callable[..., Any]
Serve = Callable[..., _FakeAPI]


@pytest.fixture
def picks(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[tuple[int, int]]]:
    """Fixes what each draw picks. The list has the population and size of each."""

    def _pick(*positions: int) -> list[tuple[int, int]]:
        drawn: list[tuple[int, int]] = []

        def sample(population: range, count: int) -> list[int]:
            drawn.append((len(population), count))
            return [p for p in positions if p in population][:count]

        monkeypatch.setattr(random, "sample", sample)
        return drawn

    return _pick


def _pages(api: _FakeAPI) -> list[str]:
    return [params["page"] for path, params in api.sends if path == _RECORDS]


class TestTheCliAndTheToolAgree:
    @pytest.mark.parametrize(
        ("arguments", "argv"),
        [
            *(
                ({"view": "counts", "count_by": key}, [f"--count-by={key}"])
                for key in COUNT_KEYS
            ),
            (
                {
                    "view": "counts",
                    "count_by": "label",
                    "top": 1,
                    "folder": "uncategorized",
                    "genre": "elec*",
                },
                [
                    *("--count-by=label", "--top=1", "--folder=uncategorized"),
                    "--genre=elec*",
                ],
            ),
            ({"view": "distinct"}, ["--distinct=release"]),
            (
                {"view": "distinct", "group_by": "master", "title": "Record 1*"},
                ["--distinct=master", "--title=Record 1*"],
            ),
            ({"view": "duplicates"}, ["--duplicates=release"]),
            (
                {"view": "duplicates", "group_by": "master"},
                ["--duplicates=master"],
            ),
            # The filter leaves one of the two copies.
            (
                {"view": "duplicates", "title": "Record 3"},
                ["--duplicates=release", "--title=Record 3"],
            ),
            # An empty folder.
            (
                {"view": "distinct", "folder": "To Sell"},
                ["--distinct=release", "--folder=To Sell"],
            ),
        ],
    )
    def test_a_read_of_the_whole_collection(
        self,
        serve_user: Serve,
        mcp_answer: Ask,
        arguments: dict[str, Any],
        argv: list[str],
    ) -> None:
        api = serve_user(_Collection())
        answer = mcp_answer("analyze_collection", cache="fresh", **arguments)
        sent = list(api.sends)
        shown, cli_sent = fresh_json(api, "collection", *argv)
        assert answer["results"] == shown.get("counts", shown.get("groups"))
        totals = answer["totals"]
        assert totals["copies"] == shown["records"]
        for key in ("without_value", "without_master"):
            assert totals.get(key) == shown.get(key)
        groups = shown["distinct"] if "counts" in shown else len(shown["groups"])
        assert totals["groups"] == groups
        assert answer["collection"].pop("stop_reason") is None
        assert answer["collection"] == shown["collection"]
        assert (answer["complete"], answer["next"]) == (True, None)
        assert sent == cli_sent

    @pytest.mark.parametrize(
        ("arguments", "argv", "drawn", "pages"),
        [
            ({"sample_size": 3}, ["--random=3"], [(250, 3)], ["1", "3"]),
            (
                {"sample_size": 3, "style": "Techno"},
                ["--random=3", "--style=Techno"],
                [(12, 3)],
                ["1", "2", "3"],
            ),
        ],
    )
    def test_a_draw(
        self,
        serve_user: Serve,
        mcp_answer: Ask,
        picks: Callable[..., list[tuple[int, int]]],
        arguments: dict[str, Any],
        argv: list[str],
        drawn: list[tuple[int, int]],
        pages: list[str],
    ) -> None:
        """Without a filter, only page 1 and the pages of the picks are read."""
        api = serve_user(_Collection())
        seen = picks(249, 7, 3, 1)
        answer = mcp_answer(
            "analyze_collection", view="random", cache="fresh", **arguments
        )
        assert seen == drawn
        assert _pages(api) == pages
        sent = list(api.sends)
        shown, cli_sent = fresh_json(api, "collection", *argv)
        assert answer["results"] == shown["results"] != []
        assert answer["totals"] == {"copies": shown["random"]["population"]}
        coverage = answer["collection"]
        assert (coverage is None) == ("collection" not in shown)
        assert sent == cli_sent

    def test_the_value(self, serve_user: Serve, mcp_call: Ask) -> None:
        api = serve_user(_Collection())
        result = mcp_call("get_collection_value", cache="fresh")
        sent = list(api.sends)
        shown, cli_sent = fresh_json(api, "collection", "--value")
        (value,) = result.structured_content["results"]
        assert value == shown
        assert value["currency"] == "EUR"
        assert _paths(sent) == [_IDENTITY, _USER, _VALUE_PATH]
        assert sent == cli_sent
        said = "The whole collection: 100.25 EUR (median), from 75.50 to 1250.00."
        assert said in result.content[0].text

    def test_the_schema_offers_what_the_application_has(self) -> None:
        for name, known in (("count_by", COUNT_KEYS), ("group_by", COPY_KINDS)):
            choices, _none = get_args(Arguments.model_fields[name].annotation)
            assert get_args(choices) == known


class TestAPartialRead:
    def test_nothing_in_a_part_is_not_nothing(
        self, serve_user: Serve, mcp_call: Ask
    ) -> None:
        """Record 3 has its second copy on page 2."""
        api = serve_user(_Collection())
        given = {"view": "duplicates", "max_requests": 3}
        result = mcp_call("analyze_collection", **given)
        answer, text = result.structured_content, result.content[0].text
        assert (answer["results"], answer["complete"]) == ([], False)
        assert answer["collection"] == {
            "complete": False,
            "records_read": 100,
            "total_records": 250,
            "stop_reason": "max_requests",
        }
        assert "0 results from 100 copies." in text
        assert "Only a part of the list was analyzed (100 of 250 records read)" in text
        assert "may be in the rest" in text
        assert "an analysis has no cursor" in answer["stop"]["advice"]
        assert answer["next"] == {"tool": "analyze_collection", "arguments": given}
        # The same call reads the rest: its first page comes from the cache.
        api.sends.clear()
        whole = mcp_call("analyze_collection", **answer["next"]["arguments"])
        assert _pages(api) == ["2", "3"]
        found = whole.structured_content
        assert [group["ref"] for group in found["results"]] == ["@r7"]
        assert (found["complete"], found["collection"]["complete"]) == (True, True)
        assert "Only a part" not in whole.content[0].text

    def test_a_cap_spent_before_the_first_record(
        self, serve_user: Serve, mcp_call: Ask
    ) -> None:
        serve_user(_Collection())
        given = {"view": "counts", "count_by": "genre", "max_requests": 1}
        result = mcp_call("analyze_collection", **given)
        answer = result.structured_content
        assert (answer["results"], answer["totals"]["copies"]) == ([], 0)
        assert answer["collection"]["total_records"] is None
        assert "(0 of an unknown number records read)" in result.content[0].text

    def test_a_later_429_keeps_the_part(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        api = serve_user(_Collection(throttle=("page:3",)))
        answer = mcp_answer("analyze_collection", view="counts", count_by="genre")
        assert answer["results"] == [{"value": "Electronic", "count": 200}]
        stop = answer["stop"]
        assert (stop["reason"], stop["retry_after"]) == ("rate_limited", 30)
        assert "Wait 30 seconds first." in stop["advice"]
        assert "from the cache" in stop["advice"]
        assert answer["next"]["arguments"] == {"view": "counts", "count_by": "genre"}
        assert _pages(api) == ["1", "2", "3"]

    def test_a_fresh_read_starts_again(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        world = _Collection(throttle=("page:3",))
        serve_user(world)
        given = {"view": "distinct", "cache": "fresh"}
        limited = mcp_answer("analyze_collection", **given)
        assert limited["next"]["arguments"] == given
        assert "from the cache" not in limited["stop"]["advice"]
        world.throttle = ()
        # Under a cap, the same call would stop at the same place for ever.
        capped = mcp_answer("analyze_collection", max_requests=3, **given)
        assert capped["next"] is None
        assert "A higher `max_requests`" in capped["stop"]["advice"]

    def test_a_list_that_changed(self, serve_user: Serve, mcp_answer: Ask) -> None:
        world = _Collection()

        def respond(path: str, params: dict[str, str]) -> object:
            answer: Any = world(path, params)
            if params.get("page") == "2":
                answer["pagination"]["items"] = 249
            return answer

        serve_user(respond)
        answer = mcp_answer("analyze_collection", view="duplicates")
        assert answer["collection"]["stop_reason"] == "listing_changed"
        assert (answer["complete"], answer["next"]) == (False, None)
        assert '`cache` set to "fresh"' in answer["stop"]["advice"]


class TestDraws:
    def test_a_filtered_draw_is_from_the_part_read(
        self,
        serve_user: Serve,
        mcp_call: Ask,
        picks: Callable[..., list[tuple[int, int]]],
    ) -> None:
        serve_user(_Collection())
        drawn = picks(3, 0)
        given = {"view": "random", "sample_size": 2, "style": "Techno"}
        result = mcp_call("analyze_collection", max_requests=3, **given)
        answer = result.structured_content
        # Four Techno records are on page 1, twelve in the collection.
        assert drawn == [(4, 2)]
        assert [copy["ref"] for copy in answer["results"]] == ["@r1005", "@r1099"]
        assert (answer["totals"], answer["complete"]) == ({"copies": 4}, False)
        assert "2 results from 4 copies." in result.content[0].text
        assert "Only a part of the list" in result.content[0].text

    def test_a_folder_smaller_than_the_draw_gives_all_of_it(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        serve_user(_Collection())
        given = {"view": "random", "sample_size": 5}
        answer = mcp_answer("analyze_collection", folder="Vinyl", **given)
        assert [copy["ref"] for copy in answer["results"]] == ["@r7"]
        assert answer["totals"] == {"copies": 1}
        empty = mcp_answer("analyze_collection", folder="to sell", **given)
        assert (empty["results"], empty["totals"]) == ([], {"copies": 0})

    def test_a_short_page_is_no_shorter_draw(
        self,
        serve_user: Serve,
        mcp_call: Ask,
        picks: Callable[..., list[tuple[int, int]]],
    ) -> None:
        world = _Collection()

        def respond(path: str, params: dict[str, str]) -> object:
            answer: Any = world(path, params)
            if params.get("page") == "3":
                del answer["releases"][-1]
            return answer

        serve_user(respond)
        picks(1, 249)
        result = mcp_call("analyze_collection", view="random", sample_size=2)
        error = result.structured_content["error"]
        assert (result.is_error, error["code"]) == (True, "collection_changed")
        assert result.structured_content["results"] == []
        assert '`cache` set to "fresh" and no `max_age_seconds`' in error["advice"]

    def test_a_page_not_cached_or_refused_gives_no_draw(
        self,
        serve_user: Serve,
        mcp_call: Ask,
        picks: Callable[..., list[tuple[int, int]]],
    ) -> None:
        world = _Collection()
        api = serve_user(world)
        given = {"view": "random", "sample_size": 1}
        picks(5)
        assert not mcp_call("analyze_collection", **given).is_error
        api.sends.clear()
        picks(205)
        result = mcp_call("analyze_collection", cache="cached", **given)
        assert result.structured_content["error"]["code"] == "cache_miss"
        assert api.sends == []
        world.throttle = ("page:3",)
        answer = mcp_call("analyze_collection", **given).structured_content
        assert (answer["error"]["code"], answer["results"]) == ("rate_limited", [])
        assert (answer["totals"], answer["next"]) == (None, None)


class TestTheValue:
    @pytest.mark.parametrize(
        ("world", "said"),
        [
            (_Collection(profile={}), "cannot be read"),
            (
                _Collection(value={"minimum": "?", "median": "?", "maximum": "?"}),
                "cannot be read",
            ),
        ],
    )
    def test_what_cannot_be_read_is_no_value(
        self, serve_user: Serve, mcp_call: Ask, world: _Collection, said: str
    ) -> None:
        serve_user(world)
        result = mcp_call("get_collection_value")
        answer = result.structured_content
        assert (result.is_error, answer["results"]) == (True, [])
        assert answer["error"]["code"] == "bad_response"
        assert said in answer["error"]["message"]

    def test_a_429_is_no_value(self, serve_user: Serve, mcp_call: Ask) -> None:
        serve_user(_Collection(throttle=("identity",)))
        answer = mcp_call("get_collection_value").structured_content
        assert (answer["error"]["code"], answer["results"]) == ("rate_limited", [])
        assert "Wait 30 seconds, then call again" in answer["error"]["advice"]
        assert (answer["stop"], answer["next"]) == (None, None)


COUNTS = {"view": "counts", "count_by": "label"}


@pytest.mark.parametrize(
    ("name", "arguments", "said"),
    [
        ("get_collection_value", {"folder": "s3cret"}, "an unknown argument"),
        ("get_collection_value", {"genre": "s3cret"}, "an unknown argument"),
        ("get_collection_value", {"max_requests": 5}, "an unknown argument"),
        ("get_collection_value", {"username": "s3cret"}, "an unknown argument"),
        ("analyze_collection", {**COUNTS, "username": "s3cret"}, "an unknown argument"),
        ("analyze_collection", {**COUNTS, "page": 2}, "an unknown argument"),
        ("analyze_collection", {}, "view: "),
        ("analyze_collection", {"view": "s3cret"}, "view: "),
        ("analyze_collection", {"view": "counts"}, "count_by: the view counts needs"),
        ("analyze_collection", {**COUNTS, "count_by": "price"}, "count_by: "),
        ("analyze_collection", {**COUNTS, "top": 0}, "top: "),
        ("analyze_collection", {**COUNTS, "folder": " "}, "folder: it is blank"),
        (
            "analyze_collection",
            {**COUNTS, "group_by": "master", "sample_size": 3},
            "group_by: it goes only with the view distinct or duplicates; sample_size:",
        ),
        ("analyze_collection", {"view": "distinct", "top": 3}, "top: it goes only"),
        ("analyze_collection", {"view": "distinct", "group_by": "x"}, "group_by: "),
        ("analyze_collection", {"view": "random"}, "sample_size: the view random"),
        (
            "analyze_collection",
            {"view": "random", "sample_size": 101},
            "sample_size: ",
        ),
        (
            "analyze_collection",
            {"view": "random", "sample_size": 1, "folder": "All", "max_requests": 5},
            "max_requests: ",
        ),
    ],
)
def test_what_cannot_be_asked_sends_nothing(
    serve_user: Serve, mcp_call: Ask, name: str, arguments: dict[str, Any], said: str
) -> None:
    api = serve_user(_Collection())
    result = mcp_call(name, **arguments)
    error = result.structured_content["error"]
    assert (result.is_error, error["code"]) == (True, "invalid_argument")
    assert said in error["message"]
    assert "s3cret" not in str(result)
    assert api.sends == []


@pytest.mark.parametrize(
    ("name", "arguments"),
    [("get_collection_value", {}), ("analyze_collection", COUNTS)],
)
def test_no_credentials_send_nothing(
    serve_user: Serve,
    monkeypatch: pytest.MonkeyPatch,
    mcp_call: Ask,
    name: str,
    arguments: dict[str, Any],
) -> None:
    api = serve_user(_Collection())
    monkeypatch.delenv("DISCOGS_TOKEN")
    result = mcp_call(name, **arguments)
    assert result.structured_content["error"]["code"] == "auth_required"
    assert api.sends == []


def test_an_unknown_folder_stops_before_the_records(
    serve_user: Serve, mcp_call: Ask
) -> None:
    api = serve_user(_Collection())
    result = mcp_call("analyze_collection", folder="Jazz", **COUNTS)
    assert "Vinyl" in result.structured_content["error"]["advice"]
    assert _paths(api.sends) == [_IDENTITY, _FOLDER_LIST]


def test_broken_text_does_not_cost_the_analysis(
    serve_user: Serve, mcp_answer: Ask
) -> None:
    record = _Collection.record(0)
    record["basic_information"]["styles"] = ["a\ud800b"]
    world = _Collection(1, odd={0: record})

    def respond(path: str, params: dict[str, str]) -> object:
        return httpx2.Response(200, content=json.dumps(world(path, params)).encode())

    serve_user(respond)
    answer = mcp_answer("analyze_collection", view="counts", count_by="style")
    assert answer["results"] == [{"value": "a?b", "count": 1}]


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("analyze_collection", {**COUNTS, "count_by": "style", "max_requests": 3}),
        ("get_collection_value", {}),
    ],
)
def test_the_guide_shows_the_answer_a_client_gets(
    serve_user: Serve, mcp_answer: Ask, name: str, arguments: dict[str, Any]
) -> None:
    guide = (REPO_ROOT / "docs" / "mcp.md").read_text(encoding="utf-8")
    block = re.search(r"```json\n(.*?)```", guide.split(f"#### {name}")[1], re.DOTALL)
    assert block is not None
    shown = json.loads(block[1])
    serve_user(_Collection())
    answer = mcp_answer(name, **arguments)
    assert {key: answer[key] for key in shown} == shown


@pytest.mark.parametrize("name", ["analyze_collection", "get_collection_value"])
def test_discovery_says_that_the_answer_is_private(name: str) -> None:
    description = TOOLS[name].description
    assert "personal data" in description
    assert ("whole" if "value" in name else "entire") in description
