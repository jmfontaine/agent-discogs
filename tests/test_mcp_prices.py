"""`get_market_stats` and `get_price_suggestions` of the MCP server, over the real
Discogs client: their answers and requests against `get stats --json` and `get price
--json`, what is missing told from zero, and the refs and permissions that fail.

The whole module skips where the `mcp` extra is not installed."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner

pytest.importorskip("mcp")

from agent_discogs.cli import cli
from agent_discogs.mcp_server.tools import TOOLS
from tests.conftest import RealSdk, _FakeAPI, _paths, call_tool

ROOT = Path(__file__).resolve().parents[1]
STATS = "get_market_stats"
PRICES = "get_price_suggestions"
SETTINGS = "You must fill out your seller settings first at 10.0.0.1."
SUGGESTED = {
    "Mint (M)": {"value": 20.0, "currency": "EUR"},
    "Near Mint (NM or M-)": {"value": 18.5, "currency": "EUR"},
    "Poor (P)": {"value": 0.0, "currency": "EUR"},
}


def _stats(path: str) -> str:
    return f"/marketplace/stats/{path}"


def _suggestions(path: str) -> str:
    return f"/marketplace/price_suggestions/{path}"


class Market:
    """Releases 1 to 5 and their prices, for a user who sells in EUR and buys in GBP. 1
    has copies, a price and suggestions; 2 copies without a price; 3 nothing for sale
    and no suggestion; 4 is blocked from sale; 5 has a count of 0. 404 does not exist.
    `failing` maps a path to the status and message Discogs answers."""

    def __init__(self) -> None:
        self.failing: dict[str, tuple[int, str]] = {}

    def __call__(self, path: str, params: dict[str, str]) -> object:
        number = int(path.rsplit("/", 1)[1])
        status, message = self.failing.get(path, (404 if number == 404 else 200, "no"))
        if status != 200:
            headers = {"Retry-After": "7"} if status == 429 else {}
            return httpx2.Response(status, headers=headers, json={"message": message})
        if path == _suggestions(str(number)):
            return SUGGESTED if number == 1 else {}
        if path == _stats(str(number)):
            price = {"value": 9.99, "currency": params.get("curr_abbr", "GBP")}
            return {
                "num_for_sale": {1: 6, 2: 2, 5: 0}.get(number),
                "lowest_price": price if number == 1 else None,
                "blocked_from_sale": number == 4,
            }
        community = {"have": 40, "want": 7, "rating": {"count": 0, "average": 0}}
        return {
            "id": number,
            "title": f"Record {number}",
            "year": 1994,
            "artists": [{"id": 9, "name": "Ann"}],
            "community": community,
            # An amount without a currency, which no tool may give one.
            "lowest_price": 12.34,
            "num_for_sale": 6,
        }


@pytest.fixture
def market() -> Market:
    return Market()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, market: Market) -> _FakeAPI:
    monkeypatch.setenv("DISCOGS_TOKEN", "fake")
    return _FakeAPI(monkeypatch, market)


def answer_of(tool: str, *refs: str, **arguments: Any) -> dict[str, Any]:
    result = call_tool(tool, {"refs": list(refs), **arguments})
    assert not result.is_error, result.content[0].text
    return result.structured_content


def releases(answer: dict[str, Any]) -> list[dict[str, Any]]:
    return [result["release"] for result in answer["results"]]


def test_a_client_discovers_what_each_tool_takes() -> None:
    stats = TOOLS[STATS].listing().input_schema["properties"]
    prices = TOOLS[PRICES].listing().input_schema["properties"]
    assert set(stats) - set(prices) == {"currency"}
    assert "refs" in prices
    for published, least in ((stats, 2), (prices, 3)):
        cap = published["max_requests"]
        assert (cap["anyOf"][0]["minimum"], cap["default"]) == (least, 10)
    for tool in (STATS, PRICES):
        listing = TOOLS[tool].listing()
        assert listing.annotations is not None
        assert listing.annotations.read_only_hint is True


@pytest.mark.parametrize(
    ("tool", "noun", "arguments", "flags"),
    [
        (STATS, "stats", {}, []),
        (STATS, "stats", {"currency": "JPY"}, ["--currency", "JPY"]),
        (PRICES, "price", {}, []),
    ],
)
def test_the_answers_and_requests_are_those_of_the_command(
    tool: str, noun: str, arguments: dict[str, Any], flags: list[str], api: _FakeAPI
) -> None:
    refs = ["@r1", "@r2", "@r404", "@r3", "@r5"]
    answer = answer_of(tool, *refs, cache="fresh", max_requests=30, **arguments)
    sent = list(api.sends)
    api.sends.clear()
    argv = ["--fresh", "get", noun, *refs, *flags, "--json"]
    documents = json.loads(CliRunner().invoke(cli, argv).stdout)

    assert api.sends == sent
    assert answer["cost"]["requests"] == len(sent)
    assert (answer["complete"], answer["stop"], answer["next"]) == (True, None, None)
    places = [(r["position"], r["ref"]) for r in answer["results"]]
    assert places == list(enumerate(refs, 1))
    for result, document in zip(answer["results"], documents, strict=True):
        if result["ref"] == "@r404":
            assert (result["status"], result["error"]["code"]) == (
                *("failed", document["error"]["code"]),
            )
        else:
            assert (result["status"], result["release"]) == ("found", document)


def test_what_is_missing_is_no_zero(api: _FakeAPI) -> None:
    priced, uncounted, nothing, blocked, none = releases(
        answer_of(STATS, "@r1", "@r2", "@r3", "@r4", "@r5")
    )
    assert priced["market"] == {"for_sale": 6, "lowest": 9.99, "currency": "GBP"}
    assert uncounted["market"] == {"for_sale": 2}
    assert nothing["market"] == none["market"] == {"for_sale": 0}
    assert blocked["market"] == {"for_sale": 0, "blocked": True}
    # Nobody voted, so there is no rating; the unlabelled 12.34 is nowhere.
    assert priced["community"] == {"have": 40, "want": 7, "votes": 0}
    assert "12.34" not in json.dumps(priced)
    assert not any("suggestions" in path for path in _paths(api.sends))


def test_suggestions_keep_their_currency_and_a_zero(api: _FakeAPI) -> None:
    priced, uncounted, nothing, blocked = releases(
        answer_of(PRICES, "@r1", "@r2", "@r3", "@r4", max_requests=12)
    )
    assert priced["suggestions"] == SUGGESTED
    assert list(priced["suggestions"]) == list(SUGGESTED)
    assert priced["market"] == {"for_sale": 6, "lowest": 9.99, "currency": "GBP"}
    assert "suggestions" not in uncounted
    assert uncounted["market"] == {"for_sale": 2}
    # Discogs gave no count, which the statistics show as 0, and only for one of them
    # a reason.
    assert not {"suggestions", "market"} & set(nothing)
    assert blocked["market"] == {"blocked": True}
    assert len(api.sends) == 12


@pytest.mark.parametrize(
    ("tool", "paths"),
    [
        (STATS, ["/releases/1", _stats("1")]),
        (PRICES, [_suggestions("1"), _stats("1"), "/releases/1"]),
    ],
)
def test_a_cached_release_costs_nothing(
    tool: str, paths: list[str], api: _FakeAPI
) -> None:
    cold = answer_of(tool, "@r1")
    assert _paths(api.sends) == paths
    api.sends.clear()
    warm = answer_of(tool, "@r1", cache="cached")
    assert warm["results"] == cold["results"]
    assert (warm["cost"]["requests"], warm["cost"]["cache_hits"]) == (0, len(paths))

    missed = answer_of(tool, "@r1", "@r2", cache="cached")["results"][1]
    assert (missed["ref"], missed["error"]["code"]) == ("@r2", "cache_miss")
    assert api.sends == []


def test_each_currency_is_cached_apart(api: _FakeAPI) -> None:
    for currency in ("USD", "JPY", "USD"):
        (release,) = releases(answer_of(STATS, "@r1", currency=currency))
        assert release["market"]["currency"] == currency
    priced = [params for path, params in api.sends if path == _stats("1")]
    assert priced == [{"curr_abbr": "USD"}, {"curr_abbr": "JPY"}]


@pytest.mark.parametrize(
    ("tool", "cap", "each"), [(STATS, 3, 2), (PRICES, 4, 3), (PRICES, 5, 3)]
)
@pytest.mark.parametrize("cache", ["normal", "fresh"])
def test_a_cap_in_the_middle_of_a_release_goes_on_from_it(
    tool: str, cap: int, each: int, cache: str, api: _FakeAPI
) -> None:
    answer = answer_of(tool, "@r1", "@r2", max_requests=cap, cache=cache)
    assert [r["ref"] for r in answer["results"]] == ["@r1"]
    assert (answer["complete"], answer["stop"]["reason"]) == (False, "max_requests")
    onward = answer["next"]
    given = {"refs": ["@r2"], "max_requests": cap, "cache": cache}
    assert onward == {"tool": tool, "arguments": given}
    assert len(api.sends) == cap
    rest = call_tool(tool, given).structured_content
    assert ([r["ref"] for r in rest["results"]], rest["complete"]) == (["@r2"], True)
    # What the first call read of the second release is not read again.
    assert len(api.sends) == (2 * each if cache == "normal" else cap + each)


@pytest.mark.parametrize(
    ("tool", "failing"), [(STATS, _stats("2")), (PRICES, _suggestions("2"))]
)
def test_a_failed_request_costs_only_its_release(
    tool: str, failing: str, api: _FakeAPI, market: Market
) -> None:
    market.failing[failing] = (500, "no")
    answer = answer_of(tool, "@r1", "@r2", "@m3", "@r5", max_requests=30)
    status = [(r["status"], r.get("error", {}).get("code")) for r in answer["results"]]
    assert status == [
        *(("found", None), ("failed", "api_error")),
        *(("failed", "invalid_argument"), ("found", None)),
    ]
    assert (answer["complete"], answer["next"]) == (True, None)
    # No half answer: the numbers that were read are not shown without the others.
    assert "release" not in answer["results"][1]
    assert not any(path.endswith("/3") for path in _paths(api.sends))


@pytest.mark.parametrize(
    ("tool", "failing"), [(STATS, _stats("2")), (PRICES, _stats("2"))]
)
def test_a_rate_limit_ends_the_call_at_its_release(
    tool: str, failing: str, api: _FakeAPI, market: Market
) -> None:
    market.failing[failing] = (429, "slow down")
    answer = answer_of(tool, "@r1", "@r2", "@r5")
    assert [r["status"] for r in answer["results"]] == ["found", "failed"]
    assert (answer["complete"], answer["stop"]["retry_after"]) == (False, 7)
    assert answer["next"]["arguments"]["refs"] == ["@r2", "@r5"]
    assert api.sends[-1][0] == failing


def test_missing_seller_settings_say_who_fills_them_in(
    api: _FakeAPI, market: Market, caplog: pytest.LogCaptureFixture
) -> None:
    market.failing[_suggestions("1")] = (404, SETTINGS)
    result = call_tool(PRICES, {"refs": ["@r1"]})
    answer = result.structured_content
    (failed,) = answer["results"]
    error = failed["error"]
    assert (result.is_error, error["code"]) == (True, "seller_settings_required")
    assert error["retryable"] is False
    assert "discogs.com/settings/seller" in error["advice"]
    assert "`get_market_stats`" in error["advice"]
    assert "10.0.0.1" not in str(result)
    assert "10.0.0.1" in caplog.text
    # Neither the stats nor the release is asked for, and the other tool needs none.
    assert _paths(api.sends) == [_suggestions("1")]
    assert releases(answer_of(STATS, "@r1"))[0]["market"]["for_sale"] == 6


@pytest.mark.parametrize(
    ("tool", "consumer", "said"),
    [
        (PRICES, True, "Price suggestions need the credentials of a user"),
        (PRICES, False, "Discogs rejected the credentials"),
        (STATS, True, "Discogs rejected the credentials"),
    ],
)
def test_a_refusal_of_the_credentials_names_what_to_change(
    tool: str,
    consumer: bool,
    said: str,
    real_sdk: RealSdk,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if consumer:
        monkeypatch.delenv("DISCOGS_TOKEN")
        monkeypatch.setenv("DISCOGS_CONSUMER_KEY", "key")
        monkeypatch.setenv("DISCOGS_CONSUMER_SECRET", "s3cret")
    real_sdk.respond = lambda _request: httpx2.Response(401, json={"message": "no"})
    result = call_tool(tool, {"refs": ["@r1"]})
    (failed,) = result.structured_content["results"]
    assert (result.is_error, failed["error"]["code"]) == (True, "auth_required")
    assert failed["error"]["message"].startswith(said)
    assert "s3cret" not in str(result)


@pytest.mark.parametrize(
    ("tool", "arguments", "said"),
    [
        (STATS, {"currency": "eur"}, "currency: "),
        (STATS, {"currency": "XXX"}, "currency: "),
        (PRICES, {"currency": "EUR"}, "an unknown argument: "),
        (STATS, {"max_requests": 1}, "max_requests: "),
        (PRICES, {"max_requests": 2}, "max_requests: "),
        (STATS, {"refs": []}, "refs: "),
        (PRICES, {"refs": ["1"]}, "refs.0: "),
    ],
)
def test_what_a_tool_does_not_take_sends_nothing(
    tool: str, arguments: dict[str, Any], said: str, real_sdk: RealSdk
) -> None:
    result = call_tool(tool, {"refs": ["@r1"], **arguments})
    error = result.structured_content["error"]
    assert (result.is_error, error["code"]) == (True, "invalid_argument")
    assert error["message"].startswith(said)
    assert (real_sdk.sends, real_sdk.clients) == ([], [])


def test_the_descriptions_promise_no_sale_and_no_copy() -> None:
    stats, prices = (
        TOOLS[tool].listing().description or "" for tool in (STATS, PRICES)
    )
    assert "not what a copy sold for" in stats
    assert "do not promise one" in stats
    assert "not a sale, an offer or a copy for sale" in prices


def test_the_guide_shows_what_a_client_gets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCOGS_TOKEN", "fake")
    guide = (ROOT / "docs" / "mcp.md").read_text(encoding="utf-8")

    def _respond(path: str, _params: dict[str, str]) -> object:
        if path == _stats("352665"):
            price = {"value": 9.99, "currency": "GBP"}
            return {"num_for_sale": 9, "lowest_price": price}
        if path == _suggestions("352665"):
            return {k: v for k, v in SUGGESTED.items() if k != "Poor (P)"}
        community = {
            "have": 5210,
            "want": 1804,
            "rating": {"count": 612, "average": 4.52},
        }
        artists = [{"id": 3857, "name": "Nine Inch Nails"}]
        return {
            "id": 352665,
            "title": "The Downward Spiral",
            "year": 2004,
            "artists": artists,
            "community": community,
        }

    _FakeAPI(monkeypatch, _respond)
    for tool in (STATS, PRICES):
        section = guide.split(f"### {tool}")[1].split("\n### ")[0]
        (given,) = map(json.loads, re.findall(r"call with `(\{.*?\})`", section))
        (shown,) = map(json.loads, re.findall(r"```json\n(.*?)```", section, re.DOTALL))
        assert answer_of(tool, **given)["results"] == [shown]
