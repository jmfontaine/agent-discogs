"""`get releases` (an artist's discography or a label's catalogue) and `get
versions` (a master's versions): the handlers and the flag checks only they
use. `max_requests` only goes into the continuation these print: the request
budget `get` opens caps what they send."""

from __future__ import annotations

import functools
import shlex
from typing import Any

from discogs_sdk import CurrencyCode

from agent_discogs.client import Invocation
from agent_discogs.collection import mark_rows_with, stat_copies, stat_wanted
from agent_discogs.commands.continuation import next_page_cmd
from agent_discogs.commands.get_common import fresh, price_error
from agent_discogs.commands.get_help import NounHelp
from agent_discogs.config import UNOFFICIAL
from agent_discogs.error_view import describe, error_document
from agent_discogs.errors import Entity, classify
from agent_discogs.formatting import (
    format_artist_releases,
    format_label_releases,
    format_master_versions,
)
from agent_discogs.json_output import Mode
from agent_discogs.pagination import (
    DropRepeats,
    PageResult,
    fetch_filtered_page,
    fetch_page,
    sort_params,
    without_repeats,
)
from agent_discogs.projections import (
    project_artist_release,
    project_label_release,
    project_market,
    project_master_version,
)
from agent_discogs.refs import make_ref, names_label
from agent_discogs.wantlist import MarketRead, read_markets

# The help of the two nouns; their rules are what the checks below, and those
# `get`'s `_flag_error()` shares between the listings, enforce.
RELEASES_HELP = NounHelp(
    "An artist's discography or a label's catalogue, one page of rows at a time.",
    "REF is an artist (@a3857) or a label (@l647); a raw ID is an artist's.",
    (
        "agent-discogs get releases @a3857 --sort year --limit 20",
        "agent-discogs get releases @l647 --year 1994 --max-requests 5",
    ),
    (
        (
            "Artist only: --role, --sort and --desc. A command with a label REF "
            "takes none of them."
        ),
        "Label only: --year. For an artist, use --sort year.",
        "--role and --year scan client-side: go on with --after, not --page.",
    ),
)
VERSIONS_HELP = NounHelp(
    "The versions of an album: every release of a master, one page of rows at a time.",
    "REF is a master (@m3719, or a raw ID) or a release (@r847868), whose master "
    "is looked up first.",
    (
        "agent-discogs get versions @m3719 --country US --format Vinyl",
        "agent-discogs get versions @m3719 --sort released --limit 20",
    ),
    (
        (
            "--release-type official, or unofficial with --format, scans client-side: "
            "go on with --after, not --page."
        ),
        "--currency needs --market.",
    ),
)


def versions_scan(release_type: str, *, by_format: bool) -> bool:
    """Whether `get versions --release-type` filters client-side: `official`
    always, as Discogs has no filter for it; `unofficial` only with
    `--format`, which takes the `format` filter Discogs applies it with."""
    return release_type == "official" or (release_type == "unofficial" and by_format)


def versions_error(currency: str | None, *, market: bool) -> str | None:
    """What `get versions` cannot take before the flags every listing
    shares: `--currency` without `--market`, or an unknown currency."""
    if currency is not None and not market:
        return "--currency needs --market with get versions."
    return price_error(None, currency)


def artist_year_error(refs: tuple[str, ...], *, explicit: frozenset[str]) -> str | None:
    """`--year` on an artist's discography, which has no year filter.
    Checked after the paging and cap ranges, before the sort checks."""
    if "year" in explicit and not all(names_label(r) for r in refs):
        return (
            "--year filters versions and label catalogues; for an artist "
            "discography use --sort year (optionally --desc) and page."
        )
    return None


def releases_error(
    noun: str,
    refs: tuple[str, ...],
    *,
    explicit: frozenset[str],
    role: str | None,
    year: str | None,
    country: str | None,
    format_: str | None,
    label: str | None,
) -> str | None:
    """What `get releases` and `get versions` cannot take, checked after the
    flags every listing shares: `--role` or `--sort` on a label catalogue,
    or a blank filter value."""
    label_refs = noun == "releases" and any(r.startswith("@l") for r in refs)
    if label_refs and ("role" in explicit or "sort" in explicit):
        return (
            "Label catalogues cannot be role-filtered or sorted: the Discogs API "
            "offers no --role or --sort for /labels/{id}/releases. Use --year "
            "(client-side), page with --page, or search: "
            "agent-discogs search release --label <name>."
        )
    # A blank value would be dropped (the SDK sends no empty parameter) or
    # matched as typed; after the checks every listing shares, so a flag that
    # does not apply is reported as such.
    for flag, value, what in (
        ("--role", role, "a credit role, such as Main or Remix"),
        ("--year", year, "a year, such as 1999"),
        ("--country", country, "a country, as Discogs names it"),
        ("--format", format_, "a format, such as Vinyl or CD"),
        ("--label", label, "a label name"),
    ):
        if value is not None and not value.strip():
            return f"{flag} needs {what} ({value!r} given)."
    return None


def _page_json(
    result: PageResult, project: Any, *, owned: bool, wanted: bool, mode: Mode
) -> dict[str, Any]:
    """A `get versions` or `get releases` JSON document, each release row
    marked under `--owned` with the copies and under `--wanted` with the want
    its own stats count."""
    document = mode.page(result, project)
    if owned:
        mark_rows_with(document, result.items, "owned", stat_copies)
    if wanted:
        mark_rows_with(document, result.items, "wanted", stat_wanted)
    return document


def _header_resent(max_requests: int | None) -> bool:
    """Whether the continuation of a scan that read no page would stop there
    again: under `--fresh` it sends its one header request anew, which only a
    cap of 1 leaves nothing after. A higher cap was spent by earlier refs,
    which the continuation does not repeat."""
    return fresh() and max_requests == 1


def _get_label_releases(
    invocation: Invocation,
    entity_id: int,
    *,
    page: int | None,
    limit: int,
    after: str | None,
    year: str | None,
    max_requests: int | None,
    owned: bool,
    wanted: bool,
    mode: Mode,
) -> Any:
    """A label's catalogue. The API has no filters or sorting here, so `--year`
    is a client-side scan with cursor continuation (like `--role`). Discogs
    sends some rows twice in a row: a row equal to the one before it is
    dropped, on the page or as the scan reads it, and counted."""
    # A lazy proxy: reading .name sends the request, so only the text header
    # pays for it. It is read before the scan so that, under --max-requests,
    # the lookup the output needs counts first.
    label = invocation.client().labels.get(entity_id)
    label_name = "" if mode.json else label.name
    label_ref = make_ref("label", entity_id)

    if year:
        keep = DropRepeats(lambda item: str(getattr(item, "year", None) or "") == year)
        result = fetch_filtered_page(
            invocation.trace,
            label.releases.list,
            limit=limit,
            keep=keep,
            cursor=after,
        )
        result.duplicates_dropped = keep.dropped
    else:
        result = without_repeats(
            fetch_page(label.releases.list, page=page or 1, per_page=limit)
        )

    if mode.json:
        return _page_json(
            result, project_label_release, owned=owned, wanted=wanted, mode=mode
        )

    footer_cmd = next_page_cmd(
        ["get", "releases", label_ref],
        result,
        limit=limit,
        year=year,
        max_requests=max_requests,
        owned=owned,
        wanted=wanted,
    )
    return format_label_releases(
        result.items,
        label_ref,
        label_name,
        result.page,
        result.total_items,
        footer_cmd,
        filtered=result.filtered,
        stop=result.stop,
        dropped=result.duplicates_dropped,
        header_resent=_header_resent(max_requests),
        owned=owned,
        wanted=wanted,
    )


def get_releases(
    invocation: Invocation,
    entity_type: str,
    entity_id: int,
    *,
    page: int | None,
    limit: int,
    after: str | None,
    role: str | None,
    year: str | None,
    sort: str | None,
    desc: bool,
    max_requests: int | None,
    owned: bool,
    wanted: bool,
    mode: Mode,
) -> Any:
    """An artist's releases, or with a label ref the label's catalogue."""
    if entity_type == "label":
        return _get_label_releases(
            invocation,
            entity_id,
            page=page,
            limit=limit,
            after=after,
            year=year,
            max_requests=max_requests,
            owned=owned,
            wanted=wanted,
            mode=mode,
        )

    # A lazy proxy: reading .name sends the request, so only the text header
    # pays for it (as for a label's catalogue), before the scan.
    artist = invocation.client().artists.get(entity_id)
    artist_name = "" if mode.json else artist.name
    artist_ref = make_ref("artist", entity_id)

    listing = functools.partial(artist.releases.list, **sort_params(sort, desc))

    # Flag validity is checked in get's _dispatch before any API call.
    if role:
        role_lower = role.lower()
        result = fetch_filtered_page(
            invocation.trace,
            listing,
            limit=limit,
            keep=lambda item: role_lower in (getattr(item, "role", "") or "").lower(),
            cursor=after,
        )
    else:
        result = fetch_page(listing, page=page or 1, per_page=limit)

    if mode.json:
        return _page_json(
            result, project_artist_release, owned=owned, wanted=wanted, mode=mode
        )

    footer_cmd = next_page_cmd(
        ["get", "releases", artist_ref],
        result,
        limit=limit,
        role=role,
        sort=sort,
        desc=desc,
        max_requests=max_requests,
        owned=owned,
        wanted=wanted,
    )

    return format_artist_releases(
        result.items,
        artist_ref,
        artist_name,
        result.page,
        result.total_items,
        footer_cmd,
        filtered=result.filtered,
        stop=result.stop,
        header_resent=_header_resent(max_requests),
        owned=owned,
        wanted=wanted,
    )


def _is_unofficial_version(version: Any) -> bool:
    """Whether a version row lists the "Unofficial Release" description. Its
    `format` is one string of descriptions joined by `, `, so the match is on
    a whole description: "Partially Unofficial" is not one."""
    return UNOFFICIAL in (version.format or "").split(", ")


def get_versions(
    invocation: Invocation,
    entity_type: str,
    entity_id: int,
    ref_string: str,
    *,
    page: int | None,
    limit: int,
    country: str | None,
    format: str | None,  # noqa: A002  # click option name for --format
    label: str | None,
    year: str | None,
    sort: str | None,
    desc: bool,
    release_type: str,
    after: str | None,
    owned: bool,
    wanted: bool,
    market: bool,
    currency: CurrencyCode | None,
    max_requests: int | None,
    mode: Mode,
) -> tuple[Any, bool]:
    """A master's versions, one page; under `--market` each row's
    Marketplace numbers too. Returns the text or JSON document, and whether
    a row's lookup was a `--cached` miss."""
    master_id = entity_id

    # Smart resolution: release ref → look up its master_id, which selects the
    # endpoint. Either way the title is read only for the text header: free on
    # the fetched release, one lazy-proxy request for a master ref.
    if entity_type == "release":
        release = invocation.client().releases.get(entity_id)
        if not release.master_id:
            message = (
                f"{ref_string} is a release with no master. "
                "This release isn't linked to a master release."
            )
            # A blank title would suggest an empty search, which fails.
            if release.title.strip():
                command = ["agent-discogs", "search", "--", "master", release.title]
                message += " Try searching for the master directly: " + shlex.join(
                    command
                )
            raise ValueError(message)
        master_id = release.master_id
        titled = release
    else:
        titled = invocation.client().masters.get(master_id)

    master_ref = make_ref("master", master_id)
    scan = versions_scan(release_type, by_format=bool(format))
    # Before a scan or the --market lookups, and under --max-requests, the
    # header goes first, so the budget counts it first and never refuses it
    # after rows were read; otherwise it stays lazy, read only once the
    # listing succeeded, so a listing that fails costs its one request.
    header_first = scan or market or max_requests is not None
    early_title = titled.title if header_first and not mode.json else None

    # The SDK drops the filters left unset; `released` is the API's year filter.
    # Discogs filters `unofficial` itself, on the whole description, so it
    # pages server-side with an exact total.
    server_unofficial = release_type == "unofficial" and not scan
    listing = functools.partial(
        invocation.client().masters.get(master_id).versions.list,
        country=country,
        format=UNOFFICIAL if server_unofficial else format,
        label=label,
        released=year,
        **sort_params(sort, desc),
    )
    if scan:
        unofficial = release_type == "unofficial"
        result = fetch_filtered_page(
            invocation.trace,
            listing,
            limit=limit,
            keep=lambda version: _is_unofficial_version(version) == unofficial,
            cursor=after,
        )
    else:
        result = fetch_page(listing, page=page or 1, per_page=limit)
    # The lookups get what the listing left of the cap, and nothing after
    # the scan's own 429.
    read = (
        read_markets(
            invocation,
            result.items,
            currency=currency,
            listing_stop=result.stop,
        )
        if market
        else None
    )
    missed = read is not None and bool(read.misses)

    if mode.json:
        document = _page_json(
            result, project_master_version, owned=owned, wanted=wanted, mode=mode
        )
        if read is not None:
            _mark_markets(invocation, document, result.items, read)
        return document, missed

    footer_cmd = next_page_cmd(
        ["get", "versions", master_ref],
        result,
        limit=limit,
        country=country,
        format=format,
        label=label,
        year=year,
        release_type=None if release_type == "all" else release_type,
        sort=sort,
        desc=desc,
        owned=owned,
        wanted=wanted,
        market=market,
        currency=currency,
        max_requests=max_requests,
    )

    misses = {} if read is None else read.misses
    text = format_master_versions(
        result.items,
        master_ref,
        titled.title if early_title is None else early_title,
        result.page,
        result.total_items,
        footer_cmd,
        filtered=result.filtered,
        stop=result.stop,
        header_resent=_header_resent(max_requests),
        owned=owned,
        wanted=wanted,
        market=read,
        misses={
            rid: describe(classify(invocation, exc)).message
            for rid, exc in misses.items()
        },
    )
    return text, missed


def _mark_markets(
    invocation: Invocation,
    document: dict[str, Any],
    items: list[Any],
    read: MarketRead,
) -> None:
    """Give each row of a `get versions --market` document (projected or
    `--full`) its `market` object, `null` when not checked, or the `error` of
    its `--cached` miss; and the document its `market_read` object."""
    for row, version in zip(document["results"], items, strict=True):
        if version.id in read.misses:
            entity = Entity("market", make_ref("release", version.id))
            miss = read.misses[version.id]
            row["error"] = error_document(classify(invocation, miss, entity))
        elif version.id in read.markets:
            row["market"] = project_market(
                read.markets[version.id], blocked=version.id in read.blocked
            )
        else:
            row["market"] = None
    document["market_read"] = read.document()
