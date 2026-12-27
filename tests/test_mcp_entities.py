"""`get_details` and `get_tracklist` of the MCP server, called through the SDK's own
client: the documents of each kind of entity against those the CLI prints, what is asked
for on request, and where a call that needs more than one request per ref stops.

The whole module skips where the `mcp` extra is not installed."""

from __future__ import annotations

import json
import re
from typing import Any, get_args

import httpx2
import pytest
from click.testing import CliRunner

pytest.importorskip("mcp")

from agent_discogs.cli import cli
from agent_discogs.mcp_server import details, documents
from agent_discogs.projections import RELEASE_GROUPS
from tests.conftest import REPO_ROOT, RealSdk, ReleaseCatalogue, call_tool

RICH = {
    "id": 1,
    "uri": "https://www.discogs.com/release/1",
    "title": "T",
    "artists": [
        {"id": 5, "name": "A", "join": "&"},
        {"id": 6, "name": "B", "join": ""},
    ],
    "year": 1994,
    "released": "1994-05-00",
    "date_added": "2004-01-02T03:04:05-08:00",
    "country": "US",
    "labels": [{"id": 7, "name": "L", "catno": "X-1"}],
    "formats": [{"name": "Vinyl", "qty": "2", "descriptions": ["LP"]}],
    "genres": ["Rock"],
    "styles": ["Industrial"],
    "master_id": 9,
    "notes": "[b]Loud[/b]",
    "extraartists": [
        {"id": 8, "name": "P", "role": "Producer", "tracks": "1a"},
        {"id": 0, "name": "Q", "role": "Producer", "tracks": ""},
    ],
    "identifiers": [
        {"type": "Barcode", "value": "123", "description": "Text"},
        {"type": "Other", "value": "X"},
    ],
    "companies": [
        {"id": 7, "name": "L", "catno": "C-1", "entity_type_name": "Pressed By"}
    ],
    "images": [
        {"type": "primary", "uri": "https://i.discogs.com/1", "width": 6, "height": 5},
        {"type": "secondary", "uri": "", "uri150": "https://i.discogs.com/t"},
    ],
    "community": {"have": 3, "want": 0, "rating": {"average": 4.5, "count": 2}},
    "num_for_sale": 2,
    "lowest_price": 9.5,
    "tracklist": [
        {"position": "", "type_": "heading", "title": "Side A", "duration": ""},
        {
            "position": "1",
            "type_": "index",
            "title": "Suite",
            "duration": "9:00",
            "artists": [{"id": 5, "name": "A"}],
            "sub_tracks": [{"position": "1a", "type_": "track", "title": "One"}],
        },
    ],
}
MASTER = {
    **{k: RICH[k] for k in ("title", "artists", "year", "genres", "styles")},
    **{k: RICH[k] for k in ("num_for_sale", "lowest_price", "tracklist")},
    "id": 9,
    "uri": "https://www.discogs.com/master/9",
    "main_release": 1,
}
ARTIST = {
    "id": 5,
    "name": "A",
    "uri": "https://www.discogs.com/artist/5",
    "profile": "A [b]group[/b] with [a=B].",
    "urls": ["https://a.example"],
    "members": [
        {"id": 6, "name": "B", "active": True},
        {"id": 8, "name": "P", "active": False},
    ],
}
LABEL = {
    "id": 7,
    "name": "L",
    "uri": "https://www.discogs.com/label/7",
    "profile": "A label.",
    "urls": ["https://l.example"],
    "parent_label": {"id": 70, "name": "Parent"},
    "sublabels": [{"id": 71, "name": "Sub"}],
}
BODIES = {
    "/releases/1": RICH,
    "/masters/9": MASTER,
    "/artists/5": ARTIST,
    "/labels/7": LABEL,
}


def rich(sdk: RealSdk) -> None:
    sdk.respond = lambda request: httpx2.Response(200, json=BODIES[request.url.path])


def answer_of(tool: str, *refs: str, **arguments: Any) -> dict[str, Any]:
    result = call_tool(tool, {"refs": list(refs), **arguments})
    assert not result.is_error, result.content[0].text
    return result.structured_content


def printed(*args: str) -> dict[str, Any]:
    result = CliRunner().invoke(cli, [*args, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def places(answer: dict[str, Any]) -> list[tuple[int, str, str]]:
    return [(r["position"], r["ref"], r["status"]) for r in answer["results"]]


# Four kinds of entity


def test_each_kind_is_the_document_the_cli_prints(real_sdk: RealSdk) -> None:
    rich(real_sdk)
    refs = {"label": "@l7", "release": "@r1", "artist": "@a5", "master": "@m9"}
    answer = answer_of("get_details", *refs.values(), "@l7")
    assert real_sdk.sends == ["/labels/7", "/releases/1", "/artists/5", "/masters/9"]
    assert places(answer) == [
        (position, ref, "found")
        for position, ref in enumerate([*refs.values(), "@l7"], 1)
    ]
    for (kind, ref), result in zip(refs.items(), answer["results"], strict=False):
        assert set(result) == {"position", "ref", "status", kind}
        assert result[kind] == printed("get", kind, ref)
    whole = {documents.Master: 3, documents.Artist: 2, documents.Label: 0}
    kinds = list(refs)
    for model, index in whole.items():
        assert set(answer["results"][index][kinds[index]]) == set(model.model_fields)
    assert answer["results"][4]["label"] == answer["results"][0]["label"]
    assert answer["cost"]["cache_hits"] == 1


def test_a_failure_leaves_the_other_kinds(
    release_catalogue: ReleaseCatalogue, real_sdk: RealSdk
) -> None:
    release_catalogue.failing["/artists/5"] = 404
    answer = answer_of("get_details", "@m9", "@a5", "@r2")
    assert places(answer) == [
        (1, "@m9", "found"),
        (2, "@a5", "failed"),
        (3, "@r2", "found"),
    ]
    error = answer["results"][1]["error"]
    assert (error["code"], error["message"]) == ("not_found", "Discogs has no @a5.")
    assert (answer["complete"], len(real_sdk.sends)) == (True, 3)


# More of a release


def test_the_groups_are_those_of_the_cli() -> None:
    assert get_args(details.Group) == tuple(RELEASE_GROUPS)


@pytest.mark.parametrize(
    "groups", [[], *([group] for group in RELEASE_GROUPS), [*RELEASE_GROUPS]]
)
def test_only_the_groups_asked_for_are_added(
    groups: list[str], real_sdk: RealSdk
) -> None:
    rich(real_sdk)
    (result,) = answer_of("get_details", "@r1", include=[*groups, *groups])["results"]
    asked = [f"--include={group}" for group in groups]
    assert result["release"] == printed("get", "release", "@r1", *asked)
    assert set(result["release"]) & set(RELEASE_GROUPS) == set(groups)
    assert real_sdk.sends == ["/releases/1"]


def test_a_release_can_have_every_field(real_sdk: RealSdk) -> None:
    rich(real_sdk)
    given = {"include": [*RELEASE_GROUPS], "master_year": True}
    (result,) = answer_of("get_details", "@r1", **given)["results"]
    fields = set(documents.Release.model_fields) - {"master_year_error"}
    assert set(result["release"]) == fields
    # An image that Discogs sent no link for has none, never its thumbnail.
    assert result["release"]["images"][1] == {"type": "secondary"}


@pytest.mark.usefixtures("release_catalogue")
def test_a_group_discogs_has_nothing_for_is_left_out() -> None:
    given = {"include": [*RELEASE_GROUPS], "master_year": True}
    (result,) = answer_of("get_details", "@r2", **given)["results"]
    assert result["release"] == {"ref": "@r2", "title": "Alone"}


# The year of the master


def test_the_year_of_a_master_is_one_more_request(
    release_catalogue: ReleaseCatalogue, real_sdk: RealSdk
) -> None:
    plain = answer_of("get_details", "@r1")["results"][0]["release"]
    assert real_sdk.sends == ["/releases/1"]
    answer = answer_of("get_details", "@r1", "@r2", "@r1", master_year=True)
    assert real_sdk.sends == ["/releases/1", "/masters/9", "/releases/2"]
    first, second, third = (r["release"] for r in answer["results"])
    assert first == {**plain, "master_year": 1959} == third
    assert "master_year" not in second  # it has no master
    assert first == printed("get", "release", "@r1", "--master-year")

    release_catalogue.master["year"] = 0  # not known
    unknown = answer_of("get_details", "@r1", master_year=True, cache="fresh")
    assert unknown["results"][0]["release"] == plain


def test_a_master_that_is_gone_leaves_the_release(
    release_catalogue: ReleaseCatalogue, real_sdk: RealSdk
) -> None:
    release_catalogue.failing["/masters/9"] = 404
    answer = answer_of("get_details", "@r1", "@r2", master_year=True)
    release = answer["results"][0]["release"]
    error = release.pop("master_year_error")
    assert (error["code"], error["message"]) == ("not_found", "Discogs has no @m9.")
    assert error["retry_after"] is None
    assert release == answer_of("get_details", "@r1")["results"][0]["release"]
    assert places(answer) == [(1, "@r1", "found"), (2, "@r2", "found")]
    assert real_sdk.sends == ["/releases/1", "/masters/9", "/releases/2"]


@pytest.mark.usefixtures("release_catalogue")
def test_a_cached_release_with_a_master_that_is_not(real_sdk: RealSdk) -> None:
    answer_of("get_details", "@r1")
    answer = answer_of("get_details", "@r1", master_year=True, cache="cached")
    release = answer["results"][0]["release"]
    assert release["master_year_error"]["code"] == "cache_miss"
    assert "@m9" in release["master_year_error"]["message"]
    assert "master_year" not in release
    assert real_sdk.sends == ["/releases/1"]


@pytest.mark.usefixtures("release_catalogue")
def test_a_cap_spent_before_the_master_goes_on_with_its_release(
    real_sdk: RealSdk,
) -> None:
    refs = ["@r2", "@r1", "@r2", "@r1"]
    answer = answer_of("get_details", *refs, master_year=True, max_requests=2)
    assert places(answer) == [(1, "@r2", "found")]
    assert (answer["complete"], answer["stop"]["reason"]) == (False, "max_requests")
    given = {"refs": refs[1:], "master_year": True, "max_requests": 2}
    assert answer["next"] == {"tool": "get_details", "arguments": given}
    assert real_sdk.sends == ["/releases/2", "/releases/1"]

    onward = call_tool("get_details", answer["next"]["arguments"]).structured_content
    assert [r["ref"] for r in onward["results"]] == refs[1:]
    assert onward["results"][0]["release"]["master_year"] == 1959
    assert (onward["complete"], onward["next"]) == (True, None)
    # Only the year was missing: the releases came from the cache.
    assert real_sdk.sends == ["/releases/2", "/releases/1", "/masters/9"]


def test_a_rate_limit_on_the_master_ends_the_call_at_its_release(
    release_catalogue: ReleaseCatalogue, real_sdk: RealSdk
) -> None:
    release_catalogue.failing["/masters/9"] = 429
    answer = answer_of("get_details", "@r2", "@r1", "@r2", master_year=True)
    assert places(answer) == [(1, "@r2", "found"), (2, "@r1", "failed")]
    assert answer["stop"]["reason"] == "rate_limited"
    assert answer["next"]["arguments"]["refs"] == ["@r1", "@r2"]
    assert real_sdk.sends == ["/releases/2", "/releases/1", "/masters/9"]


def test_a_failed_master_is_not_told_as_an_answer_for_the_release(
    release_catalogue: ReleaseCatalogue,
) -> None:
    release_catalogue.failing["/masters/9"] = 500
    answer = answer_of("get_details", "@r1", "@r2", master_year=True)
    assert places(answer) == [(1, "@r1", "failed"), (2, "@r2", "found")]
    message = answer["results"][0]["error"]["message"]
    assert message == "Discogs answered a request for @r1 with status 500."


@pytest.mark.parametrize(
    ("tool", "arguments", "said"),
    [
        (
            "get_details",
            {"refs": ["@r1", "@m9"], "include": ["images"]},
            "include: only a release has that",
        ),
        (
            "get_details",
            {"refs": ["@a5"], "include": ["notes"], "master_year": True},
            "include, master_year: only a release has that",
        ),
        (
            "get_details",
            {"refs": ["@r1", "@l7"], "master_year": True},
            "master_year: only a release has that",
        ),
        (
            "get_details",
            {"refs": ["@r1"], "master_year": True, "max_requests": 1},
            "max_requests: a release and the year of its master take 2 requests",
        ),
        ("get_details", {"refs": ["@r1"], "include": ["videos"]}, "include.0: "),
        ("get_details", {"refs": ["@r1"], "master_year": "yes"}, "master_year: "),
        ("get_details", {"refs": ["@r1", "5"]}, "refs.1: a ref is @r (release)"),
        ("get_tracklist", {"refs": ["1"]}, "refs.0: a ref is @r for a release, then"),
        (
            "get_tracklist",
            {"refs": ["@r1"], "master_year": True},
            "an unknown argument: the tool takes ",
        ),
    ],
)
def test_what_cannot_be_answered_sends_nothing(
    tool: str, arguments: dict[str, Any], said: str, real_sdk: RealSdk
) -> None:
    result = call_tool(tool, arguments)
    assert result.is_error
    answer = result.structured_content
    assert (answer["error"]["code"], answer["results"]) == ("invalid_argument", [])
    assert said in answer["error"]["message"]
    assert real_sdk.sends == []


# Tracklists


def test_a_tracklist_is_the_one_the_cli_prints(real_sdk: RealSdk) -> None:
    rich(real_sdk)
    (result,) = answer_of("get_tracklist", "@r1")["results"]
    release = result["release"]
    assert release == printed("tracks", "@r1")
    heading, suite = release["tracklist"]
    assert heading == {"title": "Side A", "type": "heading"}
    assert (suite["type"], suite["duration"]) == ("index", "9:00")
    assert suite["artists"] == [{"ref": "@a5", "name": "A"}]
    # A part without a duration has none.
    assert suite["sub_tracks"] == [{"pos": "1a", "title": "One"}]
    # The release alone was read, and nothing of its master.
    assert real_sdk.sends == ["/releases/1"]


def test_tracklists_keep_their_places_beside_a_failure(
    release_catalogue: ReleaseCatalogue, real_sdk: RealSdk
) -> None:
    release_catalogue.failing["/releases/3"] = 404
    refs = ("@r1", "@m9", "@r3", "@r2", "@r1")
    answer = answer_of("get_tracklist", *refs)
    status = ("found", "failed", "failed", "found", "found")
    assert places(answer) == [
        (position, ref, what)
        for position, (ref, what) in enumerate(zip(refs, status, strict=True), 1)
    ]
    codes = [r["error"]["code"] for r in answer["results"] if r["status"] == "failed"]
    assert codes == ["invalid_argument", "not_found"]
    assert "release refs (@r...)" in answer["results"][1]["error"]["message"]
    assert answer["results"][3]["release"] == {"ref": "@r2", "title": "Alone"}
    assert answer["results"][0]["release"] == answer["results"][4]["release"]
    assert real_sdk.sends == ["/releases/1", "/releases/3", "/releases/2"]


@pytest.mark.usefixtures("release_catalogue")
def test_a_capped_call_goes_on_with_the_same_tool(real_sdk: RealSdk) -> None:
    answer = answer_of("get_tracklist", "@r1", "@r2", max_requests=1)
    assert places(answer) == [(1, "@r1", "found")]
    given = {"refs": ["@r2"], "max_requests": 1}
    assert answer["next"] == {"tool": "get_tracklist", "arguments": given}
    # What get_tracklist read serves get_details too.
    answer_of("get_details", "@r1")
    assert real_sdk.sends == ["/releases/1"]


def test_the_guide_shows_the_tracklists_a_client_gets(real_sdk: RealSdk) -> None:
    guide = (REPO_ROOT / "docs" / "mcp.md").read_text(encoding="utf-8")
    section = guide.split("\n### get_tracklist\n")[1].split("\n### ")[0]
    (block,) = re.findall(r"```json\n(.*?)```", section, re.DOTALL)
    shown = json.loads(block)["results"]
    track = {"position": "1", "title": "Mr. Self Destruct", "duration": "4:30"}
    body = {"id": 847868, "title": "The Downward Spiral", "tracklist": [track]}
    real_sdk.respond = lambda _request: httpx2.Response(200, json=body)
    answer = answer_of("get_tracklist", *(r["ref"] for r in shown))
    assert answer["results"] == shown
