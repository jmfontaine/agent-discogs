"""`get_collection` and `check_ownership`, the tools of the MCP server that read the
user's collection: their answers against the CLI's over the same collection, what a
read that stopped short says, and what is refused before a request.

The whole module skips where the `mcp` extra is not installed."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, get_args

import httpx2
import pytest

pytest.importorskip("mcp")

from agent_discogs.collection import RECORD_SORTS
from agent_discogs.mcp_server import collection
from agent_discogs.mcp_server.tools import TOOLS
from tests.conftest import (
    _FIELDS,
    _FOLDER_LIST,
    _RECORDS,
    _USER,
    REPO_ROOT,
    _Account,
    _Collection,
    _FakeAPI,
    _paths,
    fresh_json,
)

_IDENTITY = "/oauth/identity"
Ask = Callable[..., Any]
Serve = Callable[..., _FakeAPI]


def _follow(mcp_answer: Ask, answer: dict[str, Any]) -> dict[str, Any]:
    onward = answer["next"]
    return mcp_answer(onward["tool"], **onward["arguments"])


def _ownerships(answer: dict[str, Any]) -> list[Any]:
    """`owned` of each result, or the code of its error."""
    return [
        r["ownership"]["owned"] if r["status"] == "checked" else r["error"]["code"]
        for r in answer["results"]
    ]


class TestTheCliAndTheToolsAgree:
    @pytest.mark.parametrize(
        ("arguments", "argv"),
        [
            ({}, []),
            ({"page": 2, "limit": 3}, ["--page=2", "--limit=3"]),
            ({"custom_fields": True}, ["--fields"]),
            ({"sort": "added", "descending": True}, ["--sort=added", "--desc"]),
            ({"folder": "vinyl"}, ["--folder=vinyl"]),
            (
                {"style": "tech*", "format": "vinyl", "folder": "All"},
                ["--style=tech*", "--format=vinyl", "--folder=All"],
            ),
            (
                {
                    "artist_ref": "@a4242",
                    "artist": "art*",
                    "genre": "electronic",
                    "label": "tresor",
                    "release_type": "official",
                    "title": "record *",
                    "year": "199*",
                    "limit": 100,
                    "max_requests": 4,
                },
                [
                    *("--artist-ref=@a4242", "--artist=art*", "--genre=electronic"),
                    *("--label=tresor", "--release-type=official", "--year=199*"),
                    *("--title=record *", "--limit=100", "--max-requests=4"),
                ],
            ),
        ],
    )
    def test_a_page_of_copies(
        self,
        serve_user: Serve,
        mcp_answer: Ask,
        arguments: dict[str, Any],
        argv: list[str],
    ) -> None:
        api = serve_user(_Collection())
        answer = mcp_answer("get_collection", cache="fresh", **arguments)
        sent = list(api.sends)
        document, cli_sent = fresh_json(api, "collection", *argv)
        assert answer["results"] == document["results"] != []
        assert answer["page"]["total_items"] == document["pagination"]["total_items"]
        onward = answer["next"]["arguments"] if answer["next"] else {}
        assert onward.get("after") == document["pagination"].get("next_cursor")
        assert sent == cli_sent

    def test_which_refs_the_user_owns(self, serve_user: Serve, mcp_answer: Ask) -> None:
        api = serve_user(_Account())
        refs = ["@r3", "@m77", "@r9", "@m88", "@r6", "@r3"]
        answer = mcp_answer("check_ownership", refs=refs, cache="fresh")
        sent = list(api.sends)
        document, cli_sent = fresh_json(api, "owned", *refs)
        for result, shown in zip(answer["results"], document, strict=True):
            found = result["ownership"]
            assert result["ref"] == shown.pop("ref")
            assert found.pop("may_be_low") is False
            if "collection" in shown:
                assert found["collection"].pop("stop_reason") is None
            assert found == shown
        # Two masters, one read of the collection.
        assert _paths(sent).count(_RECORDS) == 3
        assert sorted(_paths(sent)) == sorted(_paths(cli_sent))
        assert (answer["complete"], answer["next"]) == (True, None)

    def test_the_orders_are_those_of_the_application(self) -> None:
        orders, _none = get_args(collection.Arguments.model_fields["sort"].annotation)
        assert get_args(orders) == RECORD_SORTS


class TestCopies:
    def test_two_copies_of_a_release_are_two_results(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        serve_user(_Collection())
        answer = mcp_answer(
            "get_collection", limit=100, max_requests=5, title="Record *"
        )
        answer["results"] += _follow(mcp_answer, answer)["results"]
        first, second = [r for r in answer["results"] if r["ref"] == "@r7"]
        assert (first["folder"], second["folder"]) == ("Vinyl", "Uncategorized")
        assert (first["rating"], "rating" in second) == (4, False)

    def test_the_users_notes_are_read_only_when_asked_for(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        api = serve_user(_Collection())
        assert "fields" not in mcp_answer("get_collection")["results"][3]
        assert _FIELDS not in _paths(api.sends)
        copy = mcp_answer("get_collection", custom_fields=True)["results"][3]
        assert copy["fields"] == {"Media Condition": "VG+", "Notes": "Shelf A3"}

    def test_pages_go_on_by_number(self, serve_user: Serve, mcp_answer: Ask) -> None:
        serve_user(_Collection(8))
        first = mcp_answer("get_collection", sort="title")
        assert first["next"]["arguments"] == {"sort": "title", "page": 2}
        assert (first["records_checked"], first["complete"]) == (None, True)
        second = _follow(mcp_answer, first)
        assert len(first["results"]) + len(second["results"]) == 8
        assert second["next"] is None

    def test_a_page_past_the_end_says_so(
        self, serve_user: Serve, mcp_call: Ask
    ) -> None:
        world = _Collection(8)

        def respond(path: str, params: dict[str, str]) -> object:
            if params.get("page") == "9":
                return httpx2.Response(404, json={"message": "Page 9 not found"})
            return world(path, params)

        serve_user(respond)
        error = mcp_call("get_collection", page=9).structured_content["error"]
        assert error["code"] == "not_found"
        assert "a `page` past the last one is not found" in error["advice"]

    def test_a_filtered_read_goes_on_where_it_stopped(
        self, serve_user: Serve, mcp_call: Ask
    ) -> None:
        """Every match once and in order, each page asked for once."""
        api = serve_user(_Collection())
        given = {"style": "Techno", "limit": 100, "max_requests": 3}
        found, checked, texts, costs = [], [], [], []
        while given:
            result = mcp_call("get_collection", **given)
            answer = result.structured_content
            found += [copy["ref"] for copy in answer["results"]]
            checked.append(answer["records_checked"])
            costs.append((answer["cost"]["requests"], answer["cost"]["cache_hits"]))
            texts.append(result.content[0].text)
            given = answer["next"] and answer["next"]["arguments"]
        assert _paths(api.sends) == [_IDENTITY, _FOLDER_LIST, *[_RECORDS] * 3]
        assert [params["page"] for _path, params in api.sends[2:]] == ["1", "2", "3"]
        assert costs == [(3, 0), (2, 2)]
        whole, _sent = fresh_json(api, "collection", "--style=Techno", "--limit=100")
        assert found == [copy["ref"] for copy in whole["results"]]
        assert len(found) == 12
        assert checked == [100, 250]
        assert "100 of 250 records checked. Copies in the rest may match" in texts[0]
        assert "Stopped early (max_requests)" in texts[0]
        assert "250 of 250 records checked.\n" in texts[1]

    def test_the_highest_page_a_cursor_takes_still_goes_on(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        """Its page only counts what was shown: the row moves on, and no call gets a
        cursor that the next one refuses."""
        serve_user(_Collection())
        given = {"style": "Techno", "limit": 1}
        whole = mcp_answer("get_collection", style="Techno", limit=3)["results"]
        answer = mcp_answer("get_collection", after="999999999:0", **given)
        first, cursor = answer["results"], answer["next"]["arguments"]["after"]
        assert cursor.startswith("999999999:")
        answer = _follow(mcp_answer, answer)
        assert first + answer["results"] == whole[:2]
        assert answer["next"]["arguments"]["after"] != cursor

    def test_a_list_shorter_than_it_says_is_not_counted_in_full(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        world = _Collection()

        def respond(path: str, params: dict[str, str]) -> object:
            answer: Any = world(path, params)
            if params.get("page") == "3":
                del answer["releases"][-1]
            return answer

        serve_user(respond)
        answer = mcp_answer("get_collection", year="1950")
        assert (answer["results"], answer["next"]) == ([], None)
        assert (answer["records_checked"], answer["page"]["total_items"]) == (249, 250)

    def test_a_cap_spent_before_the_first_record_claims_nothing(
        self, serve_user: Serve, mcp_call: Ask
    ) -> None:
        api = serve_user(_Collection())
        result = mcp_call("get_collection", year="2001", max_requests=1)
        answer = result.structured_content
        assert (answer["results"], answer["complete"]) == ([], False)
        assert (answer["records_checked"], answer["page"]["total_items"]) == (0, None)
        assert "0 of an unknown number of records checked" in result.content[0].text
        # The username is cached now, so the call in `next` gets further.
        for _ in range(2):
            given = answer["next"]["arguments"]
            answer = mcp_call("get_collection", **given).structured_content
        assert len(answer["results"]) == 5
        assert _paths(api.sends) == [_IDENTITY, _FOLDER_LIST, _RECORDS]

    def test_a_later_429_keeps_the_copies_found(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        serve_user(_Collection(throttle=("page:2",)))
        answer = mcp_answer("get_collection", style="Techno", limit=100)
        assert len(answer["results"]) == 4
        assert (answer["records_checked"], answer["complete"]) == (100, False)
        stop = answer["stop"]
        assert (stop["reason"], stop["retry_after"]) == ("rate_limited", 30)
        assert answer["next"]["arguments"]["after"] == "2:100"

    @pytest.mark.parametrize("cut", ["identity", "folders", "fields", "page:1"])
    def test_a_429_before_the_first_copy_says_how_to_go_on(
        self, serve_user: Serve, mcp_call: Ask, cut: str
    ) -> None:
        world = _Collection(throttle=(cut,))
        api = serve_user(world)
        given = {"style": "Techno", "custom_fields": True}
        result = mcp_call("get_collection", **given)
        answer = result.structured_content
        assert (result.is_error, answer["error"]["code"]) == (True, "rate_limited")
        assert "Wait 30 seconds, then call again" in answer["error"]["advice"]
        assert (answer["stop"], answer["next"]) == (None, None)
        assert answer["records_checked"] is None
        sent = len(api.sends)
        world.throttle = ()
        again = mcp_call("get_collection", **given)
        assert len(again.structured_content["results"]) == 5
        assert sent <= 4

    def test_broken_text_does_not_cost_the_page(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        record = _Collection.record(0)
        record["basic_information"]["title"] = "a\ud800b"
        world = _Collection(1, odd={0: record})

        def respond(path: str, params: dict[str, str]) -> object:
            body = world(path, params)
            return httpx2.Response(200, content=json.dumps(body).encode())

        serve_user(respond)
        (copy,) = mcp_answer("get_collection")["results"]
        assert copy["title"] == "Artist - a?b"


class TestFolders:
    def test_an_unknown_folder_names_the_ones_there_are(
        self,
        serve_user: Serve,
        mcp_call: Ask,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        folders = [{"id": 0, "name": "All"}, {"id": 8, "name": "Jazz\n\x1b[2J\ud800"}]
        world = _Collection(folders=folders)

        def respond(path: str, params: dict[str, str]) -> object:
            return httpx2.Response(200, content=json.dumps(world(path, params)))

        api = serve_user(respond)
        result = mcp_call("get_collection", folder="s3cret")
        assert result.is_error
        error = result.structured_content["error"]
        assert error["code"] == "invalid_argument"
        assert "All, Jazz \\x1b[2J?" in error["advice"]
        assert "s3cret" not in str(result)
        assert caplog.text == ""
        assert _paths(api.sends) == [_IDENTITY, _FOLDER_LIST]

    def test_a_name_two_folders_have(self, serve_user: Serve, mcp_call: Ask) -> None:
        folders = [{"id": 8, "name": "Jazz"}, {"id": 9, "name": "jazz"}]
        serve_user(_Collection(folders=folders))
        result = mcp_call("get_collection", folder="JAZZ", artist="x")
        error = result.structured_content["error"]
        assert "Jazz (id 8), jazz (id 9)" in error["message"]

    @pytest.mark.parametrize("ref", ["@r3", "@m77"])
    def test_copies_are_known_without_the_folder_names(
        self, serve_user: Serve, mcp_answer: Ask, ref: str
    ) -> None:
        world = _Account(throttle=("folders",))
        api = serve_user(world)
        answer = mcp_answer("check_ownership", refs=[ref, "@r2"])
        (result,) = answer["results"]
        found = result["ownership"]
        assert found["may_be_low"] is False
        held = found["releases"][1] if ref == "@m77" else found
        assert (held["owned"], held["folders"]) == (2, ["folder 5", "folder 1"])
        # Nothing is sent after the 429, which the answer owns up to.
        assert _paths(api.sends)[-1] == _FOLDER_LIST
        stop = answer["stop"]
        assert (stop["reason"], stop["retry_after"]) == ("rate_limited", 30)
        world.throttle = ()
        named, other = _follow(mcp_answer, answer)["results"]
        assert "Vinyl" in json.dumps(named)
        assert other["ownership"]["folders"] == ["Uncategorized"]

    @pytest.mark.parametrize("ref", ["@r3", "@m77"])
    @pytest.mark.parametrize(
        ("status", "body"),
        [(503, {"message": "s3cret"}), (200, {"folders": [{"id": "s3cret"}]})],
    )
    def test_a_folder_list_that_fails_costs_no_copy(
        self,
        serve_user: Serve,
        mcp_answer: Ask,
        caplog: pytest.LogCaptureFixture,
        ref: str,
        status: int,
        body: dict[str, Any],
    ) -> None:
        world = _Account()

        def respond(path: str, params: dict[str, str]) -> object:
            if path == _FOLDER_LIST:
                return httpx2.Response(status, json=body)
            return world(path, params)

        api = serve_user(respond)
        answer = mcp_answer("check_ownership", refs=[ref, "@r2"])
        assert _ownerships(answer) == [2 if ref == "@r3" else 3, 1]
        assert answer["results"][1]["ownership"]["folders"] == ["folder 1"]
        assert (answer["complete"], answer["stop"]) == (True, None)
        assert _paths(api.sends).count(_FOLDER_LIST) == 1
        assert ("api_error" if status == 503 else "bad_response") in caplog.text
        assert "s3cret" not in str(answer)

    def test_a_cap_leaves_the_folder_names_out(
        self,
        serve_user: Serve,
        mcp_answer: Ask,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        serve_user(_Account())
        answer = mcp_answer("check_ownership", refs=["@r3"], max_requests=2)
        (result,) = answer["results"]
        assert result["ownership"]["owned"] == 2
        assert result["ownership"]["folders"] == ["folder 5", "folder 1"]
        assert answer["stop"]["reason"] == "max_requests"
        assert caplog.text == ""  # an expected stop
        (named,) = _follow(mcp_answer, answer)["results"]
        assert named["ownership"]["folders"] == ["Vinyl", "Uncategorized"]


class TestOwnershipOfAPart:
    @pytest.mark.parametrize(
        ("world", "arguments", "reason"),
        [
            (_Account(), {"max_requests": 2}, "max_requests"),
            (_Account(throttle=("collection:2",)), {}, "rate_limited"),
        ],
    )
    def test_no_match_in_a_part_is_unknown_and_a_match_may_be_low(
        self,
        serve_user: Serve,
        mcp_call: Ask,
        world: _Account,
        arguments: dict[str, Any],
        reason: str,
    ) -> None:
        serve_user(world)
        owned = {}
        for ref in ("@m77", "@m88"):
            # Fresh, so each call meets the stop itself.
            given = {"refs": [ref], "cache": "fresh", **arguments}
            result = mcp_call("check_ownership", **given)
            answer = result.structured_content
            (found,) = [r["ownership"] for r in answer["results"]]
            assert found["may_be_low"] is True
            assert found["collection"] == {
                "complete": False,
                "records_read": 100,
                "total_records": 250,
                "stop_reason": reason,
            }
            assert (answer["complete"], answer["stop"]["reason"]) == (False, reason)
            owned[ref] = found["owned"], result.content[0].text
        assert owned["@m77"][0] == 2
        assert "1. @m77: at least 2 copies (100 of 250 records" in owned["@m77"][1]
        assert owned["@m88"][0] is None
        assert "1. @m88: not known; no copy in the part" in owned["@m88"][1]

    def test_the_call_in_next_reads_further(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        """The pages it read come from the cache, until the count is whole."""
        api = serve_user(_Account())
        answer = mcp_answer("check_ownership", refs=["@m88", "@m77"], max_requests=2)
        seen = [_ownerships(answer)]
        while answer["next"]:
            answer = _follow(mcp_answer, answer)
            seen.append(_ownerships(answer))
        # The third call names the folders, which the cap of the second left out.
        assert seen == [[None], [0, 3], [3]]
        assert len(api.sends) == 5

    def test_a_page_that_is_gone_is_not_a_master_that_is_not_there(
        self, serve_user: Serve, mcp_call: Ask
    ) -> None:
        world = _Account()

        def respond(path: str, params: dict[str, str]) -> object:
            if params.get("page") == "3":
                return httpx2.Response(404, json={"message": "Page 3 not found"})
            return world(path, params)

        serve_user(respond)
        result = mcp_call("check_ownership", refs=["@m77"])
        (failed,) = result.structured_content["results"]
        assert failed["error"]["code"] == "not_found"
        assert "Discogs has no" not in failed["error"]["message"]
        assert '`cache` set to "fresh"' in failed["error"]["advice"]

    def test_a_known_zero(self, serve_user: Serve, mcp_call: Ask) -> None:
        serve_user(_Account())
        result = mcp_call("check_ownership", refs=["@m88", "@r9"])
        for checked in result.structured_content["results"]:
            assert checked["ownership"]["owned"] == 0
            assert checked["ownership"]["may_be_low"] is False
        assert "1. @m88: not owned.\n2. @r9: not owned.\n" in result.content[0].text

    def test_a_fresh_read_its_cap_stopped_has_no_next(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        """Nothing is kept for it, so it would stop at the same place for ever."""
        serve_user(_Account())
        given = {"cache": "fresh", "max_requests": 3}
        answer = mcp_answer("check_ownership", refs=["@m77", "@r2"], **given)
        assert answer["next"] is None
        assert "A higher `max_requests`" in answer["stop"]["advice"]
        # A ref that cost nothing gives the next call no more of the cap.
        answer = mcp_answer("check_ownership", refs=["@a5", "@m77"], **given)
        assert answer["next"] is None
        # Nor does a master, whose collection the next one reads again.
        four = {**given, "max_requests": 4}
        answer = mcp_answer("check_ownership", refs=["@m88", "@m77"], **four)
        assert (_ownerships(answer), answer["next"]) == ([0, 3], None)
        # A release after it needs no such read.
        answer = mcp_answer("check_ownership", refs=["@m88", "@r2"], **four)
        assert answer["next"]["arguments"]["refs"] == ["@r2"]
        # After a release, the read has more of the cap to itself.
        answer = mcp_answer("check_ownership", refs=["@r2", "@m77"], **given)
        assert _ownerships(answer) == [1, None]
        assert answer["next"]["arguments"]["refs"] == ["@m77"]

    def test_a_read_that_failed_frees_its_requests(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        """The next master had to read the collection again, from what was left."""
        world, broken = _Account(), [True]

        def respond(path: str, params: dict[str, str]) -> object:
            if path == _RECORDS and broken:
                broken.pop()
                return httpx2.Response(503, json={})
            return world(path, params)

        serve_user(respond)
        given = {"cache": "fresh", "max_requests": 4}
        answer = mcp_answer("check_ownership", refs=["@m77", "@m88"], **given)
        assert _ownerships(answer) == ["api_error", None]
        assert answer["next"]["arguments"]["refs"] == ["@m88"]
        assert _ownerships(_follow(mcp_answer, answer)) == [0]

    def test_a_changed_list_does_not_end_the_batch(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        world = _Account()

        def respond(path: str, params: dict[str, str]) -> object:
            answer: Any = world(path, params)
            if params.get("page") == "2" and path == _RECORDS:
                answer["pagination"]["items"] = 249
            return answer

        serve_user(respond)
        answer = mcp_answer("check_ownership", refs=["@m88", "@r3"])
        unknown, known = [r["ownership"] for r in answer["results"]]
        assert (unknown["owned"], known["owned"]) == (None, 2)
        assert unknown["collection"]["stop_reason"] == "listing_changed"
        assert (answer["complete"], answer["next"]) == (False, None)
        assert '`cache` set to "fresh"' in answer["stop"]["advice"]

    def test_a_429_on_the_username_is_reported_once(
        self, serve_user: Serve, mcp_call: Ask
    ) -> None:
        api = serve_user(_Account(throttle=("identity",)))
        result = mcp_call("check_ownership", refs=["@r3", "@m77"])
        answer = result.structured_content
        assert result.is_error
        assert _ownerships(answer) == ["rate_limited"]
        assert answer["next"]["arguments"]["refs"] == ["@r3", "@m77"]
        assert "Wait 30 seconds" in answer["stop"]["advice"]
        assert "1. @r3 failed (rate_limited)" in result.content[0].text
        assert _paths(api.sends) == [_IDENTITY]


class TestEachCall:
    def test_nothing_read_is_kept_in_memory(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        api = serve_user(_Account())
        for _ in range(2):
            api.sends.clear()
            mcp_answer("check_ownership", refs=["@m77"], cache="fresh")
            assert _paths(api.sends) == [_IDENTITY, *[_RECORDS] * 3, _FOLDER_LIST]

    def test_a_low_cap_takes_nothing_from_a_cached_read(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        api = serve_user(_Collection())
        given = {"style": "Techno", "limit": 100, "max_age_seconds": 30}
        whole = mcp_answer("get_collection", **given)
        api.sends.clear()
        again = mcp_answer("get_collection", cache="cached", max_requests=1, **given)
        assert again["results"] == whole["results"]
        assert api.sends == []

    def test_what_the_cache_lacks_is_no_answer(
        self, serve_user: Serve, mcp_call: Ask
    ) -> None:
        api = serve_user(_Account())
        mcp_call("check_ownership", refs=["@m77"], max_requests=2)
        api.sends.clear()
        result = mcp_call("check_ownership", refs=["@m77", "@r3"], cache="cached")
        assert _ownerships(result.structured_content) == ["cache_miss"] * 2
        listed = mcp_call("get_collection", cache="cached")
        assert listed.structured_content["error"]["code"] == "cache_miss"
        assert api.sends == []

    @pytest.mark.parametrize(
        ("name", "arguments"),
        [("get_collection", {}), ("check_ownership", {"refs": ["@r3", "@m77"]})],
    )
    @pytest.mark.parametrize("consumer", [False, True])
    def test_credentials_that_name_no_user_send_nothing(
        self,
        serve_user: Serve,
        monkeypatch: pytest.MonkeyPatch,
        mcp_call: Ask,
        name: str,
        arguments: dict[str, Any],
        consumer: bool,  # a parameter of the cases
    ) -> None:
        api = serve_user(_Account())
        monkeypatch.delenv("DISCOGS_TOKEN")
        if consumer:
            monkeypatch.setenv("DISCOGS_CONSUMER_KEY", "key")
            monkeypatch.setenv("DISCOGS_CONSUMER_SECRET", "secret")
        result = mcp_call(name, **arguments)
        error = result.structured_content["error"]
        assert (result.is_error, error["code"]) == (True, "auth_required")
        said = "name an app, not a user" if consumer else "has no Discogs credentials"
        assert said in error["message"]
        assert "DISCOGS_TOKEN" in error["advice"]
        assert api.sends == []

    @pytest.mark.parametrize(
        ("name", "arguments", "said"),
        [
            ("get_collection", {"username": "s3cret"}, "an unknown argument"),
            ("get_collection", {"token": "s3cret"}, "an unknown argument"),
            (
                "check_ownership",
                {"refs": ["@r1"], "username": "s3cret"},
                "an unknown argument",
            ),
            ("check_ownership", {"refs": ["1"]}, "refs.0: a ref is @r for a release "),
            ("get_collection", {"max_requests": 5}, "max_requests: nothing"),
            ("get_collection", {"after": "1:0"}, "after: only a filtered read"),
            ("get_collection", {"after": "s3cret", "year": "1"}, "after: "),
            ("get_collection", {"page": 2, "year": "1994"}, "page: a filtered read"),
            ("get_collection", {"page": 0}, "page: "),
            ("get_collection", {"limit": 101}, "limit: "),
            ("get_collection", {"descending": True}, "descending: it reverses"),
            ("get_collection", {"sort": "price"}, "sort: "),
            ("get_collection", {"folder": " "}, "folder: it is blank"),
            ("get_collection", {"style": ""}, "style: "),
            ("get_collection", {"artist_ref": "3857"}, "artist_ref: "),
            ("get_collection", {"release_type": "all"}, "release_type: "),
            (
                "get_collection",
                {"year": "1994", "cache": "fresh", "max_requests": 2},
                "it takes 3 or more",
            ),
            (
                "get_collection",
                {
                    "year": "1994",
                    "max_age_seconds": 0,
                    "custom_fields": True,
                    "max_requests": 3,
                },
                "it takes 4 or more",
            ),
        ],
    )
    def test_what_cannot_be_asked_sends_nothing(
        self,
        serve_user: Serve,
        mcp_call: Ask,
        name: str,
        arguments: dict[str, Any],
        said: str,
    ) -> None:
        api = serve_user(_Collection())
        result = mcp_call(name, **arguments)
        error = result.structured_content["error"]
        assert (result.is_error, error["code"]) == (True, "invalid_argument")
        assert said in error["message"]
        assert "s3cret" not in str(result)
        assert api.sends == []

    def test_a_ref_of_another_kind_fails_alone(
        self, serve_user: Serve, mcp_answer: Ask
    ) -> None:
        serve_user(_Account())
        wrong, found = mcp_answer("check_ownership", refs=["@a5", "@r2"])["results"]
        assert "release refs (@r...) or master refs" in wrong["error"]["message"]
        assert found["ownership"]["owned"] == 1


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("get_collection", {"style": "Industrial", "limit": 1, "max_requests": 5}),
        ("check_ownership", {"refs": ["@r847868", "@m3719"], "max_requests": 4}),
    ],
)
def test_the_guide_shows_the_answer_a_client_gets(
    serve_user: Serve,
    mcp_answer: Ask,
    name: str,
    arguments: dict[str, Any],
) -> None:
    guide = (REPO_ROOT / "docs" / "mcp.md").read_text(encoding="utf-8")
    block = re.search(r"```json\n(.*?)```", guide.split(f"#### {name}")[1], re.DOTALL)
    assert block is not None
    shown = json.loads(block[1])
    record = _Collection.record(5) | {"id": 847868}
    record["basic_information"] = {
        "id": 847868,
        "title": "The Downward Spiral",
        "year": 1994,
        "artists": [{"id": 3857, "name": "Nine Inch Nails", "join": ""}],
        "styles": ["Industrial"],
    }
    world = _Collection(odd={5: record})

    def respond(path: str, params: dict[str, str]) -> object:
        if path == f"{_USER}/collection/releases/847868":
            rows = [world.record(3)]
            return {"releases": rows, "pagination": {"page": 1, "pages": 1, "items": 1}}
        return world(path, params)

    serve_user(respond)
    answer = mcp_answer(name, **arguments)
    assert {key: answer[key] for key in shown} == shown


@pytest.mark.parametrize("name", ["get_collection", "check_ownership"])
def test_discovery_says_what_is_private_and_what_it_costs(name: str) -> None:
    tool = TOOLS[name].listing()
    assert tool.description is not None
    assert "personal data" in tool.description
    assert "100 records" in tool.description
    known = set(tool.input_schema["properties"])
    assert not {"username", "user", "token"} & known
