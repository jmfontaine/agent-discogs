"""`get inventory`, a seller's Marketplace listings: the handler and the
flag checks only it uses."""

from __future__ import annotations

import functools
from typing import Any

from discogs_sdk import CurrencyCode, NotFoundError

from agent_discogs.client import Invocation
from agent_discogs.collection import mark_rows, ownership_of
from agent_discogs.commands.continuation import next_page_cmd
from agent_discogs.commands.get_common import amount, fresh, price_error
from agent_discogs.commands.get_help import NounHelp
from agent_discogs.formatting import format_inventory
from agent_discogs.inventory import (
    GRADES,
    Filter,
    UnknownSellerError,
    grade,
    read_wantlist,
    release_id,
)
from agent_discogs.json_output import Mode
from agent_discogs.pagination import (
    fetch_filtered_page,
    fetch_page,
    sort_params,
    unscanned,
)
from agent_discogs.projections import project_listing

_GRADE_CODES = list(GRADES.values())


# The help of the noun; its rules are what `inventory_error()`,
# `inventory_cap_error()` and the checks `get`'s `_flag_error()` shares between
# the listings enforce.
INVENTORY_HELP = NounHelp(
    "What one seller has for sale, a page at a time. Your own inventory also "
    "lists what is not For Sale, with its status.",
    "USERNAME is one seller's Discogs username, as discogs.com/user/<username> "
    "shows it; search finds no sellers.",
    (
        "agent-discogs get inventory redscroll --sort price --limit 20",
        (
            "agent-discogs get inventory redscroll --condition VG+ --in-wantlist "
            "--max-requests 60"
        ),
    ),
    (
        "One USERNAME, not several.",
        (
            "The filters are --condition, --sleeve, --ships-from, --max-price and "
            "--in-wantlist. With one, the listing is a client-side scan: go on with "
            "--after, not --page."
        ),
        "--max-price and --currency need each other.",
        "--max-requests needs a filter or --owned.",
        "There is no --wanted: --in-wantlist keeps the listings you want.",
    ),
    metavar="USERNAME",
)


def inventory_error(
    refs: tuple[str, ...],
    *,
    explicit: frozenset[str],
    condition: str | None,
    sleeve: str | None,
    ships_from: str | None,
    max_price: float | None,
    currency: str | None,
) -> str | None:
    """What `get inventory` cannot take: `--wanted`, other than one
    username, a grade Discogs does not use, a blank country (which a
    continuation could not repeat), or a price filter that is not an amount
    in a named currency."""
    if "wanted" in explicit:
        return (
            "get inventory takes no --wanted: to keep only the listings whose "
            "release is on your wantlist, use --in-wantlist."
        )
    if len(refs) != 1:
        return f"get inventory takes exactly one username ({len(refs)} given)."
    if not refs[0].strip():
        return f"get inventory needs a seller's Discogs username ({refs[0]!r} given)."
    for flag, value in (("--condition", condition), ("--sleeve", sleeve)):
        if value is not None and grade(value) is None:
            codes = f"{', '.join(_GRADE_CODES[:-1])} or {_GRADE_CODES[-1]}"
            return (
                f"{flag} must be a Discogs grade: {codes}, or its full name such "
                f"as 'Very Good Plus (VG+)' (any case; {value!r} given)."
            )
    if ships_from is not None and not ships_from.strip():
        return (
            f"--ships-from needs a country, as Discogs names it ({ships_from!r} given)."
        )
    bad_price = price_error(max_price, currency)
    if bad_price:
        return bad_price
    if currency is not None and max_price is None:
        return (
            "--currency needs --max-price with get inventory: together they keep "
            "the listings priced in that currency up to that amount."
        )
    return None


def inventory_cap_error(*, scans: bool, owned: bool) -> str | None:
    """`--max-requests` with nothing to cap: no filter scan (`scans`) and no
    `--owned` collection read. Checked after `--after`, with the flags every
    listing shares."""
    if scans or owned:
        return None
    return (
        "--max-requests caps the get inventory filter scan (--condition, "
        "--sleeve, --ships-from, --max-price or --in-wantlist) or the --owned "
        "collection read. get inventory alone pages server-side and sends one "
        "request per page."
    )


def get_inventory(
    invocation: Invocation,
    username: str,
    *,
    page: int | None,
    limit: int,
    after: str | None,
    sort: str | None,
    desc: bool,
    condition: str | None,
    sleeve: str | None,
    ships_from: str | None,
    max_price: float | None,
    currency: CurrencyCode | None,
    in_wantlist: bool,
    owned: bool,
    max_requests: int | None,
    mode: Mode,
) -> Any:
    """A seller's listings, server-side pages; with a filter, a client-side
    scan. `--in-wantlist` reads the whole wantlist first, and scans nothing
    when that read stops short; against an empty wantlist read whole it reads
    the first page alone, for the totals. `condition` and `sleeve` are grade
    names (`GRADES` keys); `max_price` comes with its `currency`."""
    wants = (
        read_wantlist(invocation, max_requests=max_requests) if in_wantlist else None
    )
    # inventory_error lets through both or neither.
    cap = None if max_price is None or currency is None else (max_price, currency)
    check = Filter(
        condition=condition,
        sleeve=sleeve,
        ships_from=ships_from,
        max_price=cap,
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
        elif check.active:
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
    if mode.json:
        document = mode.page(result, project_listing)
        if max_price is not None:
            document["pagination"]["skipped_currency"] = check.skipped_currency
        if wants is not None:
            document["wantlist"] = wants.document()
        if ownership is not None:
            mark_rows(document, result.items, ownership, release_id=release_id)
        return document

    shown = None if max_price is None else amount(max_price)
    condition_code = None if condition is None else GRADES[condition]
    sleeve_code = None if sleeve is None else GRADES[sleeve]
    # A username after `--`, so one starting with `-` is never an option.
    dashed = username.startswith("-")
    footer_cmd = next_page_cmd(
        ["get", "inventory"] if dashed else ["get", "inventory", username],
        result,
        limit=limit,
        positionals=(username,) if dashed else (),
        arguments="the username",
        condition=condition_code,
        sleeve=sleeve_code,
        ships_from=ships_from,
        max_price=shown,
        currency=currency,
        in_wantlist=in_wantlist,
        sort=sort,
        desc=desc,
        owned=owned,
        max_requests=max_requests,
    )
    filters = {"ships-from": ships_from, "max-price": shown, "currency": currency}
    return format_inventory(
        result.items,
        username,
        result.page,
        result.total_items,
        footer_cmd,
        condition=condition_code,
        sleeve=sleeve_code,
        filters={k: v for k, v in filters.items() if v},
        in_wantlist=in_wantlist,
        filtered=result.filtered,
        stop=result.stop,
        skipped_currency=check.skipped_currency,
        wants=wants,
        wants_resent=fresh(),
        ownership=ownership,
    )
