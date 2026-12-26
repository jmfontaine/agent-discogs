"""Tests for `searches.run_search()`, called by a caller that is no CLI command,
and against the CLI over the same responses. The `test_cli_search.py`,
`test_cli_added_since.py` and `test_cli_owned.py` modules cover what the CLI
makes of its results."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

import pytest
from click.testing import CliRunner
from discogs_sdk import RateLimitError

from agent_discogs.account import UserRequiredError
from agent_discogs.cli import cli
from agent_discogs.client import Invocation
from agent_discogs.errors import classify
from agent_discogs.pagination import ScanStop
from agent_discogs.refs import make_ref
from agent_discogs.searches import (
    AddedReleases,
    InvalidSearchError,
    Search,
    SearchFilters,
    SearchPage,
    run_search,
)
from tests.conftest import (
    _RECORDS,
    _USER,
    _Account,
    _AccountHarness,
    _AddedCatalogue,
    _Catalogue,
    _continuation,
    _empty_listing,
    _FakeAPI,
    _too_many,
    json_error,
    text_error,
)

_SEARCH = "/database/search"
_IDENTITY = "/oauth/identity"
_SINCE = date(2026, 9, 25)


def _page(search: Search) -> SearchPage:
    with Invocation() as invocation:
        found = run_search(invocation, search)
    assert isinstance(found, SearchPage)
    return found


def _added(since: date = _SINCE, **options: Any) -> AddedReleases:
    with Invocation() as invocation:
        found = run_search(
            invocation, Search(query="x", type="release", added_since=since, **options)
        )
    assert isinstance(found, AddedReleases)
    return found


def _cli(*args: str) -> dict[str, Any]:
    result = CliRunner().invoke(cli, ["search", *args, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


class TestPages:
    @pytest.mark.parametrize(
        ("search", "args"),
        [
            (Search(query="x"), ["x"]),
            (Search(query=" x ", type="master", limit=2), ["master", "x", "--limit=2"]),
            (Search(query="x", type="artist", page=2), ["artist", "x", "--page=2"]),
            (
                Search(filters=SearchFilters(title="T", year="1999", genre=" ")),
                ["--title=T", "--year=1999"],
            ),
            (
                Search(query="x", type="release", sort="date_added", desc=True),
                ["release", "x", "--sort=date_added", "--desc"],
            ),
            (
                Search(query="x", release_type="unofficial", page=3),
                ["x", "--release-type=unofficial", "--page=3"],
            ),
            (
                Search(
                    query="x",
                    release_type="unofficial",
                    filters=SearchFilters(format="LP"),
                ),
                ["x", "--release-type=unofficial", "--format=LP"],
            ),
            (
                Search(query="x", limit=2, max_requests=1, cursor="2:100"),
                ["x", "--limit=2", "--max-requests=1", "--after=2:100"],
            ),
        ],
    )
    def test_the_cli_sends_and_shows_the_same(
        self, monkeypatch: pytest.MonkeyPatch, search: Search, args: list[str]
    ) -> None:
        api = _FakeAPI(monkeypatch, _Catalogue())
        listing = _page(search).listing
        sent = list(api.sends)
        assert listing.items

        api = _FakeAPI(monkeypatch, _Catalogue())  # a cold cache again
        document = _cli(*args)
        assert api.sends == sent
        refs = [make_ref(row.type, row.id) for row in listing.items]
        assert [row["ref"] for row in document["results"]] == refs
        assert document["pagination"].get("next_cursor") == listing.next_cursor

    def test_filters_alone_reach_discogs_under_its_names(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        api = _FakeAPI(monkeypatch, _empty_listing)
        filters = SearchFilters(
            title="Blue", credit="Van Gelder", barcode="BLP-1577", label=" "
        )
        _page(
            Search(
                type="release", filters=filters, release_type="all", sort="date_added"
            )
        )
        assert api.sends == [
            (
                _SEARCH,
                {
                    "type": "release",
                    "barcode": "BLP-1577",
                    "release_title": "Blue",
                    "credit": "Van Gelder",
                    "sort": "date_added",
                    "sort_order": "asc",
                    "page": "1",
                    "per_page": "5",
                },
            )
        ]

    def test_a_capped_scan_continues_from_its_cursor(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Rows 98 and 99 of each 100 are official."""
        api = _FakeAPI(monkeypatch, _Catalogue())
        first = _page(Search(query="x", limit=3, max_requests=1)).listing
        assert [row.id for row in first.items] == [98, 99]
        assert first.stop == ScanStop("max_requests", max_requests=1)
        assert first.next_cursor == "2:100"

        rest = _page(Search(query="x", cursor=first.next_cursor)).listing
        assert [row.id for row in rest.items] == [198, 199, 298, 299]
        assert (rest.stop, rest.next_cursor) == (None, None)
        assert [params["page"] for _, params in api.sends] == ["1", "2", "3"]

    def test_the_text_view_sends_and_shows_the_same(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        api = _FakeAPI(monkeypatch, _Catalogue())
        listing = _page(Search(query="x", limit=3, max_requests=1)).listing
        sent = list(api.sends)

        api = _FakeAPI(monkeypatch, _Catalogue())  # a cold cache again
        argv = ["search", "x", "--limit=3", "--max-requests=1"]
        result = CliRunner().invoke(cli, argv)
        assert result.exit_code == 0, result.output
        assert api.sends == sent
        rows = [line for line in result.stdout.splitlines() if line.startswith("@")]
        assert [row.split()[0] for row in rows] == [
            f"@r{row.id}" for row in listing.items
        ]
        following = _continuation(result)
        assert following[following.index("--after") + 1] == listing.next_cursor


class TestMarks:
    @pytest.mark.parametrize(
        ("cap", "negative"), [(None, (0, False)), (7, (0, None)), (3, (None, None))]
    )
    def test_an_unchecked_release_is_not_a_negative_answer(
        self,
        monkeypatch: pytest.MonkeyPatch,
        cap: int | None,
        negative: tuple[int | None, bool | None],
    ) -> None:
        """Release 5 is on neither list. After the search and the username
        come three collection pages, then three wantlist pages."""
        _AccountHarness(monkeypatch, _Account())
        found = _page(Search(query="x", max_requests=cap, owned=True, wanted=True))
        assert found.ownership is not None
        assert found.wants is not None
        assert found.ownership.owned(2) == 1  # on the first page
        assert (found.ownership.owned(5), found.wants.wanted(5)) == negative
        capped = ScanStop("max_requests", max_requests=cap)
        owned, wanted = negative
        assert found.ownership.stop == (capped if owned is None else None)
        assert found.wants.stop == (capped if wanted is None else None)

    def test_the_collection_is_read_before_the_wantlist(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        api = _AccountHarness(monkeypatch, _Account()).api
        found = _page(Search(query="x", owned=True, wanted=True))
        assert found.ownership is not None
        assert found.wants is not None
        paths = [path for path, _ in api.sends]
        wants = f"{_USER}/wants"
        assert paths == [_SEARCH, _IDENTITY, *[_RECORDS] * 3, *[wants] * 3]

    def test_a_rate_limited_collection_leaves_the_wantlist_unread(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        account = _Account(throttle=("collection:2",))
        api = _AccountHarness(monkeypatch, account).api
        found = _page(Search(query="x", owned=True, wanted=True))
        assert found.ownership is not None
        assert found.wants is not None
        stop = ScanStop("rate_limited", retry_after=30)
        assert found.ownership.stop == found.wants.stop == stop
        assert found.wants.wanted(1) is None
        assert [path for path, _ in api.sends].count(f"{_USER}/wants") == 0

    def test_marks_not_asked_for_are_absent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _AccountHarness(monkeypatch, _Account())
        found = _page(Search(query="x"))
        assert (found.ownership, found.wants) == (None, None)

    def test_the_cli_reads_the_same_marks(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        api = _AccountHarness(monkeypatch, _Account()).api
        found = _page(Search(query="x", owned=True, wanted=True, max_requests=6))
        sent = list(api.sends)
        assert found.ownership is not None
        assert found.wants is not None
        assert found.wants.stop == ScanStop("max_requests", max_requests=6)

        api = _AccountHarness(monkeypatch, _Account()).api
        document = _cli("x", "--owned", "--wanted", "--max-requests=6")
        assert api.sends == sent
        ids = [row.id for row in found.listing.items]
        assert [(row["owned"], row["wanted"]) for row in document["results"]] == [
            (found.ownership.owned(i), found.wants.wanted(i)) for i in ids
        ]
        assert document["wantlist"] == found.wants.document()


class TestAddedSince:
    """Seven official releases since `_SINCE`, more than the default limit."""

    @pytest.mark.parametrize(
        ("options", "args", "shown"),
        [
            ({}, [], 7),
            ({"limit": 5}, ["--limit=5"], 5),  # the default, given explicitly
            ({"max_requests": 3}, ["--max-requests=3"], 2),
        ],
    )
    def test_the_cli_sends_and_shows_the_same(
        self,
        monkeypatch: pytest.MonkeyPatch,
        options: dict[str, Any],
        args: list[str],
        shown: int,
    ) -> None:
        api = _FakeAPI(monkeypatch, _AddedCatalogue())
        found = _added(**options)
        sent = list(api.sends)
        assert [release.id for release in found.releases] == list(range(shown))
        capped = "max_requests" in options
        assert found.complete is not capped
        assert found.total == (2 if capped else 7)
        assert (found.boundary is None) is capped

        api = _FakeAPI(monkeypatch, _AddedCatalogue())
        document = _cli("release", "x", "--added-since=2026-09-25", *args)
        assert api.sends == sent
        assert [row["ref"] for row in document["results"]] == [
            f"@r{release.id}" for release in found.releases
        ]
        assert (document["total"], document["complete"]) == (
            found.total,
            found.complete,
        )
        boundary = document.get("boundary", {}).get("ref")
        assert boundary == (f"@r{found.boundary.id}" if found.boundary else None)

    def test_the_release_type_and_limit_leave_the_boundary(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        unofficial = frozenset({2, 7})
        _FakeAPI(monkeypatch, _AddedCatalogue(unofficial=unofficial))
        found = _added(limit=3)
        assert [release.id for release in found.releases] == [0, 1, 3]
        assert (found.total, found.complete) == (6, True)
        assert found.boundary is not None
        assert found.boundary.id == 7

    @pytest.mark.parametrize(
        ("options", "sent", "ids"),
        [
            ({"release_type": "all"}, None, [0, 1, 2, 3, 4, 5, 6]),
            # Discogs filters these, so the formats are not checked again.
            (
                {"release_type": "unofficial"},
                "Unofficial Release",
                [0, 1, 2, 3, 4, 5, 6],
            ),
            (
                {"release_type": "unofficial", "filters": SearchFilters(format="CD")},
                "CD",
                [2],
            ),
        ],
    )
    def test_each_release_type(
        self,
        monkeypatch: pytest.MonkeyPatch,
        options: dict[str, Any],
        sent: str | None,
        ids: list[int],
    ) -> None:
        api = _FakeAPI(monkeypatch, _AddedCatalogue(unofficial=frozenset({2})))
        assert [release.id for release in _added(**options).releases] == ids
        assert api.sends[0][1].get("format") == sent

    @pytest.mark.parametrize(
        ("since", "last"),
        [
            (date(2026, 9, 25), 6),
            (datetime(2026, 9, 25, 19, tzinfo=UTC), 6),
            (datetime(2026, 9, 25, 19, 1, tzinfo=UTC), 5),
        ],
    )
    def test_an_aware_datetime_is_an_exact_cutoff(
        self, monkeypatch: pytest.MonkeyPatch, since: date, last: int
    ) -> None:
        """Release 6 was added on 2026-09-25 at 19:00 UTC."""
        _FakeAPI(monkeypatch, _AddedCatalogue())
        found = _added(since)
        assert [release.id for release in found.releases] == list(range(last + 1))
        assert found.boundary is not None
        assert found.boundary.id == last + 1

    def test_a_naive_datetime_is_rejected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        api = _FakeAPI(monkeypatch, _AddedCatalogue())
        # The message is the SDK's own.
        with pytest.raises(ValueError):  # noqa: PT011
            _added(datetime(2026, 9, 25))  # noqa: DTZ001  # naive on purpose
        assert api.sends == []

    def test_an_enclosing_budget_leaves_the_window_incomplete(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        api = _FakeAPI(monkeypatch, _AddedCatalogue())
        search = Search(query="x", type="release", added_since=_SINCE)
        with Invocation() as invocation, invocation.client().request_budget(3):
            found = run_search(invocation, search)
        assert isinstance(found, AddedReleases)
        assert [release.id for release in found.releases] == [0, 1]
        assert (found.complete, found.boundary) == (False, None)
        assert len(api.sends) == 3

    def test_a_failure_before_the_boundary_is_raised(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The CLI fails after the same requests, and shows none of the
        releases found before."""
        catalogue = _AddedCatalogue()

        def _respond(path: str, params: dict[str, str]) -> object:
            return _too_many() if path == "/releases/3" else catalogue(path, params)

        api = _FakeAPI(monkeypatch, _respond)
        with pytest.raises(RateLimitError):
            _added()
        sent = list(api.sends)
        assert [path for path, _ in sent] == [
            _SEARCH,
            *(f"/releases/{i}" for i in range(4)),
        ]

        argv = ["search", "release", "x", "--added-since=2026-09-25"]
        api = _FakeAPI(monkeypatch, _respond)  # a cold cache again
        error = text_error(CliRunner().invoke(cli, argv))
        assert error.startswith("✗ Rate limit exceeded.\n")
        assert "Retry in 30s." in error
        assert api.sends == sent

        api = _FakeAPI(monkeypatch, _respond)
        failure = json_error(CliRunner().invoke(cli, [*argv, "--json"]))
        assert (failure["code"], failure["retry_after"]) == ("rate_limited", 30)
        assert api.sends == sent


class TestRejected:
    @pytest.mark.parametrize(
        ("search", "problem", "inputs"),
        [
            (Search(), "no_terms", ("query", "filters")),
            (
                Search(query=" ", filters=SearchFilters(year=" ")),
                "no_terms",
                ("query", "filters"),
            ),
            (
                Search(type="label", filters=SearchFilters(track="x", credit="x")),
                "filter_type",
                ("credit",),
            ),
            (
                Search(type="release", filters=SearchFilters(anv="x")),
                "filter_type",
                ("anv",),
            ),
            (
                Search(query="x", added_since=_SINCE),
                "added_since_type",
                ("added_since", "type"),
            ),
            (
                Search(
                    query="x", type="release", added_since=_SINCE, page=1, cursor="1:0"
                ),
                "added_since_order",
                ("page", "cursor"),
            ),
            (Search(query="x", desc=True), "desc_without_sort", ("desc",)),
            (Search(query="x", sort="date_added"), "sort_type", ("sort", "type")),
            (Search(query="x", page=1), "page_of_scan", ("page", "release_type")),
            (
                Search(
                    query="x",
                    release_type="unofficial",
                    filters=SearchFilters(format="LP"),
                    page=1,
                ),
                "page_of_scan",
                ("page", "release_type", "format"),
            ),
            (
                Search(query="x", release_type="unofficial", cursor="1:0"),
                "cursor_without_scan",
                ("cursor",),
            ),
            (
                Search(query="x", type="release", added_since=_SINCE, wanted=True),
                "marks_by_date",
                ("wanted",),
            ),
            (Search(query="x", type="master", owned=True), "marks_type", ("owned",)),
            (
                Search(query="x", release_type="all", max_requests=1),
                "nothing_to_cap",
                ("max_requests",),
            ),
        ],
    )
    def test_combinations(
        self,
        monkeypatch: pytest.MonkeyPatch,
        search: Search,
        problem: str,
        inputs: tuple[str, ...],
    ) -> None:
        """Before any request, naming the fields at fault and no flag."""
        api = _FakeAPI(monkeypatch, _empty_listing)
        with Invocation() as invocation:
            with pytest.raises(InvalidSearchError) as caught:
                run_search(invocation, search)
            failure = classify(invocation, caught.value)
        assert (caught.value.problem, caught.value.inputs) == (problem, inputs)
        assert failure.code == "invalid_argument"
        assert "--" not in failure.detail
        assert api.sends == []

    @pytest.mark.parametrize(
        "search",
        [
            Search(query="x", limit=0),
            Search(query="x", type="artist", page=0),
            Search(query="x", max_requests=0),
            Search(query="x", cursor="nope"),
        ],
    )
    def test_values_out_of_range(
        self, monkeypatch: pytest.MonkeyPatch, search: Search
    ) -> None:
        api = _FakeAPI(monkeypatch, _empty_listing)
        with (
            Invocation() as invocation,
            pytest.raises(ValueError, match=r"must be|Inv"),
        ):
            run_search(invocation, search)
        assert api.sends == []

    @pytest.mark.parametrize(
        ("search", "feature"),
        [
            (Search(query="x", owned=True, wanted=True), "ownership_marks"),
            (Search(query="x", wanted=True), "wanted_marks"),
        ],
    )
    def test_marks_without_a_user(
        self, monkeypatch: pytest.MonkeyPatch, search: Search, feature: str
    ) -> None:
        api = _FakeAPI(monkeypatch, _empty_listing)
        with Invocation() as invocation, pytest.raises(UserRequiredError) as caught:
            run_search(invocation, search)
        assert caught.value.feature == feature
        assert api.sends == []

    def test_a_failed_search_is_raised(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _respond(_path: str, _params: dict[str, str]) -> object:
            return _too_many()

        _FakeAPI(monkeypatch, _respond)
        with pytest.raises(RateLimitError):
            _page(Search(query="x"))
