"""`get releases` (an artist's discography or a label's catalogue) and `get
versions` (a master's versions): the handlers and the flag checks only they
use. `max_requests` only goes into the continuation these print: the request
budget `get` opens caps what they send."""

from __future__ import annotations

from typing import Any

from discogs_sdk import CurrencyCode

from agent_discogs.batch import Answer
from agent_discogs.client import Invocation
from agent_discogs.collection import mark_rows_with, stat_copies, stat_wanted
from agent_discogs.commands.continuation import next_page_cmd
from agent_discogs.commands.get_common import fresh, price_error
from agent_discogs.commands.get_help import NounHelp
from agent_discogs.discography import (
    ReleaseListing,
    VersionListing,
    read_releases,
    read_versions,
)
from agent_discogs.error_view import describe, error_document
from agent_discogs.errors import Failure
from agent_discogs.formatting import (
    format_artist_releases,
    format_label_releases,
    format_master_versions,
)
from agent_discogs.json_output import Mode
from agent_discogs.pagination import PageResult
from agent_discogs.projections import (
    project_artist_release,
    project_label_release,
    project_market,
    project_master_version,
)
from agent_discogs.refs import Target, make_ref, names_label
from agent_discogs.wantlist import MarketRead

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


def _answer(listing: ReleaseListing | VersionListing, output: Any) -> Answer[Any]:
    """`output`, the text or JSON document of `listing`, with why it is short.
    A version row whose Marketplace numbers are not cached is `missed`."""
    stop = listing.stop
    return Answer(
        output,
        None if stop is None else stop.reason,
        missed=isinstance(listing, VersionListing) and bool(listing.misses),
    )


def get_releases(
    invocation: Invocation,
    target: Target,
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
) -> Answer[Any]:
    """An artist's releases, or with a label ref the label's catalogue. Only
    the text has a heading, so only it reads the artist or the label."""
    found = read_releases(
        invocation,
        target,
        page=page,
        limit=limit,
        after=after,
        role=role,
        year=year,
        sort=sort,
        desc=desc,
        name=not mode.json,
        owned=owned,
        wanted=wanted,
    )
    result = found.page
    of_label = target.type == "label"
    if mode.json:
        project = project_label_release if of_label else project_artist_release
        document = _page_json(result, project, owned=owned, wanted=wanted, mode=mode)
        return _answer(found, document)

    ref = make_ref(target.type, target.id)
    footer_cmd = next_page_cmd(
        ["get", "releases", ref],
        result,
        limit=limit,
        role=role,
        year=year,
        sort=sort,
        desc=desc,
        max_requests=max_requests,
        owned=owned,
        wanted=wanted,
    )
    name = found.name or ""
    if of_label:
        text = format_label_releases(
            result.items,
            ref,
            name,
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
    else:
        text = format_artist_releases(
            result.items,
            ref,
            name,
            result.page,
            result.total_items,
            footer_cmd,
            filtered=result.filtered,
            stop=result.stop,
            header_resent=_header_resent(max_requests),
            owned=owned,
            wanted=wanted,
        )
    return _answer(found, text)


def get_versions(
    invocation: Invocation,
    target: Target,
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
) -> Answer[Any]:
    """A master's versions, one page; under `--market` each row's
    Marketplace numbers too. Only the text has a heading, so only it asks for
    a title."""
    found = read_versions(
        invocation,
        target,
        page=page,
        limit=limit,
        after=after,
        country=country,
        format=format,
        label=label,
        year=year,
        release_type=release_type,
        sort=sort,
        desc=desc,
        title=not mode.json,
        capped=max_requests is not None,
        market=market,
        currency=currency,
        owned=owned,
        wanted=wanted,
    )
    result = found.page
    if mode.json:
        document = _page_json(
            result, project_master_version, owned=owned, wanted=wanted, mode=mode
        )
        if found.market is not None:
            _mark_markets(document, result.items, found.market, found.misses)
        return _answer(found, document)

    master_ref = make_ref("master", found.master_id)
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
    text = format_master_versions(
        result.items,
        master_ref,
        found.title or "",
        result.page,
        result.total_items,
        footer_cmd,
        filtered=result.filtered,
        stop=result.stop,
        header_resent=_header_resent(max_requests),
        owned=owned,
        wanted=wanted,
        market=found.market,
        misses={rid: describe(miss).message for rid, miss in found.misses.items()},
    )
    return _answer(found, text)


def _mark_markets(
    document: dict[str, Any],
    items: list[Any],
    read: MarketRead,
    misses: dict[int, Failure],
) -> None:
    """Give each row of a `get versions --market` document (projected or
    `--full`) its `market` object, `null` when not checked, or the `error` of
    its `--cached` miss; and the document its `market_read` object."""
    for row, version in zip(document["results"], items, strict=True):
        if version.id in misses:
            row["error"] = error_document(misses[version.id])
        elif version.id in read.markets:
            row["market"] = project_market(
                read.markets[version.id], blocked=version.id in read.blocked
            )
        else:
            row["market"] = None
    document["market_read"] = read.document()
