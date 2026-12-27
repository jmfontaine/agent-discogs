"""Reading an artist's discography, a label's catalogue or a master's
versions, for the CLI or any other caller.

Each operation takes the `Target` of a ref (`refs.resolve()`), checks its
arguments before any request, and returns one page of rows already read, with
what the caller asked for besides them: the name or title of what is listed,
the rows' Marketplace numbers. A row's own statistics say how many copies of
its release the user owns and whether they want it, so those marks
(`collection.stat_copies()`, `collection.stat_wanted()`) send nothing: asking
for them only requires credentials that name a user."""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agent_discogs import account
from agent_discogs.config import RELEASE_TYPES, UNOFFICIAL
from agent_discogs.errors import Entity, Failure, classify
from agent_discogs.pagination import (
    DEFAULT_LIMIT,
    DropRepeats,
    PageResult,
    ScanStop,
    check_filters,
    check_listing,
    check_sort,
    fetch_filtered_page,
    fetch_page,
    sort_params,
    without_repeats,
)
from agent_discogs.refs import NoMasterError, Target, check_target, make_ref
from agent_discogs.wantlist import MarketRead, read_markets

if TYPE_CHECKING:
    from discogs_sdk import CurrencyCode

    from agent_discogs.client import Invocation

RELEASE_SORTS = ("year", "title", "format")
VERSION_SORTS = ("released", "title", "format", "label", "catno", "country")


@dataclass(frozen=True)
class ReleaseListing:
    """One page of what `read_releases()` listed for an artist or a label, and
    their `name` when it was asked for."""

    page: PageResult
    name: str | None = None

    @property
    def stop(self) -> ScanStop | None:
        """Why the page is short, when it is."""
        return self.page.stop


@dataclass(frozen=True)
class VersionListing:
    """One page of the versions of master `master_id`, with a `title` when it
    was asked for (`read_versions()` says whose), and its rows' Marketplace
    numbers (`market`) when they were. `misses` holds, by release id, the
    failure of each row whose numbers are not in the cache under
    `cache_only`."""

    master_id: int
    page: PageResult
    title: str | None = None
    market: MarketRead | None = None
    misses: dict[int, Failure] = field(default_factory=dict)

    @property
    def stop(self) -> ScanStop | None:
        """Why the page, else the read of its Marketplace numbers, is short,
        when one is."""
        if self.page.stop is not None or self.market is None:
            return self.page.stop
        return self.market.stop


def versions_scan(release_type: str, *, by_format: bool) -> bool:
    """Whether the versions of one `release_type` are filtered client-side:
    `official` always, as Discogs has no filter for it; `unofficial` only with
    a format, which takes the `format` filter Discogs applies it with."""
    return release_type == "official" or (release_type == "unofficial" and by_format)


def read_releases(
    invocation: Invocation,
    target: Target,
    *,
    page: int | None = None,
    limit: int = DEFAULT_LIMIT,
    after: str | None = None,
    role: str | None = None,
    year: str | None = None,
    sort: str | None = None,
    desc: bool = False,
    name: bool = False,
    owned: bool = False,
    wanted: bool = False,
) -> ReleaseListing:
    """One page of an artist's releases, or of a label's catalogue.

    An artist's take `role`, kept when the row's role contains it, and `sort`
    (`RELEASE_SORTS`), which Discogs applies. A catalogue takes `year` alone:
    Discogs offers it no filter and no order. `role` and `year` are matched
    client-side, so such a listing continues from a cursor (`after`), not by
    `page`. Discogs sends some catalogue rows twice in a row: the repeats are
    dropped and counted.

    `name` also reads the artist or label, before the rows, which is one more
    request: under a cap it is sent first, never refused after rows were read.
    `owned` and `wanted` are for a caller that shows the user's own marks.
    """
    check_target(target, "releases")
    of_label = target.type == "label"
    if of_label and (role is not None or sort is not None or desc):
        raise ValueError("a label's catalogue has no role filter and no order")
    if not of_label and year is not None:
        raise ValueError(
            "an artist's releases have no year filter: sort them by year instead"
        )
    scan = role is not None or year is not None
    check_listing(limit, page, after, scan=scan)
    check_sort(sort, RELEASE_SORTS, desc=desc)
    check_filters({"role": role, "year": year})
    marks = account.row_marks(owned=owned, wanted=wanted)
    account.connect(invocation, "releases", marks=marks)

    client = invocation.client()
    source = (client.labels if of_label else client.artists).get(target.id)
    # A lazy proxy: reading the name sends the request.
    found_name = source.name if name else None
    listing = functools.partial(source.releases.list, **sort_params(sort, desc))
    if not scan:
        result = fetch_page(listing, page=page or 1, per_page=limit)
        return ReleaseListing(
            without_repeats(result) if of_label else result, found_name
        )

    read = functools.partial(
        fetch_filtered_page, invocation.trace, listing, limit=limit, cursor=after
    )
    if role is not None:
        part = role.lower()
        result = read(keep=lambda row: part in (getattr(row, "role", "") or "").lower())
    else:
        in_year = DropRepeats(lambda row: str(getattr(row, "year", None) or "") == year)
        result = read(keep=in_year)
        result.duplicates_dropped = in_year.dropped
    return ReleaseListing(result, found_name)


def _is_unofficial(version: Any) -> bool:
    """Whether a version row lists the "Unofficial Release" description. Its
    `format` is one string of descriptions joined by `, `, so the match is on
    a whole description: "Partially Unofficial" is not one."""
    return UNOFFICIAL in (version.format or "").split(", ")


def _master_of(invocation: Invocation, target: Target) -> tuple[int, Any]:
    """The master `target` is, or is a release of, and what holds its title:
    the release already read to find it, which makes the title free, or the
    master itself, not read yet."""
    if target.type == "master":
        return target.id, invocation.client().masters.get(target.id)
    release = invocation.client().releases.get(target.id)
    if not release.master_id:
        raise NoMasterError(target.ref, release.title)
    return release.master_id, release


def find_master(invocation: Invocation, target: Target) -> Target:
    """The master whose versions `target` stands for, for a caller that must know it
    even when their page cannot be read: a master is itself, at no cost, and a release
    costs the one request `read_versions()` would send for it. A release with no
    master is a `NoMasterError`."""
    check_target(target, "versions")
    master_id, _ = _master_of(invocation, target)
    return Target(make_ref("master", master_id), "master", master_id)


def read_versions(
    invocation: Invocation,
    target: Target,
    *,
    page: int | None = None,
    limit: int = DEFAULT_LIMIT,
    after: str | None = None,
    country: str | None = None,
    format: str | None = None,  # noqa: A002  # what Discogs calls the filter
    label: str | None = None,
    year: str | None = None,
    release_type: str = "all",
    sort: str | None = None,
    desc: bool = False,
    title: bool = False,
    capped: bool = False,
    market: bool = False,
    currency: CurrencyCode | None = None,
    owned: bool = False,
    wanted: bool = False,
) -> VersionListing:
    """One page of a master's versions. A release stands for its master, which
    one request finds; one with no master is a `NoMasterError`.

    Discogs applies the filters and `sort` (`VERSION_SORTS`), except the ones
    `versions_scan()` names, which are matched client-side: such a listing
    continues from a cursor (`after`), not by `page`.

    `title` also reads a title to show above the rows: of a release given, its
    own, at no cost; of a master, the master's, for one request. That one is
    sent before a scan, before the `market` reads and under a request cap
    (`capped`), so the cap never refuses it once rows were read; otherwise
    after the page, so a listing that fails costs its one request. `market`
    then reads each row's Marketplace numbers, in `currency` or the account's,
    one request per row, with what is left of the cap and not after a 429.
    `owned` and `wanted` are for a caller that shows the user's own marks.
    """
    check_target(target, "versions")
    if release_type not in RELEASE_TYPES:
        raise ValueError(f"unknown release type {release_type!r}")
    if currency is not None and not market:
        raise ValueError("a currency is for the Marketplace numbers: ask for them too")
    account.check_currency(currency)
    scan = versions_scan(release_type, by_format=format is not None)
    check_listing(limit, page, after, scan=scan)
    check_sort(sort, VERSION_SORTS, desc=desc)
    check_filters({"country": country, "format": format, "label": label, "year": year})
    marks = account.row_marks(owned=owned, wanted=wanted)
    account.connect(invocation, "versions", marks=marks)

    master_id, titled = _master_of(invocation, target)
    title_first = scan or market or capped
    found_title = titled.title if title and title_first else None

    unofficial = release_type == "unofficial"
    # The SDK drops the filters left unset; `released` is the API's year
    # filter. Discogs filters `unofficial` itself, on the whole description,
    # so without a scan it pages server-side with an exact total.
    listing = functools.partial(
        invocation.client().masters.get(master_id).versions.list,
        country=country,
        format=UNOFFICIAL if unofficial and not scan else format,
        label=label,
        released=year,
        **sort_params(sort, desc),
    )
    if scan:
        result = fetch_filtered_page(
            invocation.trace,
            listing,
            limit=limit,
            keep=lambda version: _is_unofficial(version) == unofficial,
            cursor=after,
        )
    else:
        result = fetch_page(listing, page=page or 1, per_page=limit)
    read = None
    misses: dict[int, Failure] = {}
    if market:
        read = read_markets(
            invocation, result.items, currency=currency, listing_stop=result.stop
        )
        for release_id, miss in read.misses.items():
            entity = Entity("market", make_ref("release", release_id))
            misses[release_id] = classify(invocation, miss, entity)
    if title and not title_first:
        found_title = titled.title
    return VersionListing(master_id, result, found_title, read, misses)
