"""`get wantlist`, the user's own wantlist, and with `--for-sale` the wants
with copies for sale: the handler and the flag checks only it uses."""

from __future__ import annotations

from typing import Any

from discogs_sdk import CurrencyCode

from agent_discogs import account
from agent_discogs.client import Invocation
from agent_discogs.commands.continuation import next_page_cmd
from agent_discogs.commands.get_common import amount, fresh, price_error
from agent_discogs.commands.get_help import NounHelp
from agent_discogs.error_view import describe, error_document
from agent_discogs.errors import Entity, classify
from agent_discogs.formatting import format_wantlist
from agent_discogs.json_output import Mode
from agent_discogs.pagination import fetch_filtered_page, fetch_page
from agent_discogs.projections import project_market, project_want
from agent_discogs.refs import make_ref
from agent_discogs.wantlist import ForSale

# The help of the noun; its rules are what `wantlist_error()`, and the checks
# `get`'s `_flag_error()` shares between the listings, enforce.
WANTLIST_HELP = NounHelp(
    "The releases on your wantlist, a page at a time, or only those with copies for "
    "sale.",
    "It takes no REF. Needs a user token or OAuth.",
    (
        "agent-discogs get wantlist --limit 100",
        (
            "agent-discogs get wantlist --for-sale --max-price 20 --currency EUR "
            "--max-requests 60"
        ),
    ),
    (
        (
            "--max-price, --currency and --max-requests need --for-sale, and "
            "--max-price needs --currency."
        ),
        (
            "--for-sale scans client-side: go on with --after, not --page. Its "
            "--max-requests is 3 or more."
        ),
    ),
    metavar="",
)


def wantlist_error(
    refs: tuple[str, ...],
    *,
    for_sale: bool,
    max_price: float | None,
    currency: str | None,
    max_requests: int | None,
) -> str | None:
    """What `get wantlist` cannot take: a ref, or a --for-sale flag without
    --for-sale. --max-price needs --currency, so the threshold is always in a
    currency the user named, never the account's. --max-requests below 3 is
    refused with --for-sale: the username, a wants page and one want's
    stats, all sent on a cold cache or under --fresh, so even then one want
    is checked per run."""
    if refs:
        return "get wantlist takes no ref: it lists your own wantlist."
    stray = [
        flag
        for flag, given in (
            ("--max-price", max_price is not None),
            ("--currency", currency is not None),
            ("--max-requests", max_requests is not None),
        )
        if given
    ]
    if stray and not for_sale:
        verb = "applies" if len(stray) == 1 else "apply"
        return (
            f"{', '.join(stray)} only {verb} to get wantlist --for-sale, which "
            "checks each want's Marketplace stats; get wantlist alone pages "
            "server-side."
        )
    bad_price = price_error(max_price, currency)
    if bad_price:
        return bad_price
    if max_requests is not None and max_requests < 3:  # noqa: PLR2004
        return (
            f"--max-requests must be 3 or more with --for-sale ({max_requests} "
            "given): the username, a wants page and one want's stats, which a "
            "cold cache or --fresh sends on every run."
        )
    return None


def get_wantlist(
    invocation: Invocation,
    *,
    page: int | None,
    limit: int,
    after: str | None,
    for_sale: bool,
    max_price: float | None,
    currency: CurrencyCode | None,
    max_requests: int | None,
    mode: Mode,
) -> tuple[Any, bool]:
    """The user's wantlist, server-side pages; with `--for-sale`, a scan that
    keeps the wants for sale, one stats request each. Returns the text or
    JSON document, and whether a want's stats were a `--cached` miss."""
    # The username, before the listing, so --max-requests counts it first.
    user = account.user(invocation)
    if for_sale:
        check = ForSale(invocation.client(), max_price=max_price, currency=currency)
        result = fetch_filtered_page(
            invocation.trace,
            user.wantlist.list,
            limit=limit,
            keep=check,
            cursor=after,
            max_requests=max_requests,
            keep_sends=True,
        )
        markets, misses = check.markets, check.misses
    else:
        result = fetch_page(user.wantlist.list, page=page or 1, per_page=limit)
        markets, misses = {}, {}

    if mode.json:
        document = mode.page(result, project_want)
        for row, want in zip(document["results"], result.items, strict=True):
            if want.id in misses:
                entity = Entity("want", make_ref("release", want.id))
                failure = classify(invocation, misses[want.id], entity)
                row["error"] = error_document(failure)
            elif want.id in markets:
                row["market"] = project_market(markets[want.id])
        return document, bool(misses)

    shown = None if max_price is None else amount(max_price)
    footer_cmd = next_page_cmd(
        ["get", "wantlist"],
        result,
        limit=limit,
        for_sale=for_sale,
        max_price=shown,
        currency=currency,
        max_requests=max_requests,
    )
    filters = {"max-price": shown, "currency": currency}
    text = format_wantlist(
        result.items,
        account.username(invocation),
        result.page,
        result.total_items,
        footer_cmd,
        filters={k: v for k, v in filters.items() if v},
        filtered=result.filtered,
        stop=result.stop,
        header_resent=fresh(),
        markets=markets,
        misses={
            rid: describe(classify(invocation, exc)).message
            for rid, exc in misses.items()
        },
    )
    return text, bool(misses)
