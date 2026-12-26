"""Reading the user's wantlist, with what is for sale of it, and a seller's
inventory, for the CLI or any other caller.

Each operation checks its arguments before any request and returns rows
already read. `max_requests` caps the sends of the whole invocation, as for
every scan. A read that stopped short says so, so an empty page answers the
question only without a stop: a want left unchecked may be for sale, and a
listing left unscanned may match. The predicates and the whole-list reads
behind them are in `wantlist`, `inventory` and `collection`."""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from discogs_sdk import NotFoundError

from agent_discogs import account
from agent_discogs.collection import Ownership, ownership_of
from agent_discogs.errors import Entity, Failure, classify
from agent_discogs.inventory import (
    INVENTORY_SORTS,
    Filter,
    UnknownSellerError,
    Wants,
    grade,
    read_wantlist,
    unread_wants,
)
from agent_discogs.pagination import (
    DEFAULT_LIMIT,
    PageResult,
    ScanStop,
    check_filters,
    check_listing,
    check_sort,
    fetch_filtered_page,
    fetch_page,
    max_requests_error,
    sort_params,
    unscanned,
)
from agent_discogs.refs import make_ref
from agent_discogs.wantlist import ForSale, Market

if TYPE_CHECKING:
    from discogs_sdk import CurrencyCode

    from agent_discogs.client import Invocation

# The username, a page of wants and one want's stats: a lower cap would check
# no want on a cold cache, however often it is run.
MIN_FOR_SALE_REQUESTS = 3


@dataclass(frozen=True)
class WantListing:
    """One page of the wantlist of `username`, None when the cap was spent
    before this operation. After a check of what is for sale, a want kept is
    in one of two, by release id: `markets`, the Marketplace numbers of one
    that is for sale, or `misses`, the failure of one left undecided, its
    numbers not being in the cache under `cache_only`."""

    page: PageResult
    username: str | None
    markets: dict[int, Market] = field(default_factory=dict)
    misses: dict[int, Failure] = field(default_factory=dict)


def read_wants(
    invocation: Invocation,
    *,
    page: int | None = None,
    limit: int = DEFAULT_LIMIT,
    after: str | None = None,
    for_sale: bool = False,
    max_price: float | None = None,
    currency: CurrencyCode | None = None,
    max_requests: int | None = None,
) -> WantListing:
    """One page of the user's wantlist, or, with `for_sale`, of the wants with
    copies for sale, at most at `max_price` in `currency`.

    That check is a client-side scan that sends one request per want
    (`wantlist.ForSale`): it takes `max_requests`, at least
    `MIN_FOR_SALE_REQUESTS`, and continues from a cursor (`after`), not by
    `page`. The username is read first, so the cap counts it first."""
    asked = (max_price, currency, max_requests)
    if not for_sale and any(value is not None for value in asked):
        raise ValueError(
            "a price, a currency and a request cap are for the wants for sale: "
            "ask for those"
        )
    account.check_price(max_price, currency)
    if max_requests is not None and max_requests < MIN_FOR_SALE_REQUESTS:
        raise ValueError(
            f"checking what is for sale takes at least {MIN_FOR_SALE_REQUESTS} "
            f"requests ({max_requests} given)"
        )
    check_listing(limit, page, after, scan=for_sale)
    account.connect(invocation, "wantlist")

    if invocation.trace.spent(max_requests):
        stop = ScanStop("max_requests", max_requests=max_requests)
        return WantListing(unscanned(after, stop), None)
    listing = account.user(invocation).wantlist.list
    username = account.username(invocation)
    if not for_sale:
        result = fetch_page(listing, page=page or 1, per_page=limit)
        return WantListing(result, username)
    check = ForSale(invocation.client(), max_price=max_price, currency=currency)
    result = fetch_filtered_page(
        invocation.trace,
        listing,
        limit=limit,
        keep=check,
        cursor=after,
        max_requests=max_requests,
        keep_sends=True,
    )
    misses = {
        release_id: classify(
            invocation, miss, Entity("want", make_ref("release", release_id))
        )
        for release_id, miss in check.misses.items()
    }
    return WantListing(result, username, check.markets, misses)


@dataclass(frozen=True)
class InventoryListing:
    """One page of a seller's listings, with the `wants` they were matched
    with and the `ownership` to mark their releases with, each only when it
    was asked for, and the ownership only when the page has a release to mark.
    `skipped_currency` counts the listings that passed every other filter but
    are priced in another currency than the maximum's."""

    page: PageResult
    wants: Wants | None = None
    ownership: Ownership | None = None
    skipped_currency: int = 0


def _grade(text: str | None, what: str) -> str | None:
    name = None if text is None else grade(text)
    if text is not None and name is None:
        raise ValueError(f"the {what} {text!r} is no Discogs grade")
    return name


def read_inventory(
    invocation: Invocation,
    username: str,
    *,
    page: int | None = None,
    limit: int = DEFAULT_LIMIT,
    after: str | None = None,
    sort: str | None = None,
    desc: bool = False,
    condition: str | None = None,
    sleeve: str | None = None,
    ships_from: str | None = None,
    max_price: float | None = None,
    currency: CurrencyCode | None = None,
    in_wantlist: bool = False,
    owned: bool = False,
    max_requests: int | None = None,
) -> InventoryListing:
    """One page of what the seller `username` lists, in the order of `sort`
    (`inventory.INVENTORY_SORTS`), which Discogs applies.

    With a filter (`inventory.Filter`) it is a client-side scan, which
    continues from a cursor (`after`), not by `page`: `condition` and `sleeve`
    are the lowest grade kept, by name or short code, `max_price` goes with its
    `currency`, and `in_wantlist` keeps the releases the user wants.
    `in_wantlist` and `owned` alone need credentials that name a user.

    The requests go in this order: the whole wantlist for `in_wantlist`, the
    listings, then the whole collection for `owned`, when the page has a
    release, no 429 stopped it and no earlier read answers
    (`collection.ownership_of()`). A wantlist read that stopped short scans
    nothing, as a listing it misses may be wanted; a complete one that is
    empty reads one page, for the totals, if the cap allows it. Without a
    filter, `max_requests` caps the `owned` read alone: the page is always
    read. A 404 on the listings is an `UnknownSellerError`; one on any other
    read keeps its own error."""
    if not username.strip():
        raise ValueError("the seller's username is blank")
    media, cover = _grade(condition, "condition"), _grade(sleeve, "sleeve")
    check_filters({"country": ships_from})
    account.check_price(max_price, currency)
    if currency is not None and max_price is None:
        raise ValueError("a currency is for a highest price: give one")
    price = None if max_price is None or currency is None else (max_price, currency)
    filters = (media, cover, ships_from, price)
    scan = in_wantlist or any(value is not None for value in filters)
    if problem := max_requests_error(max_requests):
        raise ValueError(problem)
    if max_requests is not None and not (scan or owned):
        raise ValueError(
            "a request cap is for a filter or the ownership marks: one page has "
            "nothing to stop"
        )
    check_listing(limit, page, after, scan=scan)
    check_sort(sort, INVENTORY_SORTS, desc=desc)
    marks = account.row_marks(owned=owned, wanted=False)
    account.connect(
        invocation, "inventory", marks="wantlist_filter" if in_wantlist else marks
    )

    wants = None
    if in_wantlist and invocation.trace.spent(max_requests):
        wants = unread_wants(ScanStop("max_requests", max_requests=max_requests))
    elif in_wantlist:
        wants = read_wantlist(invocation, max_requests=max_requests)
    check = Filter(
        condition=media,
        sleeve=cover,
        ships_from=ships_from,
        max_price=price,
        wanted=None if wants is None else wants.ids,
    )
    listing = functools.partial(
        invocation.client().users.get(username).inventory.list,
        **sort_params(sort, desc),
    )
    # Only the inventory pages are read here (`Filter` sends nothing), so a
    # 404 is the seller's.
    try:
        if wants is not None and wants.stop is not None:
            result = unscanned(after, wants.stop)
        elif scan:
            result = fetch_filtered_page(
                invocation.trace,
                listing,
                limit=limit,
                keep=check,
                cursor=after,
                max_requests=max_requests,
                totals_only=wants is not None and not wants.ids,
            )
        else:
            result = fetch_page(listing, page=page or 1, per_page=limit)
    except NotFoundError as exc:
        raise UnknownSellerError from exc
    ownership = (
        ownership_of(invocation, result, max_requests=max_requests) if owned else None
    )
    return InventoryListing(result, wants, ownership, check.skipped_currency)
