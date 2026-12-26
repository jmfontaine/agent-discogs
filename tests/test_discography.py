"""Tests for the listings of an artist, a label and a master read by a caller
that is no CLI command (`discography`), and for the CLI showing the same rows
for the same requests."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner
from discogs_sdk import NotFoundError

from agent_discogs.account import UserRequiredError
from agent_discogs.batch import Answer, Outcome, run_batch
from agent_discogs.cli import cli
from agent_discogs.client import Invocation
from agent_discogs.collection import stat_copies, stat_wanted
from agent_discogs.discography import (
    ReleaseListing,
    VersionListing,
    read_releases,
    read_versions,
)
from agent_discogs.pagination import PageResult
from agent_discogs.refs import Target, resolve
from tests.conftest import _FakeAPI, _paths, json_error, text_error

_ARTIST = "/artists/1"
_ARTIST_ROWS = "/artists/1/releases"
_LABEL_ROWS = "/labels/1/releases"
_MASTER = "/masters/1"
_VERSIONS = "/masters/1/versions"
_ROWS = 150  # two pages of a scan


class _World:
    """Artist, label and master 1, each with 150 rows. Every tenth row passes
    the filters: role `Remix`, year 1999, not unofficial. Release 2 is of
    master 1, release 3 of none. `failing` maps a path to its status."""

    def __init__(self) -> None:
        self.failing: dict[str, int] = {}

    def _row(self, key: str, number: int) -> dict[str, Any]:
        passes = number % 10 == 0
        row = {
            "id": number,
            "title": f"Row {number}",
            "type": "release",
            "stats": {"user": {"in_collection": number % 3, "in_wantlist": 1}},
        }
        if key == "versions":
            return row | {"format": "LP" if passes else "LP, Unofficial Release"}
        role = "Remix, Producer" if passes else "Main"
        return row | {"role": role, "year": 1999 if passes else 1985}

    def __call__(self, path: str, params: dict[str, str]) -> object:
        if path in self.failing:
            return httpx2.Response(self.failing[path], json={"message": "no"})
        if path.startswith("/marketplace/stats/"):
            return {"num_for_sale": 3, "lowest_price": None}
        key = path.rsplit("/", 1)[-1]
        if key not in ("releases", "versions"):
            master = {"/releases/2": 1}.get(path)
            # The release's own title is not its master's.
            title = "It's Work" if path == _MASTER else "Work (Live)"
            entity = {"id": 1, "name": "Ann", "title": title}
            return entity | {"master_id": master}
        page, per = int(params["page"]), int(params["per_page"])
        rows = range(1, _ROWS + 1)[(page - 1) * per : page * per]
        pages = {"page": page, "pages": -(-_ROWS // per), "items": _ROWS}
        return {
            "pagination": pages | {"per_page": per},
            key: [self._row(key, number) for number in rows],
        }


@pytest.fixture
def world() -> _World:
    return _World()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, world: _World) -> _FakeAPI:
    monkeypatch.setenv("DISCOGS_TOKEN", "fake")
    return _FakeAPI(monkeypatch, world)


def _releases(ref: str, **asked: Any) -> ReleaseListing:
    with Invocation(cache_scope="no_cache") as invocation:
        return read_releases(invocation, resolve(ref, "releases"), **asked)


def _versions(ref: str, **asked: Any) -> VersionListing:
    with Invocation(cache_scope="no_cache") as invocation:
        return read_versions(invocation, resolve(ref, "versions"), **asked)


def _ids(page: PageResult) -> list[int]:
    return [row.id for row in page.items]


def _cli_json(api: _FakeAPI, *argv: str) -> tuple[dict[str, Any], list[Any]]:
    """The document `--fresh get ... --json` prints, and what it sent."""
    api.sends.clear()
    result = CliRunner().invoke(cli, ["--fresh", "get", *argv, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout), list(api.sends)


class TestTheCliShowsWhatTheOperationReads:
    @pytest.mark.parametrize(
        ("read", "ref", "asked", "argv"),
        [
            (_releases, "@a1", {"role": "remix"}, ["--role", "remix"]),
            (
                _releases,
                "@a1",
                {"role": "remix", "sort": "year", "desc": True},
                ["--role", "remix", "--sort", "year", "--desc"],
            ),
            (_releases, "@a1", {"page": 2}, ["--page", "2"]),
            (_releases, "@l1", {"year": "1999"}, ["--year", "1999"]),
            (_releases, "@l1", {}, []),
            (
                _versions,
                "@m1",
                {"release_type": "official"},
                ["--release-type", "official"],
            ),
            (
                _versions,
                "@m1",
                {"release_type": "unofficial", "country": "US"},
                ["--release-type", "unofficial", "--country", "US"],
            ),
            (
                _versions,
                "@r2",
                {"format": "LP", "label": "Tone", "year": "1999", "sort": "released"},
                [
                    "--format",
                    "LP",
                    "--label",
                    "Tone",
                    "--year",
                    "1999",
                    "--sort",
                    "released",
                ],
            ),
        ],
    )
    def test_same_rows_cursor_and_requests(
        self,
        api: _FakeAPI,
        read: Callable[..., ReleaseListing | VersionListing],
        ref: str,
        asked: dict[str, Any],
        argv: list[str],
    ) -> None:
        listing = read(ref, limit=12, **asked)
        sent = list(api.sends)
        noun = "releases" if isinstance(listing, ReleaseListing) else "versions"
        document, cli_sent = _cli_json(api, noun, ref, "--limit", "12", *argv)

        rows = [int(row["ref"][2:]) for row in document["results"]]
        assert _ids(listing.page) == rows
        assert len(rows) == 12
        assert document["pagination"].get("next_cursor") == listing.page.next_cursor
        assert listing.page.has_next is True
        assert cli_sent == sent

    @pytest.mark.usefixtures("api")
    def test_a_cursor_goes_on_where_the_scan_stopped(self) -> None:
        first = _releases("@l1", year="1999", limit=12)
        rest = _releases("@l1", year="1999", limit=12, after=first.page.next_cursor)
        assert _ids(first.page) + _ids(rest.page) == list(range(10, 151, 10))
        assert rest.page.has_next is False


class TestTheHeading:
    """Reading the name or the title is one more request, for who shows it."""

    @pytest.mark.parametrize("asked", [{}, {"role": "remix"}])
    def test_an_artists_name_goes_before_the_rows(
        self, api: _FakeAPI, asked: dict[str, Any]
    ) -> None:
        assert _releases("@a1", **asked).name is None
        assert set(_paths(api.sends)) == {_ARTIST_ROWS}
        api.sends.clear()
        assert _releases("@a1", name=True, **asked).name == "Ann"
        assert _paths(api.sends)[:2] == [_ARTIST, _ARTIST_ROWS]

    @pytest.mark.parametrize("cached", [True, False])
    def test_a_cap_of_one_pays_for_the_name_or_the_rows(
        self, api: _FakeAPI, *, cached: bool
    ) -> None:
        target = resolve("@l1", "releases")
        with Invocation() as invocation:
            assert invocation.client().labels.get(1).name == "Ann"
        api.sends.clear()
        with (
            Invocation(cache_scope=None if cached else "no_cache") as invocation,
            invocation.client().request_budget(1),
        ):
            listing = read_releases(
                invocation, target, year="1999", limit=12, name=True
            )
        assert listing.name == "Ann"
        assert listing.stop is not None
        assert listing.stop.reason == "max_requests"
        # Stopped where the scan would start again, or past the page it read.
        assert listing.page.next_cursor == ("2:100" if cached else "1:0")
        assert _paths(api.sends) == [_LABEL_ROWS if cached else "/labels/1"]

    @pytest.mark.parametrize(
        ("asked", "sent"),
        [
            ({}, [_VERSIONS, _MASTER]),
            ({"capped": True}, [_MASTER, _VERSIONS]),
            ({"release_type": "official"}, [_MASTER, _VERSIONS]),
            ({"market": True}, [_MASTER, _VERSIONS, "/marketplace/stats/1"]),
        ],
    )
    def test_a_masters_title_goes_first_only_where_a_later_read_could_lose_it(
        self, api: _FakeAPI, asked: dict[str, Any], sent: list[str]
    ) -> None:
        assert _versions("@m1", limit=1, title=True, **asked).title == "It's Work"
        assert _paths(api.sends) == sent
        api.sends.clear()
        assert _versions("@m1", limit=1, **asked).title is None
        assert _paths(api.sends) == [path for path in sent if path != _MASTER]

    def test_the_cli_text_pays_for_it_in_the_same_order(self, api: _FakeAPI) -> None:
        for argv, sent in (
            ([], [_VERSIONS, _MASTER]),
            (["--release-type", "official"], [_MASTER, _VERSIONS]),
        ):
            command = ["--fresh", "get", "versions", "@m1", *argv]
            api.sends.clear()
            result = CliRunner().invoke(cli, command)
            assert result.exit_code == 0, result.output
            assert "It's Work" in result.stdout
            assert _paths(api.sends) == sent
            _, json_sent = _cli_json(api, "versions", "@m1", *argv)
            assert _paths(json_sent) == [_VERSIONS]

    def test_a_listing_that_fails_costs_its_one_request(
        self, api: _FakeAPI, world: _World
    ) -> None:
        world.failing[_VERSIONS] = 404
        with pytest.raises(NotFoundError):
            _versions("@m1", title=True)
        assert _paths(api.sends) == [_VERSIONS]

    def test_a_releases_own_title_is_free(self, api: _FakeAPI) -> None:
        listing = _versions("@r2", title=True)
        assert (listing.master_id, listing.title) == (1, "Work (Live)")
        assert _paths(api.sends) == ["/releases/2", _VERSIONS]


class TestReleaseWithoutMaster:
    def test_fails_its_ref_alone(self, api: _FakeAPI) -> None:
        def read(target: Target) -> Answer[VersionListing]:
            return Answer(read_versions(invocation, target))

        with Invocation() as invocation:
            inputs = [(1, "@r3"), (2, "@m1")]
            found: list[Outcome[VersionListing]] = list(
                run_batch(invocation, "versions", inputs, read)
            )
        assert [outcome.kind for outcome in found] == ["error", "result"]
        failure = found[0].failure
        assert failure is not None
        assert (failure.code, failure.reason) == ("invalid_argument", "no_master")
        assert failure.title == "Work (Live)"
        assert "agent-discogs" not in failure.detail
        assert _paths(api.sends) == ["/releases/3", _VERSIONS]

    def test_the_cli_adds_the_search_to_run(self, api: _FakeAPI) -> None:
        result = CliRunner().invoke(cli, ["get", "versions", "@r3"])
        assert text_error(result).startswith(
            "✗ @r3 is a release with no master. This release isn't linked to a "
            "master release. Try searching for the master directly: agent-discogs "
            "search -- master 'Work (Live)'\n"
        )
        assert _paths(api.sends) == ["/releases/3"]


class TestRejectedBeforeAnyRequest:
    @pytest.mark.parametrize(
        ("read", "ref", "asked", "message"),
        [
            (_releases, "@a1", {"year": "1999"}, "an artist's releases have no year"),
            (_releases, "@l1", {"role": "Main"}, "a label's catalogue has no role"),
            (_releases, "@l1", {"sort": "year"}, "a label's catalogue has no role"),
            (_releases, "@l1", {"desc": True}, "a label's catalogue has no role"),
            (_releases, "@a1", {"role": " "}, "the role to filter by is blank"),
            (_releases, "@a1", {"sort": "price"}, "unknown sort key 'price'"),
            (_releases, "@a1", {"desc": True}, "needs a sort key"),
            (_releases, "@a1", {"role": "Main", "page": 2}, "from a cursor, not by"),
            (_releases, "@a1", {"after": "1:100"}, "this one goes by page"),
            (_releases, "@a1", {"limit": 0}, "must be between 1 and 100"),
            (_releases, "@l1", {"year": "1999", "after": "x"}, "Invalid --after"),
            (_versions, "@m1", {"release_type": "odd"}, "unknown release type 'odd'"),
            (_versions, "@m1", {"currency": "EUR"}, "ask for them too"),
            (_versions, "@m1", {"market": True, "currency": "XXX"}, "unknown currency"),
            (_versions, "@m1", {"country": ""}, "the country to filter by is blank"),
        ],
    )
    def test_a_listing_discogs_does_not_have(
        self,
        api: _FakeAPI,
        read: Callable[..., object],
        ref: str,
        asked: dict[str, Any],
        message: str,
    ) -> None:
        with pytest.raises(ValueError, match=message):
            read(ref, **asked)
        assert api.sends == []

    @pytest.mark.parametrize("marks", [{"owned": True}, {"wanted": True}])
    def test_marks_without_a_user(
        self, api: _FakeAPI, monkeypatch: pytest.MonkeyPatch, marks: dict[str, bool]
    ) -> None:
        monkeypatch.delenv("DISCOGS_TOKEN")
        for read, ref in ((_releases, "@a1"), (_versions, "@m1")):
            with pytest.raises(UserRequiredError):
                read(ref, **marks)
        assert api.sends == []

    def test_a_target_resolved_for_another_lookup(self, api: _FakeAPI) -> None:
        with (
            Invocation() as invocation,
            pytest.raises(ValueError, match="which versions does not take"),
        ):
            read_versions(invocation, resolve("@a1", "artist"))
        assert api.sends == []

    def test_an_artist_and_a_year_on_the_command_line(self, api: _FakeAPI) -> None:
        argv = ["get", "releases", "@a1", "--year", "1999", "--json"]
        error = json_error(CliRunner().invoke(cli, argv))
        assert error["code"] == "invalid_argument"
        assert "--sort year" in error["message"]
        assert api.sends == []


def test_marks_come_from_the_rows_alone(api: _FakeAPI) -> None:
    """Neither the user's collection nor their wantlist is read."""
    for page in (
        _releases("@a1", limit=3, owned=True, wanted=True).page,
        _versions("@m1", limit=3, owned=True, wanted=True).page,
    ):
        assert [stat_copies(row) for row in page.items] == [1, 2, 0]
        assert [stat_wanted(row) for row in page.items] == [True] * 3
    assert _paths(api.sends) == [_ARTIST_ROWS, _VERSIONS]


class TestMarket:
    def test_a_cap_leaves_the_rest_unread(self, api: _FakeAPI) -> None:
        with (
            Invocation(cache_scope="no_cache") as invocation,
            invocation.client().request_budget(3),
        ):
            target = resolve("@m1", "versions")
            listing = read_versions(invocation, target, limit=5, market=True)
        assert len(listing.page.items) == 5
        assert listing.page.stop is None
        assert listing.market is not None
        assert list(listing.market.markets) == [1, 2]
        assert listing.stop is listing.market.stop
        assert listing.stop is not None
        assert listing.stop.reason == "max_requests"
        assert listing.misses == {}

        document, _ = _cli_json(
            api, "versions", "@m1", "--market", "--max-requests", "3"
        )
        assert [bool(row["market"]) for row in document["results"]] == (
            [True, True, False, False, False]
        )
        assert document["market_read"]["stop_reason"] == "max_requests"

    def test_a_429_of_the_scan_stops_both(self, api: _FakeAPI, world: _World) -> None:
        """The page keeps its own reason, and no row is looked up after it."""

        def respond(path: str, params: dict[str, str]) -> object:
            if params.get("page") == "2":
                return httpx2.Response(429, json={"message": "slow down"})
            return world(path, params)

        api._respond = respond
        listing = _versions("@m1", limit=12, release_type="official", market=True)
        assert _ids(listing.page) == list(range(10, 101, 10))
        assert listing.stop is listing.page.stop
        assert listing.stop is not None
        assert listing.stop.reason == "rate_limited"
        assert _paths(api.sends) == [_VERSIONS, _VERSIONS]

    def test_a_row_not_cached_fails_alone(self, api: _FakeAPI) -> None:
        target = resolve("@m1", "versions")
        with Invocation() as invocation:
            read_versions(invocation, target, limit=3)
            for release in (1, 3):
                stats = invocation.client().releases.get(release).marketplace_stats
                assert stats.get().num_for_sale == 3
        api.sends.clear()
        with Invocation(cache_scope="cache_only") as invocation:
            listing = read_versions(invocation, target, limit=3, market=True)
        assert listing.market is not None
        assert list(listing.market.markets) == [1, 3]
        assert listing.stop is None
        assert {rid: miss.code for rid, miss in listing.misses.items()} == {
            2: "cache_miss"
        }
        entity = listing.misses[2].entity
        assert entity is not None
        assert entity.ref == "@r2"

        argv = ["--cached", "get", "versions", "@m1", "--market", "--limit", "3"]
        result = CliRunner().invoke(cli, [*argv, "--json"])
        assert result.exit_code == 1
        rows = json.loads(result.stdout)["results"]
        assert [sorted({"market", "error"} & set(row)) for row in rows] == [
            ["market"],
            ["error"],
            ["market"],
        ]
        assert api.sends == []
