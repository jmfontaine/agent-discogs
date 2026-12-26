"""`get collection`, the user's own collection: the listing, the views of
the whole collection (`--count-by`, `--distinct`, `--duplicates`, `--random`,
`--value`) and the flag checks only they use."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from agent_discogs import account
from agent_discogs.client import Invocation
from agent_discogs.collection import (
    ALL_FOLDER,
    CollectionRead,
    CustomField,
    count_records,
    custom_fields,
    draw,
    find_duplicates,
    folder_id,
    folder_names,
    group_copies,
    parse_artist_ref,
    read_whole,
    record_filter,
    records,
    sample_records,
    unread,
    valuation,
)
from agent_discogs.commands.continuation import next_page_cmd
from agent_discogs.commands.get_common import fresh, option_flag
from agent_discogs.commands.get_help import NounHelp
from agent_discogs.formatting import (
    format_collection,
    format_collection_counts,
    format_collection_distinct,
    format_collection_duplicates,
    format_collection_random,
    format_collection_value,
)
from agent_discogs.json_output import Mode, full_dump
from agent_discogs.pagination import (
    MAX_LIMIT,
    ScanStop,
    fetch_filtered_page,
    fetch_page,
    unscanned,
)
from agent_discogs.projections import (
    drop_empty,
    project_distinct,
    project_duplicate,
    project_record,
)

# The flags of a listing page, which a view of the whole collection lacks.
_PAGE_FLAGS = frozenset({"limit", "page", "after", "sort", "desc"})

# The filters, as the messages on what only a scan takes name them.
COLLECTION_FILTER_FLAGS = (
    "--release-type official or unofficial, --format, --genre, --style, "
    "--year, --label, --artist, --artist-ref or --title"
)

# The help of the noun; its rules are what `collection_error()`, and the checks
# `get`'s `_flag_error()` shares between the listings, enforce.
COLLECTION_HELP = NounHelp(
    "The records you own, one row per copy, a page at a time, or one view of the "
    "whole collection.",
    "It takes no REF. Needs a user token or OAuth.",
    (
        "agent-discogs get collection --sort added --desc --limit 20",
        "agent-discogs get collection --genre Jazz --format Vinyl --max-requests 20",
        "agent-discogs get collection --count-by decade",
    ),
    (
        (
            f"The filters are {COLLECTION_FILTER_FLAGS}. With one, the listing is a "
            "client-side scan: go on with --after, not --page."
        ),
        (
            "The views are --count-by, --distinct, --duplicates and --random: one at a "
            "time, with any filter or --folder, never with --limit, --page, --after, "
            "--sort or --desc."
        ),
        "--value goes with no other option but --json and --full.",
        "--top needs --count-by, which takes neither --fields nor --full.",
        "--fields does not go with --json --full.",
        "--max-requests needs a filter, --count-by, --distinct or --duplicates.",
    ),
    metavar="",
)


def collection_error(
    refs: tuple[str, ...],
    *,
    explicit: frozenset[str],
    filters: dict[str, str],
    folder: str | None,
    max_requests: int | None,
    count_by: str | None,
    distinct: str | None,
    duplicates: str | None,
    random_: int | None,
    top: int | None,
    full: bool,
) -> str | None:
    """What `get collection` cannot take: a ref, any other flag with
    --value, two views of the whole collection (--count-by, --distinct,
    --duplicates, --random), a page flag with one, --fields or --json --full
    with --count-by, --top without it or below 1, --random outside 1-100,
    --fields with --json --full, an --artist-ref that names no artist, an
    empty filter (it would match nothing) or folder name, or --max-requests
    without a filter, --count-by, --distinct or --duplicates, which leaves
    no read to cap (`--folder` alone and an unfiltered --random read
    server-side pages)."""
    if refs:
        return "get collection takes no ref: it lists your own collection."
    others = sorted(option_flag(name) for name in explicit - {"value"})
    if "value" in explicit and others:
        return (
            f"--value takes no other get collection flag ({', '.join(others)} "
            "given): it prints your collection's value, not a listing."
        )
    views = [
        flag
        for flag, value in (
            ("--count-by", count_by),
            ("--distinct", distinct),
            ("--duplicates", duplicates),
            ("--random", random_),
        )
        if value is not None
    ]
    if len(views) > 1:
        return (
            f"{' and '.join(views)} each replace the listing with a view of the "
            "whole collection: give only one."
        )
    if count_by is None and "top" in explicit:
        return "--top needs --count-by KEY: it keeps the N largest counts."
    paging = sorted(option_flag(name) for name in explicit & _PAGE_FLAGS)
    if views and paging:
        verb = "draws from" if views[0] == "--random" else "reads"
        return (
            f"{views[0]} {verb} the whole collection, so it takes no --limit, "
            f"--page, --after, --sort or --desc ({', '.join(paging)} given)."
        )
    if count_by is not None and (full or "fields" in explicit):
        flag = "--fields" if "fields" in explicit else "--full"
        return f"--count-by prints counts, not records, so it takes no {flag}."
    if top is not None and top < 1:
        return f"--top must be 1 or more ({top} given)."
    if random_ is not None and not 1 <= random_ <= MAX_LIMIT:
        return f"--random must be between 1 and {MAX_LIMIT} ({random_} given)."
    if full and "fields" in explicit:
        return (
            "--fields does not apply with --json --full: --full prints each "
            "record's notes as Discogs sends them, by field id. Drop --full, "
            "or --fields."
        )
    if "artist-ref" in filters:
        try:
            parse_artist_ref(filters["artist-ref"])
        except ValueError as exc:
            return str(exc)
    empty = [f"--{key}" for key, value in filters.items() if not value.strip()]
    if empty:
        verb = "needs a value" if len(empty) == 1 else "need values"
        return (
            f"{', '.join(empty)} {verb}: a filter matches a whole value, "
            "ignoring case, with * for any run of characters."
        )
    if folder is not None and not folder.strip():
        return (
            "--folder needs a folder name, as get collection prints it (· folder Jazz)."
        )
    reads_whole = count_by or distinct or duplicates
    if max_requests is not None and not filters and not reads_whole:
        return (
            "--max-requests caps a filtered get collection scan or --random "
            f"draw ({COLLECTION_FILTER_FLAGS}) or a --count-by, --distinct or "
            "--duplicates read; get collection alone, or with --folder or "
            "--random alone, reads server-side pages and sends one request per "
            "page."
        )
    return None


def get_collection_value(invocation: Invocation, mode: Mode) -> Any:
    """`get collection --value`: the collection's value in the user's
    currency. `--full` prints the record as Discogs sent it, unparsed."""
    found = valuation(invocation)
    if mode.full:
        return {"currency": found.currency, "value": full_dump(found.record)}
    amounts = found.amounts()
    if mode.json:
        return {"currency": found.currency, **amounts}
    return format_collection_value(found.currency, amounts)


def _cap_spent(invocation: Invocation, max_requests: int | None) -> bool:
    """Whether the command's sends have reached `--max-requests`."""
    return max_requests is not None and invocation.trace.sends >= max_requests


@dataclass(frozen=True)
class _CollectionStart:
    """What a `get collection` handler knows before it reads records: the
    user, the folder list (`{}` when not read), the id of the folder to read
    (None once the cap was spent after the username: nothing will be read)
    and the custom fields (None when not read)."""

    user: Any
    names: dict[int, str]
    folder: int | None
    fields: dict[int, CustomField] | None


def _prepare_collection(
    invocation: Invocation,
    *,
    folder: str | None,
    names: bool,
    fields: bool,
    max_requests: int | None,
) -> _CollectionStart:
    """The steps every `get collection` handler takes before its read.

    The username, the folder list and the fields list go before the
    records, the way a header does, so --max-requests counts them first.
    The folder list is read to name each copy's folder (`names`) or to
    resolve `folder`; the fields list with `fields`, after it, while the cap
    allows. Once the cap is spent after the username, neither: there is no
    row to name and no folder to resolve, and the folder id is None, as
    nothing will be read.
    """
    user = account.user(invocation)
    if _cap_spent(invocation, max_requests):
        return _CollectionStart(user, {}, None, None)
    found = folder_names(invocation, user) if names or folder is not None else {}
    read_folder = ALL_FOLDER if folder is None else folder_id(found, folder)
    custom = (
        custom_fields(invocation, user)
        if fields and not _cap_spent(invocation, max_requests)
        else None
    )
    return _CollectionStart(user, found, read_folder, custom)


def _read_collection(
    invocation: Invocation,
    start: _CollectionStart,
    filters: dict[str, str],
    *,
    max_requests: int | None,
) -> tuple[list[Any], CollectionRead]:
    """The whole folder `start` names, read for a view of the collection
    (`--count-by`, `--distinct`, `--duplicates`, a filtered `--random`), and
    the records of it the filters keep. The filters apply after the read, which keeps
    every record, so the scan's kept count is its rows fetched; nothing is
    read once the cap was spent before it."""
    if start.folder is None:
        read = unread(ScanStop("max_requests", max_requests=max_requests))
    else:
        listing = records(start.user, folder=start.folder)
        read = read_whole(invocation.trace, listing, max_requests=max_requests)
    keep = record_filter(filters)
    return [record for record in read.records if keep is None or keep(record)], read


def get_collection(
    invocation: Invocation,
    *,
    page: int | None,
    limit: int,
    after: str | None,
    filters: dict[str, str],
    folder: str | None,
    fields: bool,
    sort: str | None,
    desc: bool,
    max_requests: int | None,
    mode: Mode,
) -> Any:
    """The user's collection, or with `folder` one folder of it, one row
    per copy: server-side pages, or with a filter a client-side scan of
    100-record pages. With `fields`, each row names the copy's notes."""
    # --full names folders by id, so it reads the list only to resolve
    # --folder; the fields list follows it, also counted by --max-requests.
    start = _prepare_collection(
        invocation,
        folder=folder,
        names=not mode.full,
        fields=fields,
        max_requests=max_requests,
    )
    keep = record_filter(filters)
    if start.folder is None:
        # Only a scan takes --max-requests; it continues where it was asked.
        result = unscanned(after, ScanStop("max_requests", max_requests=max_requests))
    else:
        listing = records(start.user, folder=start.folder, sort=sort, desc=desc)
        if keep:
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
    names, custom = start.names, start.fields

    if mode.json:
        return mode.page(result, lambda record: project_record(record, names, custom))

    footer_cmd = next_page_cmd(
        ["get", "collection"],
        result,
        limit=limit,
        folder=folder,
        fields=fields,
        release_type=filters.get("release-type"),
        format=filters.get("format"),
        genre=filters.get("genre"),
        style=filters.get("style"),
        year=filters.get("year"),
        label=filters.get("label"),
        artist=filters.get("artist"),
        artist_ref=filters.get("artist-ref"),
        title=filters.get("title"),
        sort=sort,
        desc=desc,
        max_requests=max_requests,
    )
    shown = {"folder": folder, **filters} if folder is not None else filters
    return format_collection(
        result.items,
        account.username(invocation),
        result.page,
        result.total_items,
        footer_cmd,
        folders=names,
        fields=custom,
        filters=shown,
        filtered=result.filtered,
        stop=result.stop,
        header_resent=fresh(),
    )


def get_collection_counts(
    invocation: Invocation,
    *,
    key: str,
    top: int | None,
    filters: dict[str, str],
    folder: str | None,
    max_requests: int | None,
    mode: Mode,
) -> Any:
    """`get collection --count-by`: how many records have each value of
    `key`, from one read of the whole collection, or of `folder`, 100
    records a request, unsorted (the pages `--owned` reads). Only the records
    the filters keep are counted; a read `--max-requests` or a 429 stopped
    gives the counts of the part read, flagged incomplete."""
    # Nothing printed names a folder: the list is read only for --folder.
    start = _prepare_collection(
        invocation, folder=folder, names=False, fields=False, max_requests=max_requests
    )
    kept, read = _read_collection(invocation, start, filters, max_requests=max_requests)
    counts = count_records(kept, key)
    if mode.json:
        return {
            "count_by": key,
            "records": counts.records,
            "without_value": counts.without_value,
            "distinct": len(counts.groups),
            "counts": [
                drop_empty({"value": g.value, "ref": g.ref, "count": g.count})
                for g in counts.groups[:top]
            ],
            "collection": read.document(),
        }
    shown = {"folder": folder, **filters} if folder is not None else filters
    return format_collection_counts(
        account.username(invocation), key, counts, read, filters=shown, top=top
    )


def get_collection_groups(
    invocation: Invocation,
    *,
    view: Literal["distinct", "duplicates"],
    kind: str,
    filters: dict[str, str],
    folder: str | None,
    fields: bool,
    max_requests: int | None,
    mode: Mode,
) -> Any:
    """`get collection --distinct` or `--duplicates` (`view`): every release,
    or master (`kind`), once, or only those owned more than once, from one
    read of the whole collection, or of `folder`, 100 records a request,
    unsorted (the pages `--owned` reads). Only the records the filters keep
    are grouped; a read `--max-requests` or a 429 stopped gives the groups of
    the part read, flagged incomplete."""
    # As the listing: --full names folders by id, and --fields reads the
    # fields list after the folder list, both counted by --max-requests.
    start = _prepare_collection(
        invocation,
        folder=folder,
        names=not mode.full,
        fields=fields,
        max_requests=max_requests,
    )
    names, custom = start.names, start.fields
    kept, read = _read_collection(invocation, start, filters, max_requests=max_requests)
    distinct = view == "distinct"
    found = group_copies(kept, kind) if distinct else find_duplicates(kept, kind)
    if mode.json:
        document: dict[str, Any] = {view: kind}
        if mode.full:
            document["groups"] = [
                {
                    "ref": group.ref,
                    "instances": [full_dump(r) for r in group.records],
                }
                for group in found.groups
            ]
        else:
            project = project_distinct if distinct else project_duplicate
            document["groups"] = [
                project(group, kind, names, custom) for group in found.groups
            ]
        document["records"] = found.records
        if kind == "master":
            document["without_master"] = found.without_master
        document["collection"] = read.document()
        return document
    shown = {"folder": folder, **filters} if folder is not None else filters
    render = format_collection_distinct if distinct else format_collection_duplicates
    return render(
        account.username(invocation),
        kind,
        found,
        read,
        folders=names,
        fields=custom,
        filters=shown,
    )


def get_collection_random(
    invocation: Invocation,
    *,
    count: int,
    filters: dict[str, str],
    folder: str | None,
    fields: bool,
    max_requests: int | None,
    mode: Mode,
) -> Any:
    """`get collection --random N`: N records drawn at random from the
    collection, or `folder`, in collection order. Unfiltered, page 1 gives
    the size and only the pages that hold a pick are read; with a filter the
    whole folder is read (a cap or a 429 stopping it draws from the part
    read) and the draw is taken from the records the filters keep."""
    # As the listing: --full names folders by id, and --fields reads the
    # fields list after the folder list, both counted by --max-requests.
    start = _prepare_collection(
        invocation,
        folder=folder,
        names=not mode.full,
        fields=fields,
        max_requests=max_requests,
    )
    names, custom = start.names, start.fields
    read = None
    # Only a filtered draw takes --max-requests, so an unfiltered one always
    # has a folder to read.
    if not filters and start.folder is not None:
        listing = records(start.user, folder=start.folder)
        population, picked = sample_records(listing, count)
    else:
        kept, read = _read_collection(
            invocation, start, filters, max_requests=max_requests
        )
        population = len(kept)
        picked = [kept[position] for position in draw(population, count)]
    if mode.json:
        document: dict[str, Any] = {
            "random": {"requested": count, "population": population},
            "results": [full_dump(record) for record in picked]
            if mode.full
            else [project_record(record, names, custom) for record in picked],
        }
        if read is not None:
            document["collection"] = read.document()
        return document
    shown = {"folder": folder, **filters} if folder is not None else filters
    return format_collection_random(
        account.username(invocation),
        picked,
        count,
        population,
        read,
        folders=names,
        fields=custom,
        filters=shown,
    )
