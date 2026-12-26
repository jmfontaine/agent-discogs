"""Search command handler."""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, Any

import click
from click.core import ParameterSource
from discogs_sdk import SearchResult
from discogs_sdk.helpers import releases_added_since

from agent_discogs.account import UserFeature, require_user
from agent_discogs.client import Invocation
from agent_discogs.collection import (
    is_unofficial,
    mark_rows,
    mark_rows_with,
    ownership_of,
)
from agent_discogs.commands.continuation import next_page_cmd
from agent_discogs.config import RELEASE_TYPES, UNOFFICIAL
from agent_discogs.error_view import JSON_ERROR_HELP, fail
from agent_discogs.errors import Entity
from agent_discogs.formatting import format_added_releases, format_search_results
from agent_discogs.inventory import wants_of
from agent_discogs.json_output import dump, full_dump, page_document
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
from agent_discogs.projections import (
    project_added_release,
    project_boundary,
    project_search_result,
)
from agent_discogs.style import off_for_json

if TYPE_CHECKING:
    from datetime import date, datetime

# What a failed search names as missing.
_SEARCH = Entity("search")

KNOWN_TYPES = {"artist", "label", "master", "release"}


# The CLI name of a filter whose Discogs parameter differs: `params` keeps the
# CLI name for the header and the continuation, the request the Discogs one.
_REQUEST_NAMES = {"title": "release_title"}

# Filters Discogs matches only on some result types; on any other it returns
# an empty page with no error, so the CLI refuses it before any request.
# filter -> (what it matches, the types it cannot match, the type it suits)
_TYPED_FILTERS = {
    "credit": ("the credits of releases and masters", ("artist", "label"), "release"),
    "track": (
        "the track titles of releases and masters",
        ("artist", "label"),
        "release",
    ),
    "anv": ("artist name variations", ("release", "master", "label"), "artist"),
}


def _build_search_params(
    *,
    query: str,
    type_filter: str | None,
    anv: str | None,
    artist: str | None,
    barcode: str | None,
    catno: str | None,
    country: str | None,
    credit: str | None,
    format: str | None,  # noqa: A002  # click option name for --format
    genre: str | None,
    label: str | None,
    style: str | None,
    title: str | None,
    track: str | None,
    year: str | None,
) -> dict[str, Any]:
    """Build search parameters from CLI args (without pagination), keyed by
    CLI name: `_request_params()` gives the Discogs names.

    Blank values are dropped: they constrain nothing, so they must not count
    as a query or filter either.
    """
    params: dict[str, Any] = {"q": query} if query else {}

    if type_filter:
        params["type"] = type_filter

    params.update(
        {
            name: value
            for name, value in [
                ("year", year),
                ("genre", genre),
                ("style", style),
                ("country", country),
                ("format", format),
                ("catno", catno),
                ("barcode", barcode),
                ("artist", artist),
                ("label", label),
                ("title", title),
                ("credit", credit),
                ("track", track),
                ("anv", anv),
            ]
            if value and value.strip()
        }
    )

    return params


def _request_params(params: dict[str, Any]) -> dict[str, Any]:
    """`params` under the names Discogs takes (`title` is `release_title`)."""
    return {_REQUEST_NAMES.get(name, name): value for name, value in params.items()}


def _typed_filter_error(type_filter: str | None, params: dict[str, Any]) -> str | None:
    """Why a filter cannot match on this search type, or None. Checked before
    any request: Discogs answers such a search with an empty page."""
    for name, (matches, refused, suited) in _TYPED_FILTERS.items():
        if name in params and type_filter in refused:
            article = "an" if type_filter == "artist" else "a"
            return (
                f"--{name} matches {matches}; {article} {type_filter} search has "
                f"none. Search {suited}s: agent-discogs search {suited} "
                f'--{name} "..."'
            )
    return None


def _is_unofficial(item: SearchResult) -> bool:
    """Check if a search result is an unofficial release."""
    return UNOFFICIAL in (item.format or [])


def _is_official(item: SearchResult) -> bool:
    return not _is_unofficial(item)


def _parse_type_and_query(args_list: tuple[str, ...]) -> tuple[str | None, str]:
    """Extract optional type filter and query from positional args.

    If the first word matches a known type, treat it as the type filter.
    Everything else is the query, stripped so a blank one counts as none.
    """
    if args_list and args_list[0].lower() in KNOWN_TYPES:
        return args_list[0].lower(), " ".join(args_list[1:]).strip()
    return None, " ".join(args_list).strip()


def _complete_type(
    ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    """Tab offers a type word only for the first positional; anything else
    there is free query text, so it gets no suggestions."""
    # ctx.args holds the words typed before an option click could not parse.
    if ctx.params.get("args") or ctx.args:
        return []
    return [t for t in sorted(KNOWN_TYPES) if t.startswith(incomplete)]


def _added_since_error(
    type_filter: str | None,
    *,
    sort: str | None,
    desc: bool,
    page: int | None,
    after: str | None,
) -> str | None:
    """Why `--added-since` cannot run with these arguments, or None. Checked
    before any request."""
    if type_filter != "release":
        return (
            "--added-since works only on release searches: agent-discogs search "
            "release ... --added-since YYYY-MM-DD."
        )
    given = (
        ("--sort", sort is not None),
        ("--desc", desc),
        ("--page", page is not None),
        ("--after", after is not None),
    )
    clashing = [flag for flag, present in given if present]
    if clashing:
        return (
            f"--added-since cannot be combined with {', '.join(clashing)}: it "
            "orders the results itself, newest first, and returns the whole "
            "window at once."
        )
    return None


def _search_added_since(
    invocation: Invocation,
    request: dict[str, Any],
    *,
    since: date,
    keep: str | None,
    limit: int | None,
    max_requests: int | None,
    json_output: bool,
    full: bool,
    query: str,
    filters: dict[str, str],
) -> None:
    """`search release ... --added-since`: the SDK's
    `releases_added_since()` helper walks the date-sorted search and looks up each
    release, so every row has its `date_added`. `keep` ("official" or
    "unofficial") filters on the looked-up formats, at no extra request;
    `limit` (an explicit `--limit`) cuts the rows shown, not the requests.
    The boundary, the release before the cutoff that ended the scan, is
    reported as the SDK gives it: neither the filter nor the limit applies,
    and a scan that ran out of results or was stopped has none."""
    try:
        # Discogs' largest pages: the fewest search requests per window.
        found = releases_added_since(
            invocation.client(),
            since,
            max_requests=max_requests,
            per_page=MAX_LIMIT,
            **request,
        )
    # classify() maps every exception to a coded, recovery-oriented error, so
    # catching broadly is the point.
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, _SEARCH, json_output=json_output)
    releases = found.releases
    if keep is not None:
        unofficial = keep == "unofficial"
        releases = [r for r in releases if is_unofficial(r) == unofficial]
    shown = releases if limit is None else releases[:limit]

    if json_output:
        try:
            document: dict[str, Any] = {
                "complete": found.complete,
                "total": len(releases),
            }
            if found.boundary is not None:
                document["boundary"] = project_boundary(found.boundary)
            document["results"] = [
                full_dump(r) if full else project_added_release(r) for r in shown
            ]
        except Exception as e:  # noqa: BLE001
            fail(invocation, e, _SEARCH, json_output=True)
        dump(document)
        return
    try:
        output = format_added_releases(
            shown,
            query=query,
            filters=filters,
            since=since.isoformat(),
            total=len(releases),
            complete=found.complete,
            boundary=found.boundary,
            max_requests=max_requests,
        )
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, _SEARCH, json_output=False)
    print(output)


@click.command()
@click.argument("args", nargs=-1, shell_complete=_complete_type)
@click.option(
    "--added-since",
    type=click.DateTime(formats=["%Y-%m-%d"]),
    help="search release only: releases added on or after YYYY-MM-DD, newest "
    "first, then the first older release, the boundary, when the scan met one "
    "(experimental)",
)
@click.option(
    "--after",
    help="Continuation cursor copied from a previous Next page / Continue scan line",
)
@click.option(
    "--anv",
    help="Match artist name variations (artist or untyped searches only)",
)
@click.option("--artist", help="Filter by artist")
@click.option(
    "--barcode",
    help="Match identifier text: a barcode (digits, no spaces) or a matrix/runout "
    "etching",
)
@click.option("--catno", help="Filter by catalog number")
@click.option("--country", help="Filter by country")
@click.option(
    "--credit",
    help="Match a person credited on a release or master (not on artist/label "
    "searches)",
)
@click.option(
    "--desc", is_flag=True, default=False, help="With --sort: descending order"
)
@click.option("--format", "format_", help="Filter by format")
@click.option("--genre", help="Filter by genre")
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    default=False,
    callback=off_for_json,
    help="Output JSON (a compact projection of what the text view shows); "
    + JSON_ERROR_HELP,
)
@click.option(
    "--full",
    is_flag=True,
    default=False,
    help="With --json: the complete, normalized record instead of the projection",
)
@click.option("--label", help="Filter by label")
@click.option(
    "--limit", type=int, default=DEFAULT_LIMIT, help="Results per page (1-100)"
)
@click.option(
    "--max-requests",
    type=int,
    help="Cap the HTTP sends of a client-side scan, --added-since or the "
    "--owned and --wanted reads (default: no cap)",
)
@click.option(
    "--owned",
    is_flag=True,
    default=False,
    help="Mark each release row with the copies in your own collection "
    "(needs DISCOGS_TOKEN or OAuth)",
)
@click.option(
    "--page",
    type=int,
    help="Page number, from 1 (server-side pages only: --release-type all or "
    "unofficial, artist/label searches)",
)
@click.option(
    "--release-type",
    type=click.Choice(RELEASE_TYPES),
    default="official",
    help="Filter by release type (default: official, a client-side scan)",
)
@click.option(
    "--sort",
    type=click.Choice(["date_added"]),
    help="search release only: server-side order (undocumented by Discogs)",
)
@click.option("--style", help="Filter by style")
@click.option(
    "--title",
    help="Match release titles (artist/label searches: the name)",
)
@click.option(
    "--track",
    help="Match track titles (not on artist/label searches)",
)
@click.option(
    "--wanted",
    is_flag=True,
    default=False,
    help="Mark each release row with whether it is on your own wantlist "
    "(needs DISCOGS_TOKEN or OAuth)",
)
@click.option("--year", help="Filter by year")
@click.pass_obj
def search(
    invocation: Invocation,
    args: tuple[str, ...],
    added_since: datetime | None,
    json_output: bool,
    full: bool,
    after: str | None,
    anv: str | None,
    artist: str | None,
    barcode: str | None,
    catno: str | None,
    country: str | None,
    credit: str | None,
    desc: bool,
    format_: str | None,
    genre: str | None,
    label: str | None,
    limit: int,
    max_requests: int | None,
    owned: bool,
    page: int | None,
    release_type: str,
    sort: str | None,
    style: str | None,
    title: str | None,
    track: str | None,
    year: str | None,
    wanted: bool,
) -> None:
    """Search Discogs database.

    ARGS is [type] query, where type is one of: release, master, artist, label.
    """
    type_filter, query = _parse_type_and_query(args)

    params = _build_search_params(
        query=query,
        type_filter=type_filter,
        anv=anv,
        artist=artist,
        barcode=barcode,
        catno=catno,
        country=country,
        credit=credit,
        format=format_,
        genre=genre,
        label=label,
        style=style,
        title=title,
        track=track,
        year=year,
    )
    if not params.keys() - {"type"}:
        fail(
            invocation,
            ValueError("No search query or filters provided."),
            json_output=json_output,
        )
    typed_error = _typed_filter_error(type_filter, params)
    if typed_error:
        fail(invocation, ValueError(typed_error), json_output=json_output)
    bad_paging = paging_error(limit, page)
    if bad_paging:
        fail(invocation, ValueError(bad_paging), json_output=json_output)
    if added_since is not None:
        clash = _added_since_error(
            type_filter, sort=sort, desc=desc, page=page, after=after
        )
        if clash:
            fail(invocation, ValueError(clash), json_output=json_output)
    if desc and not sort:
        fail(
            invocation,
            ValueError("--desc needs --sort date_added."),
            json_output=json_output,
        )
    if sort and type_filter != "release":
        fail(
            invocation,
            ValueError(
                "--sort works only on release searches: agent-discogs search "
                "release ... --sort date_added. Discogs documents no sort for "
                "search, and date order has only been seen on release results."
            ),
            json_output=json_output,
        )
    # Under Discogs' names, and the sort kept out of `params`, which doubles as
    # the header filters and the footer's flags. A filtered scan keeps the
    # server's order.
    request = {**_request_params(params), **sort_params(sort, desc)}

    # Release-type filtering only applies to release/master searches.
    # Artist and label results never have format metadata, so filtering
    # would scan the whole listing for nothing.
    release_typed = type_filter in (None, "release", "master")
    # Discogs filters unofficial releases itself via `format`, so they page
    # server-side with an exact total. Not alongside `--format`: a repeated
    # `format` is ignored and a combined value matches loosely, so that
    # combination keeps the client-side scan. "Official" has no server
    # filter at all.
    server_unofficial = (
        release_typed and release_type == "unofficial" and "format" not in params
    )
    if server_unofficial:
        request["format"] = UNOFFICIAL
    needs_release_filter = (
        release_typed and release_type != "all" and not server_unofficial
    )

    if full and not json_output:
        fail(invocation, ValueError("--full requires --json."), json_output=False)
    if needs_release_filter and page is not None:
        # Unofficial without --format pages server-side, so dropping it keeps
        # the filter; for official only `all` pages server-side.
        because, escape = (
            (" with --format", "drop --format")
            if release_type == "unofficial"
            else ("", "pass --release-type all")
        )
        fail(
            invocation,
            ValueError(
                "--page is not available while results are filtered client-side "
                f"(--release-type {release_type}{because}). Use the Next page "
                f"command from the previous output, or {escape} for server-side "
                "pages."
            ),
            json_output=json_output,
        )
    if not needs_release_filter and after is not None:
        fail(
            invocation,
            ValueError(
                "--after only continues a client-side filtered search; this search "
                "pages server-side. Use --page instead."
            ),
            json_output=json_output,
        )
    if owned and added_since is not None:
        fail(
            invocation,
            ValueError(
                "--owned cannot be combined with --added-since. Mark a page of "
                "the same search without --added-since, or check a few refs "
                "with: agent-discogs get owned @r... @r..."
            ),
            json_output=json_output,
        )
    if owned and type_filter in ("artist", "label", "master"):
        article = "an" if type_filter == "artist" else "a"
        fail(
            invocation,
            ValueError(
                f"--owned marks release rows, and {article} {type_filter} search "
                "has none: a collection holds releases. Search releases, or list "
                "a master's with: agent-discogs get versions @m... --owned"
            ),
            json_output=json_output,
        )
    if wanted and added_since is not None:
        fail(
            invocation,
            ValueError(
                "--wanted cannot be combined with --added-since. Mark a page of "
                "the same search without --added-since."
            ),
            json_output=json_output,
        )
    if wanted and type_filter in ("artist", "label", "master"):
        article = "an" if type_filter == "artist" else "a"
        fail(
            invocation,
            ValueError(
                f"--wanted marks release rows, and {article} {type_filter} search "
                "has none: a wantlist holds releases. Search releases, or list "
                "a master's with: agent-discogs get versions @m... --wanted"
            ),
            json_output=json_output,
        )
    marks = owned or wanted
    if not (needs_release_filter or added_since or marks) and max_requests is not None:
        fail(
            invocation,
            ValueError(
                "--max-requests caps a client-side filtered scan, --added-since "
                "or the --owned and --wanted reads; this search pages "
                "server-side and sends one request."
            ),
            json_output=json_output,
        )
    bad_cap = max_requests_error(max_requests)
    if bad_cap:
        fail(invocation, ValueError(bad_cap), json_output=json_output)
    if after is not None:
        try:
            parse_cursor(after)
        except ValueError as exc:
            fail(invocation, exc, json_output=json_output)
    mark_features: tuple[tuple[UserFeature, bool], ...] = (
        ("ownership_marks", owned),
        ("wanted_marks", wanted),
    )
    for feature, on in mark_features:
        if on:
            try:
                require_user(invocation, feature)
            # May read the Keychain, which can fail (keychain_error);
            # classify() codes UserRequiredError as auth_required.
            except Exception as exc:  # noqa: BLE001
                fail(invocation, exc, json_output=json_output)

    filters = {k: str(v) for k, v in params.items() if k not in ("q", "type")}
    if added_since is not None:
        if release_type != "official":
            filters["release-type"] = release_type
        ctx = click.get_current_context()
        explicit_limit = ctx.get_parameter_source("limit") not in (
            ParameterSource.DEFAULT,
            ParameterSource.DEFAULT_MAP,
        )
        _search_added_since(
            invocation,
            request,
            since=added_since.date(),
            # Discogs already filtered the unofficial ones by `format`.
            keep=None if release_type == "all" or server_unofficial else release_type,
            limit=limit if explicit_limit else None,
            max_requests=max_requests,
            json_output=json_output,
            full=full,
            query=query,
            filters=filters,
        )
        return

    try:
        listing = functools.partial(invocation.client().search, **request)
        if needs_release_filter:
            keep = _is_unofficial if release_type == "unofficial" else _is_official
            result = fetch_filtered_page(
                invocation.trace,
                listing,
                limit=limit,
                keep=keep,
                cursor=after,
                max_requests=max_requests,
            )
        else:
            result = fetch_page(listing, page=page or 1, per_page=limit)
        ownership = (
            ownership_of(invocation, result, max_requests=max_requests)
            if owned
            else None
        )
        wants = (
            wants_of(
                invocation,
                result,
                earlier=(result.stop, ownership.stop if ownership else None),
                max_requests=max_requests,
            )
            if wanted
            else None
        )
    # classify() maps every exception to a coded, recovery-oriented error, so
    # catching broadly is the point.
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, _SEARCH, json_output=json_output)

    # Rendering is inside the boundary too, so a row the renderers cannot
    # handle is a coded error (an envelope under --json), not a traceback.
    if json_output:
        try:
            document = page_document(result, project_search_result, full=full)
            if ownership is not None:
                mark_rows(document, result.items, ownership)
            if wants is not None:
                mark_rows_with(
                    document, result.items, "wanted", lambda row: wants.wanted(row.id)
                )
                document["wantlist"] = wants.document()
        except Exception as e:  # noqa: BLE001
            fail(invocation, e, _SEARCH, json_output=True)
        dump(document)
        return

    footer_cmd = next_page_cmd(
        ["search"],
        result,
        limit=limit,
        positionals=args,  # as typed: re-parses to the same type and query
        arguments="the search query",
        **filters,
        release_type=release_type if release_type != "official" else None,
        sort=sort,
        desc=desc,
        max_requests=max_requests,
        owned=owned,
        wanted=wanted,
    )

    if release_type != "official" and type_filter in (None, "release", "master"):
        filters["release-type"] = release_type
    if sort:
        filters["sort"] = sort
        filters["order"] = "desc" if desc else "asc"
    try:
        output = format_search_results(
            results=result.items,
            query=query,
            type_filter=type_filter,
            page=result.page,
            total_results=result.total_items,
            next_page_cmd=footer_cmd,
            filters=filters,
            filtered=result.filtered,
            stop=result.stop,
            ownership=ownership,
            wants=wants,
        )
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, _SEARCH, json_output=False)
    print(output)
