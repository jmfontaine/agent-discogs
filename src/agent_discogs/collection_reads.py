"""Browsing, counting, grouping and sampling the user's collection, for `get
collection` or any other caller.

Each operation checks its arguments before any request and returns records
already read, with what the caller asked for to name what they hold: the
folders (`names`) and the custom fields (`fields`), which Discogs lists on
their own, one request each. A record names both by id, so a caller that
shows neither asks for neither. The username, the folder list and the fields
list are read before the records, so `max_requests` counts them first: like
every scan's, it caps the sends of the whole invocation.

A read a cap or a 429 stopped keeps the records it has and says so (`stop`):
what it does not hold may still be in the collection. The value of the whole
collection is `collection.valuation()`, and whether the user owns given
releases `collection.copies()` and `collection.master_copies()`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from agent_discogs import account
from agent_discogs.collection import (
    ALL_FOLDER,
    COPY_KINDS,
    COUNT_KEYS,
    RECORD_SORTS,
    CollectionRead,
    CopyGroups,
    Counts,
    CustomField,
    count_records,
    custom_fields,
    draw,
    find_duplicates,
    folder_id,
    folder_names,
    group_copies,
    read_whole,
    record_filter,
    records,
    sample_records,
    unread,
)
from agent_discogs.pagination import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    PageResult,
    ScanStop,
    check_listing,
    check_sort,
    fetch_filtered_page,
    fetch_page,
    max_requests_error,
    unscanned,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_discogs.client import Invocation


@dataclass(frozen=True)
class _Labels:
    """Whose collection was read (None when the cap was spent before this
    operation), and the names of what its records hold by id: the folders
    (`{}` when not read) and the custom fields (None when not read, as when
    the cap was spent before them)."""

    username: str | None
    folders: dict[int, str]
    fields: dict[int, CustomField] | None


@dataclass(frozen=True)
class RecordListing(_Labels):
    """One page of a folder's records, one per copy."""

    page: PageResult


@dataclass(frozen=True)
class RecordCounts(_Labels):
    """The records counted by a key, in what was `read` of the folder."""

    counts: Counts
    read: CollectionRead


@dataclass(frozen=True)
class RecordGroups(_Labels):
    """The copies grouped by release or master, in what was `read` of the
    folder."""

    found: CopyGroups
    read: CollectionRead


@dataclass(frozen=True)
class RecordSample(_Labels):
    """The `records` drawn from the `population` of the folder, or of what a
    filter kept of the part `read`: None without a filter, where only page 1,
    for the population, and the other pages that hold a pick are read."""

    records: list[Any]
    population: int
    read: CollectionRead | None


@dataclass(frozen=True)
class _Start:
    """What an operation knows before it reads records: the fields of its
    `_Labels`, the user, and the id of the folder to read, None once the cap
    was spent, on the username or before it: nothing more is read."""

    labels: tuple[str | None, dict[int, str], dict[int, CustomField] | None]
    user: Any
    folder: int | None


def _check(
    filters: dict[str, str] | None,
    folder: str | None,
    max_requests: int | None,
    *,
    whole: bool,
) -> Callable[[Any], bool] | None:
    """The predicate of `filters`, once what every operation takes is checked.
    Only one that reads a `whole` folder has reads for a cap to stop."""
    if folder is not None and not folder.strip():
        raise ValueError("the folder name is blank")
    if problem := max_requests_error(max_requests):
        raise ValueError(problem)
    if max_requests is not None and not (whole or filters):
        raise ValueError(
            "a request cap is for a read of the whole folder: without a filter, "
            "one page of it, or a draw from it, has nothing to stop"
        )
    return record_filter(filters or {})


def _start(
    invocation: Invocation,
    *,
    folder: str | None,
    names: bool,
    fields: bool,
    max_requests: int | None,
) -> _Start:
    """The steps every operation takes before its records, each while the cap
    allows. The folder list is read to name each copy's folder (`names`) or to
    resolve `folder`, the fields list with `fields`, after it. Once the cap is
    spent on the username, neither: there is no row to name and no folder to
    resolve."""
    account.connect(invocation, "collection")
    trace = invocation.trace
    if trace.spent(max_requests):
        return _Start((None, {}, None), None, None)
    user = account.user(invocation)
    username = account.username(invocation)
    if trace.spent(max_requests):
        return _Start((username, {}, None), user, None)
    found: dict[int, str] = {}
    if names or folder is not None:
        found = folder_names(invocation, user, required=True)
    read_folder = ALL_FOLDER if folder is None else folder_id(found, folder)
    custom = (
        custom_fields(invocation, user)
        if fields and not trace.spent(max_requests)
        else None
    )
    return _Start((username, found, custom), user, read_folder)


def _read(
    invocation: Invocation, start: _Start, *, max_requests: int | None
) -> CollectionRead:
    """The whole folder of `start`, every record kept, so the scan's kept count
    is its rows fetched; the filters apply after it."""
    if start.folder is None:
        return unread(ScanStop("max_requests", max_requests=max_requests))
    listing = records(start.user, folder=start.folder)
    return read_whole(invocation.trace, listing, max_requests=max_requests)


def _kept(read: CollectionRead, keep: Callable[[Any], bool] | None) -> list[Any]:
    return [record for record in read.records if keep is None or keep(record)]


def read_records(
    invocation: Invocation,
    *,
    page: int | None = None,
    limit: int = DEFAULT_LIMIT,
    after: str | None = None,
    filters: dict[str, str] | None = None,
    folder: str | None = None,
    sort: str | None = None,
    desc: bool = False,
    names: bool = False,
    fields: bool = False,
    max_requests: int | None = None,
) -> RecordListing:
    """One page of the collection, or of the folder named `folder`, in the
    order of `sort` (`collection.RECORD_SORTS`), which Discogs applies. With
    `filters` (`collection.record_filter()`) it is a client-side scan, which
    takes `max_requests` and continues from a cursor (`after`), not by
    `page`."""
    check_listing(limit, page, after, scan=bool(filters))
    check_sort(sort, RECORD_SORTS, desc=desc)
    keep = _check(filters, folder, max_requests, whole=False)
    start = _start(
        invocation, folder=folder, names=names, fields=fields, max_requests=max_requests
    )
    if start.folder is None:
        # Only a scan takes a cap; it continues where it was asked to start.
        stop = ScanStop("max_requests", max_requests=max_requests)
        return RecordListing(*start.labels, unscanned(after, stop))
    listing = records(start.user, folder=start.folder, sort=sort, desc=desc)
    if keep is None:
        result = fetch_page(listing, page=page or 1, per_page=limit)
    else:
        result = fetch_filtered_page(
            invocation.trace,
            listing,
            limit=limit,
            keep=keep,
            cursor=after,
            max_requests=max_requests,
        )
    return RecordListing(*start.labels, result)


def read_counts(
    invocation: Invocation,
    key: str,
    *,
    filters: dict[str, str] | None = None,
    folder: str | None = None,
    max_requests: int | None = None,
) -> RecordCounts:
    """How many of the records the `filters` keep have each value of `key`
    (`collection.COUNT_KEYS`), from one read of the whole collection, or of
    `folder`, 100 records a request. A read a cap or a 429 stopped gives the
    counts of its part."""
    if key not in COUNT_KEYS:
        raise ValueError(f"unknown key {key!r}: count by {', '.join(COUNT_KEYS)}")
    keep = _check(filters, folder, max_requests, whole=True)
    start = _start(
        invocation, folder=folder, names=False, fields=False, max_requests=max_requests
    )
    read = _read(invocation, start, max_requests=max_requests)
    return RecordCounts(*start.labels, count_records(_kept(read, keep), key), read)


def read_groups(
    invocation: Invocation,
    kind: str,
    *,
    view: Literal["distinct", "duplicates"] = "distinct",
    filters: dict[str, str] | None = None,
    folder: str | None = None,
    names: bool = False,
    fields: bool = False,
    max_requests: int | None = None,
) -> RecordGroups:
    """The records the `filters` keep, by release or master (`kind`): each of
    them once (`distinct`), or only those owned more than once (`duplicates`),
    every copy kept, from one read as `read_counts()` makes."""
    if kind not in COPY_KINDS:
        raise ValueError(f"cannot group copies by {kind!r}: use release or master")
    if view not in ("distinct", "duplicates"):
        raise ValueError(f"unknown view {view!r}: use distinct or duplicates")
    keep = _check(filters, folder, max_requests, whole=True)
    start = _start(
        invocation, folder=folder, names=names, fields=fields, max_requests=max_requests
    )
    read = _read(invocation, start, max_requests=max_requests)
    group = group_copies if view == "distinct" else find_duplicates
    return RecordGroups(*start.labels, group(_kept(read, keep), kind), read)


def read_sample(
    invocation: Invocation,
    count: int,
    *,
    filters: dict[str, str] | None = None,
    folder: str | None = None,
    names: bool = False,
    fields: bool = False,
    max_requests: int | None = None,
) -> RecordSample:
    """`count` records drawn at random from the collection, or `folder`, in
    collection order. Unfiltered, page 1 gives the size and only the pages that
    hold a pick are read; with `filters` the whole folder is read and the draw
    is from the records they keep, of the part read when a cap or a 429 stopped
    it."""
    if not 1 <= count <= MAX_LIMIT:
        raise ValueError(f"cannot draw {count} records: draw 1 to {MAX_LIMIT}")
    keep = _check(filters, folder, max_requests, whole=False)
    start = _start(
        invocation, folder=folder, names=names, fields=fields, max_requests=max_requests
    )
    # Only a filtered draw takes a cap, so an unfiltered one always has a
    # folder to read.
    if keep is None and start.folder is not None:
        listing = records(start.user, folder=start.folder)
        population, picked = sample_records(listing, count)
        return RecordSample(*start.labels, picked, population, None)
    read = _read(invocation, start, max_requests=max_requests)
    kept = _kept(read, keep)
    picked = [kept[position] for position in draw(len(kept), count)]
    return RecordSample(*start.labels, picked, len(kept), read)
