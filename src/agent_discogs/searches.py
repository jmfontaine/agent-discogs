"""Searching Discogs, for the CLI or any other caller.

A `Search` says what to look for and what to read with it; `run_search()`
checks it, sends its requests and returns a `SearchPage`, or an
`AddedReleases` for a search by date. A combination Discogs cannot answer
raises `InvalidSearchError` before any request, naming the `Search` fields at
fault: how a caller spells them is its own."""

from __future__ import annotations

import functools
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Any, Literal

from discogs_sdk.helpers import releases_added_since

from agent_discogs.account import UserFeature, require_user
from agent_discogs.collection import is_unofficial, ownership_of
from agent_discogs.config import UNOFFICIAL
from agent_discogs.inventory import wants_of
from agent_discogs.pagination import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    fetch_filtered_page,
    fetch_page,
    max_requests_error,
    paging_error,
    parse_cursor,
    sort_params,
)

if TYPE_CHECKING:
    from datetime import date

    from discogs_sdk import SearchResult
    from discogs_sdk.helpers import ReleaseBoundary

    from agent_discogs.client import Invocation
    from agent_discogs.collection import Ownership
    from agent_discogs.inventory import Wants
    from agent_discogs.pagination import PageResult

SearchType = Literal["artist", "label", "master", "release"]
SEARCH_TYPES: tuple[SearchType, ...] = ("artist", "label", "master", "release")
ReleaseType = Literal["official", "unofficial", "all"]

# The filters whose Discogs parameter has another name.
_REQUEST_NAMES = {"title": "release_title"}

# The types a filter cannot match on: Discogs answers such a search with an
# empty page and no error.
_UNMATCHED_TYPES: dict[str, tuple[SearchType, ...]] = {
    "credit": ("artist", "label"),
    "track": ("artist", "label"),
    "anv": ("release", "master", "label"),
}


@dataclass(frozen=True, kw_only=True)
class SearchFilters:
    """What a search matches besides its query. A blank value counts as none.
    The fields are in the order a view lists them."""

    year: str | None = None
    genre: str | None = None
    style: str | None = None
    country: str | None = None
    format: str | None = None
    catno: str | None = None
    barcode: str | None = None
    artist: str | None = None
    label: str | None = None
    title: str | None = None
    credit: str | None = None
    track: str | None = None
    anv: str | None = None

    def given(self) -> dict[str, str]:
        """The filters that constrain something, by field name."""
        values = {field.name: getattr(self, field.name) for field in fields(self)}
        return {
            name: value for name, value in values.items() if value and value.strip()
        }


@dataclass(frozen=True, kw_only=True)
class Search:
    """One search: a query, filters or both, of one `type` or of every type.

    `release_type` applies to release and master results only. Discogs filters
    the unofficial ones itself, except next to a `format` filter; every other
    release filter is a client-side scan, which continues from `cursor`, where
    a search Discogs pages continues with `page`.

    With `added_since`, a release search returns every release added since
    then, newest first. A `date` means midnight UTC, an aware `datetime` that
    exact instant, and a naive one raises `ValueError` before any request. The
    search orders its results itself and has no pages.

    `limit` is the rows of a page, `DEFAULT_LIMIT` when None. By date it cuts
    the releases returned, not the requests, and None returns them all.
    `max_requests` caps the sends of the whole invocation. `owned` and
    `wanted` read the user's collection and wantlist to mark release rows.
    """

    query: str = ""
    type: SearchType | None = None
    filters: SearchFilters = SearchFilters()
    release_type: ReleaseType = "official"
    sort: Literal["date_added"] | None = None
    desc: bool = False
    added_since: date | None = None
    limit: int | None = None
    page: int | None = None
    cursor: str | None = None
    max_requests: int | None = None
    owned: bool = False
    wanted: bool = False

    @property
    def finds_releases(self) -> bool:
        """Whether `release_type` applies. Artist and label results have no
        format, so filtering them would scan the whole listing for nothing."""
        return self.type in (None, "release", "master")


SearchProblem = Literal[
    "no_terms",
    "filter_type",
    "added_since_type",
    "added_since_order",
    "desc_without_sort",
    "sort_type",
    "page_of_scan",
    "cursor_without_scan",
    "marks_by_date",
    "marks_type",
    "nothing_to_cap",
]

_PROBLEMS: dict[SearchProblem, str] = {
    "no_terms": "a search needs a query or a filter",
    "filter_type": "the filter matches nothing on this search type",
    "added_since_type": "only a release search can be limited by date",
    "added_since_order": "a search by date orders its results and has no pages",
    "desc_without_sort": "a descending order needs a sort",
    "sort_type": "only a release search can be sorted",
    "page_of_scan": "a client-side scan continues from a cursor, not a page",
    "cursor_without_scan": "Discogs pages this search, so it has no cursor",
    "marks_by_date": "a search by date cannot mark its releases",
    "marks_type": "this search type has no release row to mark",
    "nothing_to_cap": "this search sends one request, so there is nothing to cap",
}


class InvalidSearchError(ValueError):
    """A `Search` whose fields do not go together. `problem` says why, and
    `inputs` names the fields at fault, those of its `filters` included."""

    def __init__(self, problem: SearchProblem, *inputs: str) -> None:
        super().__init__(f"{_PROBLEMS[problem]} ({', '.join(inputs)})")
        self.problem = problem
        self.inputs = inputs


@dataclass(frozen=True)
class SearchPage:
    """A page of results, which says where it stopped and how to go on, and
    what marks its release rows.

    `ownership` and `wants` are None when they were not asked for or the page
    has no release row. Each may be a partial read: `ownership.owned(id)` and
    `wants.wanted(id)` answer None for a release it left undecided, never 0 or
    False, and its `stop` says why it ended."""

    listing: PageResult
    ownership: Ownership | None = None
    wants: Wants | None = None


@dataclass(frozen=True)
class AddedReleases:
    """The looked-up releases of a search by date, newest first.

    `total` counts them before `limit` cut `releases`. `complete` is False
    when `max_requests`, or a `request_budget()` of the client opened around
    the search, stopped the scan. `boundary` is the first release before the
    date among the results Discogs sent, which ended the scan: neither a
    release type filtered here nor the limit applies to it, and a scan that
    ran out of results or was stopped has none."""

    releases: list[Any]
    total: int
    complete: bool
    boundary: ReleaseBoundary | None


def _server_unofficial(search: Search) -> bool:
    """Whether Discogs filters the unofficial releases, with an exact total.
    Not next to a `format` filter: a repeated `format` is ignored and a
    combined value matches loosely."""
    return (
        search.finds_releases
        and search.release_type == "unofficial"
        and "format" not in search.filters.given()
    )


def _local_type(search: Search) -> ReleaseType | None:
    """The release type left to filter here, or None. Discogs has no filter
    for official releases."""
    if (
        not search.finds_releases
        or search.release_type == "all"
        or _server_unofficial(search)
    ):
        return None
    return search.release_type


def _request(search: Search) -> dict[str, str]:
    """The search parameters under the names Discogs takes, without the page."""
    query = search.query.strip()
    request: dict[str, str] = {"q": query} if query else {}
    if search.type:
        request["type"] = search.type
    for name, value in search.filters.given().items():
        request[_REQUEST_NAMES.get(name, name)] = value
    request.update(sort_params(search.sort, search.desc))
    if _server_unofficial(search):
        request["format"] = UNOFFICIAL
    return request


def check_terms(search: Search) -> None:
    """Raise unless `search` asks for something Discogs can look for, in an
    order it has: the checks `run_search()` makes first. An
    `InvalidSearchError`, or a plain `ValueError` for a number out of range."""
    filters = search.filters.given()
    if not (search.query.strip() or filters):
        raise InvalidSearchError("no_terms", "query", "filters")
    for name, unmatched in _UNMATCHED_TYPES.items():
        if name in filters and search.type in unmatched:
            raise InvalidSearchError("filter_type", name)
    limit = DEFAULT_LIMIT if search.limit is None else search.limit
    if bad_paging := paging_error(limit, search.page):
        raise ValueError(bad_paging)
    if search.added_since is not None:
        if search.type != "release":
            raise InvalidSearchError("added_since_type", "added_since", "type")
        given = (
            ("sort", search.sort is not None),
            ("desc", search.desc),
            ("page", search.page is not None),
            ("cursor", search.cursor is not None),
        )
        if clashing := [name for name, present in given if present]:
            raise InvalidSearchError("added_since_order", *clashing)
    if search.desc and not search.sort:
        raise InvalidSearchError("desc_without_sort", "desc")
    if search.sort and search.type != "release":
        raise InvalidSearchError("sort_type", "sort", "type")


def takes_cap(search: Search) -> bool:
    """Whether something in `search` can stop at `max_requests`: a scan, or the reads
    for the marks. A page that Discogs filters is one request, with nothing to cap."""
    return (
        _local_type(search) is not None
        or search.added_since is not None
        or search.owned
        or search.wanted
    )


def _check_reads(search: Search) -> None:
    """Raise unless the pages, marks and cap of `search` fit how it is read."""
    scans = _local_type(search) is not None
    if scans and search.page is not None:
        # Without the format filter, Discogs would page the unofficial ones.
        by_format = ("format",) if search.release_type == "unofficial" else ()
        raise InvalidSearchError("page_of_scan", "page", "release_type", *by_format)
    if not scans and search.cursor is not None:
        raise InvalidSearchError("cursor_without_scan", "cursor")
    marks = [name for name in ("owned", "wanted") if getattr(search, name)]
    for mark in marks:
        if search.added_since is not None:
            raise InvalidSearchError("marks_by_date", mark)
        if search.type not in (None, "release"):
            raise InvalidSearchError("marks_type", mark)
    if search.max_requests is not None and not takes_cap(search):
        raise InvalidSearchError("nothing_to_cap", "max_requests")
    if bad_cap := max_requests_error(search.max_requests):
        raise ValueError(bad_cap)
    parse_cursor(search.cursor)


def check_search(search: Search) -> None:
    """Raise what `run_search()` raises for a `search` it cannot send, without an
    invocation: `check_terms()`, then how it is read."""
    check_terms(search)
    _check_reads(search)


def run_search(invocation: Invocation, search: Search) -> SearchPage | AddedReleases:
    """The page `search` asks for, or an `AddedReleases` when it has a date.

    Nothing is sent for a `search` that fails its checks (`check_search()`) or
    that marks rows without a user behind the credentials
    (`UserRequiredError`). A failed request is raised, except where a scan or a
    read for the marks can stop with what it has.
    """
    check_search(search)
    features: tuple[tuple[UserFeature, bool], ...] = (
        ("ownership_marks", search.owned),
        ("wanted_marks", search.wanted),
    )
    for feature, asked in features:
        if asked:
            require_user(invocation, feature)
    if search.added_since is not None:
        return _read_added(invocation, search, search.added_since)
    return _read_page(invocation, search)


def _read_page(invocation: Invocation, search: Search) -> SearchPage:
    """The page, then the collection, then the wantlist: each read is told
    how the ones before it stopped."""
    limit = DEFAULT_LIMIT if search.limit is None else search.limit
    cap = search.max_requests
    listing = functools.partial(invocation.client().search, **_request(search))
    local_type = _local_type(search)
    if local_type is None:
        result = fetch_page(listing, page=search.page or 1, per_page=limit)
    else:
        unofficial = local_type == "unofficial"
        result = fetch_filtered_page(
            invocation.trace,
            listing,
            limit=limit,
            keep=lambda item: _is_unofficial_result(item) == unofficial,
            cursor=search.cursor,
            max_requests=cap,
        )
    ownership = (
        ownership_of(invocation, result, max_requests=cap) if search.owned else None
    )
    earlier = (result.stop, ownership.stop if ownership else None)
    wants = (
        wants_of(invocation, result, earlier=earlier, max_requests=cap)
        if search.wanted
        else None
    )
    return SearchPage(result, ownership, wants)


def _is_unofficial_result(item: SearchResult) -> bool:
    """`collection.is_unofficial()` for a search row, whose `format` is one
    list of names and descriptions."""
    return UNOFFICIAL in (item.format or [])


def _read_added(invocation: Invocation, search: Search, since: date) -> AddedReleases:
    """The SDK's `releases_added_since()` walks the date-sorted search and
    looks up each release, so every one has its `date_added`. A release type
    Discogs did not filter is read off the looked-up formats, at no extra
    request."""
    # Discogs' largest pages: the fewest search requests per window.
    found = releases_added_since(
        invocation.client(),
        since,
        max_requests=search.max_requests,
        per_page=MAX_LIMIT,
        **_request(search),
    )
    releases = found.releases
    local_type = _local_type(search)
    if local_type is not None:
        unofficial = local_type == "unofficial"
        releases = [r for r in releases if is_unofficial(r) == unofficial]
    shown = releases if search.limit is None else releases[: search.limit]
    return AddedReleases(shown, len(releases), found.complete, found.boundary)
