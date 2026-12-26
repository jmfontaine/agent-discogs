"""Search command handler: `searches.run_search()` searches, this module
parses the arguments, words what they get wrong and shows the result."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any, Literal

import click
from click.core import ParameterSource

from agent_discogs.collection import mark_rows, mark_rows_with
from agent_discogs.commands.continuation import next_page_cmd
from agent_discogs.config import RELEASE_TYPES
from agent_discogs.error_view import JSON_ERROR_HELP, fail
from agent_discogs.errors import Entity
from agent_discogs.formatting import format_added_releases, format_search_results
from agent_discogs.json_output import dump, full_dump, page_document
from agent_discogs.pagination import DEFAULT_LIMIT
from agent_discogs.projections import (
    project_added_release,
    project_boundary,
    project_search_result,
)
from agent_discogs.searches import (
    SEARCH_TYPES,
    AddedReleases,
    InvalidSearchError,
    Search,
    SearchFilters,
    SearchPage,
    check_terms,
    run_search,
)
from agent_discogs.style import off_for_json

if TYPE_CHECKING:
    from datetime import datetime

    from agent_discogs.client import Invocation
    from agent_discogs.searches import ReleaseType, SearchType

# What a failed search names as missing.
_SEARCH = Entity("search")

# What a filter that some types lack matches, and the type to search instead.
_TYPED_FILTERS = {
    "credit": ("the credits of releases and masters", "release"),
    "track": ("the track titles of releases and masters", "release"),
    "anv": ("artist name variations", "artist"),
}

# A mark's advice next to --added-since, and what holds releases.
_MARKS = {
    "owned": (
        ", or check a few refs with: agent-discogs get owned @r... @r...",
        "a collection",
    ),
    "wanted": (".", "a wantlist"),
}


def _parse_type_and_query(args: tuple[str, ...]) -> tuple[SearchType | None, str]:
    """Extract optional type filter and query from positional args.

    If the first word matches a known type, treat it as the type filter.
    Everything else is the query, stripped so a blank one counts as none.
    """
    first = args[0].lower() if args else None
    kind = next((known for known in SEARCH_TYPES if known == first), None)
    return kind, " ".join(args if kind is None else args[1:]).strip()


def _complete_type(
    ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    """Tab offers a type word only for the first positional; anything else
    there is free query text, so it gets no suggestions."""
    # ctx.args holds the words typed before an option click could not parse.
    if ctx.params.get("args") or ctx.args:
        return []
    return [t for t in SEARCH_TYPES if t.startswith(incomplete)]


def _problem(error: InvalidSearchError, search: Search) -> str:
    """What `error` says about the arguments that made `search`."""
    name = error.inputs[0]
    kind = f"{'an' if search.type == 'artist' else 'a'} {search.type}"
    match error.problem:
        case "no_terms":
            return "No search query or filters provided."
        case "filter_type":
            matches, suited = _TYPED_FILTERS[name]
            return (
                f"--{name} matches {matches}; {kind} search has none. Search "
                f'{suited}s: agent-discogs search {suited} --{name} "..."'
            )
        case "added_since_type":
            return (
                "--added-since works only on release searches: agent-discogs search "
                "release ... --added-since YYYY-MM-DD."
            )
        case "added_since_order":
            flags = ("after" if name == "cursor" else name for name in error.inputs)
            return (
                f"--added-since cannot be combined with --{', --'.join(flags)}: it "
                "orders the results itself, newest first, and returns the whole "
                "window at once."
            )
        case "desc_without_sort":
            return "--desc needs --sort date_added."
        case "sort_type":
            return (
                "--sort works only on release searches: agent-discogs search "
                "release ... --sort date_added. Discogs documents no sort for "
                "search, and date order has only been seen on release results."
            )
        case "page_of_scan":
            # Unofficial without --format pages server-side, so dropping it
            # keeps the filter; for official only `all` pages server-side.
            because, escape = (
                (" with --format", "drop --format")
                if search.release_type == "unofficial"
                else ("", "pass --release-type all")
            )
            return (
                "--page is not available while results are filtered client-side "
                f"(--release-type {search.release_type}{because}). Use the Next "
                f"page command from the previous output, or {escape} for "
                "server-side pages."
            )
        case "cursor_without_scan":
            return (
                "--after only continues a client-side filtered search; this search "
                "pages server-side. Use --page instead."
            )
        case "marks_by_date":
            return (
                f"--{name} cannot be combined with --added-since. Mark a page of "
                f"the same search without --added-since{_MARKS[name][0]}"
            )
        case "marks_type":
            return (
                f"--{name} marks release rows, and {kind} search has none: "
                f"{_MARKS[name][1]} holds releases. Search releases, or list a "
                f"master's with: agent-discogs get versions @m... --{name}"
            )
        case "nothing_to_cap":
            return (
                "--max-requests caps a client-side filtered scan, --added-since "
                "or the --owned and --wanted reads; this search pages "
                "server-side and sends one request."
            )


def _page_document(found: SearchPage, *, full: bool) -> dict[str, Any]:
    items = found.listing.items
    document = page_document(found.listing, project_search_result, full=full)
    if found.ownership is not None:
        mark_rows(document, items, found.ownership)
    if (wants := found.wants) is not None:
        mark_rows_with(document, items, "wanted", lambda row: wants.wanted(row.id))
        document["wantlist"] = wants.document()
    return document


def _page_text(
    found: SearchPage, search: Search, *, limit: int, args: tuple[str, ...]
) -> str:
    """`args` are the positional arguments as typed, which the continuation
    repeats, with `limit` when it is not the default."""
    listing, filters = found.listing, search.filters.given()
    release_type = search.release_type if search.release_type != "official" else None
    footer_cmd = next_page_cmd(
        ["search"],
        listing,
        limit=limit,
        positionals=args,  # re-parses to the same type and query
        arguments="the search query",
        **filters,
        release_type=release_type,
        sort=search.sort,
        desc=search.desc,
        max_requests=search.max_requests,
        owned=search.owned,
        wanted=search.wanted,
    )
    if release_type and search.finds_releases:
        filters["release-type"] = release_type
    if search.sort:
        filters["sort"] = search.sort
        filters["order"] = "desc" if search.desc else "asc"
    return format_search_results(
        results=listing.items,
        query=search.query,
        type_filter=search.type,
        page=listing.page,
        total_results=listing.total_items,
        next_page_cmd=footer_cmd,
        filters=filters,
        filtered=listing.filtered,
        stop=listing.stop,
        ownership=found.ownership,
        wants=found.wants,
    )


def _added_document(found: AddedReleases, *, full: bool) -> dict[str, Any]:
    document: dict[str, Any] = {"complete": found.complete, "total": found.total}
    if found.boundary is not None:
        document["boundary"] = project_boundary(found.boundary)
    document["results"] = [
        full_dump(r) if full else project_added_release(r) for r in found.releases
    ]
    return document


def _added_text(found: AddedReleases, search: Search, *, since: str) -> str:
    filters = search.filters.given()
    if search.release_type != "official":
        filters["release-type"] = search.release_type
    return format_added_releases(
        found.releases,
        query=search.query,
        filters=filters,
        since=since,
        total=found.total,
        complete=found.complete,
        boundary=found.boundary,
        max_requests=search.max_requests,
    )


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
    desc: bool,
    format_: str | None,
    limit: int,
    max_requests: int | None,
    owned: bool,
    page: int | None,
    release_type: ReleaseType,
    sort: Literal["date_added"] | None,
    wanted: bool,
    **filters: str | None,
) -> None:
    """Search Discogs database.

    ARGS is [type] query, where type is one of: release, master, artist, label.
    """
    kind, query = _parse_type_and_query(args)
    since = None if added_since is None else added_since.date()
    asked = Search(
        query=query,
        type=kind,
        filters=SearchFilters(format=format_, **filters),
        release_type=release_type,
        sort=sort,
        desc=desc,
        added_since=since,
        limit=limit,
        page=page,
        cursor=after,
        max_requests=max_requests,
        owned=owned,
        wanted=wanted,
    )
    try:
        # What is searched for is checked before --full, how it is read after.
        check_terms(asked)
        if full and not json_output:
            fail(invocation, ValueError("--full requires --json."), json_output=False)
        source = click.get_current_context().get_parameter_source("limit")
        if since is not None and source in (
            ParameterSource.DEFAULT,
            ParameterSource.DEFAULT_MAP,
        ):
            # By date, only a --limit that was typed cuts the rows.
            asked = replace(asked, limit=None)
        found = run_search(invocation, asked)
    except InvalidSearchError as e:
        fail(invocation, ValueError(_problem(e, asked)), json_output=json_output)
    # classify() maps every exception to a coded, recovery-oriented error, so
    # catching broadly is the point.
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, _SEARCH, json_output=json_output)

    # Rendering is inside the boundary too, so a row the renderers cannot
    # handle is a coded error (an envelope under --json), not a traceback.
    try:
        if isinstance(found, AddedReleases):
            output = (
                _added_document(found, full=full)
                if json_output
                else _added_text(found, asked, since=str(since))
            )
        elif json_output:
            output = _page_document(found, full=full)
        else:
            output = _page_text(found, asked, limit=limit, args=args)
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, _SEARCH, json_output=json_output)
    if isinstance(output, str):
        print(output)
    else:
        dump(output)
