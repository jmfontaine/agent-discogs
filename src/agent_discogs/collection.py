"""The authenticated user's collection: its records, which releases they
own, how many copies, in which folders.

`--owned` on `get versions` and `get releases` reads each row's own count
(`user_stat()`, as `--wanted` reads its want count): Discogs sends it on
those listings. On `search` and `get inventory`, whose rows carry no
reliable one, it reads the whole "All"
folder once per invocation through the filtered-scan machinery
(`fetch_filtered_page`, keeping every row), so `--max-requests` and a 429
stop it the way they stop any scan, and matches list rows against it. `get
owned` asks about one release at a time, and answers a master from that
same read, matching each record's master id. `get collection` lists the
same folder, or with `--folder` another one (`records()`), a page at a time
or, with a filter (`record_filter()`), through a scan; with `--fields` it
names each copy's notes and custom fields (`custom_fields()`,
`field_values()`).
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import random
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from discogs_sdk import RateLimitError, RequestBudgetExhaustedError

from agent_discogs import account, rows
from agent_discogs.config import UNOFFICIAL
from agent_discogs.inventory import short_grade
from agent_discogs.pagination import (
    MAX_LIMIT,
    Listing,
    PageResult,
    ScanStop,
    check_filters,
    fetch_filtered_page,
    fetch_page,
    keep_all,
    rate_limited_stop,
    sort_params,
)
from agent_discogs.refs import make_ref

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_discogs.client import Invocation
    from agent_discogs.trace import Trace

# The folder every collection has, holding every record of the others.
ALL_FOLDER = 0

# The orders Discogs lists a folder's records in.
RECORD_SORTS = (
    "label",
    "artist",
    "title",
    "catno",
    "format",
    "rating",
    "added",
    "year",
)

# The collection value's amounts, in the order every view gives them.
_AMOUNTS = ("minimum", "median", "maximum")


@dataclass(frozen=True)
class Valuation:
    """The user's collection value: Discogs' record and the ISO code of the
    user's currency, which the record's formatted amounts are in."""

    currency: str
    record: Any

    def amounts(self) -> dict[str, float]:
        """Each amount as a number, parsed out of the string Discogs sent
        (`"€1.250,00"`); one it cannot read raises `UnknownFormatError`."""
        return {
            name: account.amount(
                getattr(self.record, name), f"the collection value's {name}"
            )
            for name in _AMOUNTS
        }


def valuation(
    invocation: Invocation,
    *,
    folder: str | None = None,
    filters: dict[str, str] | None = None,
) -> Valuation:
    """The user's collection value and currency: the username, the profile
    (`GET /users/{username}`, for its currency code), then the value (`GET
    .../collection/value`). Discogs values the whole collection only, so a
    `folder` or `filters` is refused before any request: the value would not
    be theirs."""
    if folder is not None or filters:
        raise ValueError(
            "Discogs values the whole collection, not one folder or a filtered part"
        )
    account.connect(invocation, "collection")
    user = account.user(invocation)
    currency = account.currency(user)
    record = user.collection.value.get()
    # A lazy proxy: reading a field sends the request.
    _ = record.minimum
    return Valuation(currency, record)


def records(
    user: Any,
    *,
    folder: int = ALL_FOLDER,
    sort: str | None = None,
    desc: bool = False,
) -> Listing:
    """The records of one of the user's folders, by default the "All"
    folder, every record, in `sort` order (Discogs' own without one). `get
    collection` and the `--owned` read both list the "All" folder here, so
    without `--sort` they send the same requests and share their cache
    entries."""
    return functools.partial(
        user.collection.folders.get(folder).releases.list,
        **sort_params(sort, desc),
    )


class FolderNameError(ValueError):
    """A name that is no folder's of the user, or, when `ambiguous`, several
    folders'. `folders` are the ones to choose from: the names of all of them,
    or those the name fits, each with its id."""

    def __init__(self, message: str, folders: list[str], *, ambiguous: bool) -> None:
        super().__init__(message)
        self.folders: tuple[str, ...] = tuple(folders)
        self.ambiguous: bool = ambiguous


def folder_id(names: dict[int, str], name: str) -> int:
    """The id of the folder `name` names in `names` (the folder list), any
    case. No folder, or more than one, by that name raises `FolderNameError`."""
    wanted = name.casefold()
    found = [(i, folder) for i, folder in names.items() if folder.casefold() == wanted]
    if not found:
        listed = list(names.values())
        raise FolderNameError(
            f'--folder "{name}" matches no folder. Your folders: {", ".join(listed)}.',
            listed,
            ambiguous=False,
        )
    if len(found) > 1:
        both = [f"{folder} (id {i})" for i, folder in found]
        raise FolderNameError(
            f'--folder "{name}" matches more than one folder: {", ".join(both)}.',
            both,
            ambiguous=True,
        )
    return found[0][0]


def matcher(pattern: str) -> Callable[[str], bool]:
    """Whether a value matches `pattern`, as every `get collection` filter
    but `--release-type` and `--artist-ref` matches: the whole value,
    ignoring case (`str.casefold`), with `*` for any run of characters (none
    included). `\\` makes the next character literal (`\\*`, `\\\\`); a
    trailing lone `\\` is a backslash. Nothing else is special: `?`, `[` and
    regular-expression characters are literal.

    The pattern is split at each unescaped `*` into pieces, matched in
    order: the value starts with the first and ends with the last, and each
    other piece is found, at its earliest, between the end of the one before
    and the last piece. A later match would only leave less room for the
    rest, so nothing is retried, and a value costs at most its length times
    the pattern's, however many `*` there are."""
    pieces: list[str] = []
    literal: list[str] = []
    chars = iter(pattern)
    for char in chars:
        if char == "\\":
            literal.append(next(chars, "\\"))
        elif char == "*":
            pieces.append("".join(literal).casefold())
            literal = []
        else:
            literal.append(char)
    pieces.append("".join(literal).casefold())
    if len(pieces) == 1:
        whole = pieces[0]
        return lambda value: value.casefold() == whole
    first, *inner, last = pieces
    middle = [piece for piece in inner if piece]

    def match(value: str) -> bool:
        value = value.casefold()
        end = len(value) - len(last)
        if end < len(first) or not value.startswith(first):
            return False
        if not value.endswith(last):
            return False
        start = len(first)
        for piece in middle:
            found = value.find(piece, start, end)
            if found < 0:
                return False
            start = found + len(piece)
        return True

    return match


def _record_values(record: Any) -> dict[str, list[str]]:
    """What each `get collection` pattern filter matches on a record: its format
    names and descriptions, genres, styles, label names, year (as decimal
    text), credited artist names and title."""
    release = getattr(record, "basic_information", None)
    formats = getattr(release, "formats", None) or []
    year = getattr(release, "year", None)
    title = getattr(release, "title", None)
    values = {
        "format": [
            value for f in formats for value in (f.name, *(f.descriptions or []))
        ],
        "genre": getattr(release, "genres", None) or [],
        "style": getattr(release, "styles", None) or [],
        "label": [label.name for label in getattr(release, "labels", None) or []],
        "year": [str(year)] if year else [],
        "artist": [a.name for a in getattr(release, "artists", None) or []],
        "title": [title] if title else [],
    }
    return {key: [v for v in found if v] for key, found in values.items()}


def is_unofficial(release: Any) -> bool:
    """Whether a release is tagged "Unofficial Release", as bootlegs,
    counterfeits and pirates are. Discogs files the tag among a format's
    descriptions, the ones a search result flattens into its `format` list.
    "Partially Unofficial" is another description: it counts as official."""
    return any(
        UNOFFICIAL in (f.descriptions or []) or f.text == UNOFFICIAL
        for f in getattr(release, "formats", None) or []
    )


def parse_artist_ref(text: str) -> int:
    """The artist id `--artist-ref` names, as a ref (`@a3857`) or bare
    (`3857`); anything else raises `ValueError`. ASCII digits only, so `int()`
    never reads another script's digits."""
    found = re.fullmatch(r"(?:@a)?0*([1-9][0-9]*)", text)
    if found is None:
        raise ValueError(
            "--artist-ref takes one artist ref or ID, such as @a3857 or 3857 "
            f'("{text}" given).'
        )
    return int(found[1])


# The filters of `record_filter()` that match a pattern (`_record_values()`).
_PATTERNS = ("format", "genre", "style", "label", "year", "artist", "title")


def record_filter(filters: dict[str, str]) -> Callable[[Any], bool] | None:
    """The `keep` predicate of a filtered `get collection`, or None without a
    filter. A record is kept when every filter keeps it. `filters` maps
    `format`, `genre`, `style`, `label`, `year`, `artist` or `title` to a
    pattern one of the record's values must match (`matcher()`),
    `release-type` to `official` or `unofficial` (`is_unofficial()`), and
    `artist-ref` to the artist whose id one of the release's artists must
    have (`parse_artist_ref()`); a track's artists are not on a record.
    Another filter, a blank value, another release type or an artist ref that
    is none is a `ValueError`."""
    if not filters:
        return None
    check_filters(filters)
    patterns = dict(filters)
    release_type = patterns.pop("release-type", None)
    if release_type not in (None, "official", "unofficial"):
        raise ValueError(f"unknown release type {release_type!r}")
    artist_ref = patterns.pop("artist-ref", None)
    if unknown := patterns.keys() - set(_PATTERNS):
        raise ValueError(f"unknown filter {', '.join(sorted(unknown))}")
    artist = None if artist_ref is None else parse_artist_ref(artist_ref)
    wanted = {key: matcher(pattern) for key, pattern in patterns.items()}

    def keep(record: Any) -> bool:
        release = getattr(record, "basic_information", None)
        if release_type and is_unofficial(release) != (release_type == "unofficial"):
            return False
        if artist is not None:
            credited = getattr(release, "artists", None) or []
            if all(credit.id != artist for credit in credited):
                return False
        if not wanted:
            return True
        values = _record_values(record)
        return all(any(map(match, values[key])) for key, match in wanted.items())

    return keep


# What `get collection --count-by` counts a record by.
COUNT_KEYS = ("label", "year", "decade", "format", "genre", "style", "artist")


@dataclass(frozen=True)
class Group:
    """One value of a `--count-by` key: as spelled in the first record that
    has it, its ref for a label or artist with an id, and its records."""

    value: str
    ref: str | None
    count: int


@dataclass(frozen=True)
class Counts:
    """`--count-by`: the records counted, those with no value for the key,
    and the groups, largest first, ties by value ascending."""

    records: int
    without_value: int
    groups: list[Group]


def _count_values(record: Any, key: str) -> dict[Any, tuple[str, str | None]]:
    """A record's distinct values for `key`, each under what groups it
    (an id for a label or artist that has one, else the value casefolded)
    with its spelling here and its ref."""
    release = getattr(record, "basic_information", None)
    if key in ("label", "artist"):
        entries = getattr(release, f"{key}s", None) or []
        found: dict[Any, tuple[str, str | None]] = {}
        for credit in entries:
            if credit.id:
                ref = make_ref(key, credit.id)
                found.setdefault(("id", credit.id), (credit.name or ref, ref))
            elif credit.name:
                found.setdefault(credit.name.casefold(), (credit.name, None))
        return found
    if key in ("year", "decade"):
        year = getattr(release, "year", None)
        if not year:
            return {}
        value = str(year) if key == "year" else f"{year // 10 * 10}s"
        return {value: (value, None)}
    if key == "format":
        names = [f.name for f in getattr(release, "formats", None) or []]
    else:
        names = getattr(release, f"{key}s", None) or []
    found = {}
    for name in names:
        if name:
            found.setdefault(name.casefold(), (name, None))
    return found


def count_records(records: list[Any], key: str) -> Counts:
    """How many of `records` have each value of `key` (`COUNT_KEYS`): one
    count per record and distinct value, so a record with two genres counts
    in both. Values that differ only by case are one group, spelled as in the
    first record."""
    counts: Counter[Any] = Counter()
    spelling: dict[Any, tuple[str, str | None]] = {}
    without = 0
    for record in records:
        values = _count_values(record, key)
        if not values:
            without += 1
        for group, spelled in values.items():
            counts[group] += 1
            spelling.setdefault(group, spelled)
    groups = [Group(*spelling[group], count) for group, count in counts.items()]
    groups.sort(key=lambda g: (-g.count, g.value.casefold(), g.value))
    return Counts(len(records), without, groups)


@dataclass(frozen=True)
class CollectionRead:
    """A read of a folder's records: the records read, in collection order,
    the folder's size (None when no page was read), and why the read stopped
    short (`stop`), if it did.

    The views of the whole collection (`--count-by`, `--distinct`,
    `--duplicates`, a filtered `--random`) use it alone and never write the
    invocation's `ownership` or `owned_records`: only `_ownership()` does."""

    records: tuple[Any, ...]
    total_records: int | None
    stop: ScanStop | None

    @property
    def records_read(self) -> int:
        return len(self.records)

    @property
    def complete(self) -> bool:
        return self.stop is None

    def document(self) -> dict[str, Any]:
        """The JSON `collection` object: how much was read, and why not all."""
        doc: dict[str, Any] = {
            "complete": self.complete,
            "records_read": self.records_read,
            "total_records": self.total_records,
        }
        if self.stop is not None:
            doc.update(self.stop.document())
        return doc


@dataclass(frozen=True)
class Ownership(CollectionRead):
    """A read of the "All" folder for `--owned` and `get owned`, with the
    copies per release id in the part read (`counts`). Only `get owned
    @m...` keeps the `records`; the `--owned` read leaves them empty, so its
    counts alone say how many records were read."""

    counts: Counter[int]

    @property
    def records_read(self) -> int:
        return self.counts.total()

    @property
    def keeps_records(self) -> bool:
        """Whether `records` holds every record read, not their counts alone."""
        return len(self.records) == self.records_read

    def stopped_by(self, stop: ScanStop) -> Ownership:
        """The same part of the collection, not whole because of `stop`."""
        return dataclasses.replace(self, stop=stop)

    @classmethod
    def of(cls, read: CollectionRead) -> Ownership:
        return cls(
            read.records,
            read.total_records,
            read.stop,
            Counter(record.id for record in read.records),
        )

    def owned(self, release_id: int | None) -> int | None:
        """Copies of the release `release_id`: 0 (not owned) only once the
        whole collection was read, None when the part read does not hold it,
        or for no release id. A copy found in a partial read counts, though
        more may be unread."""
        if release_id is None:
            return None
        copies = self.counts[release_id]
        return copies if copies or self.complete else None


def user_stat(row: Any, name: str) -> int | None:
    """The authenticated user's own `stats.user.<name>` on a list row
    (`in_collection`, `in_wantlist`), which `get versions` and `get releases`
    rows carry; None when the row has no such integer (no user, or Discogs
    sent none)."""
    return rows.count(rows.field(rows.field(rows.field(row, "stats"), "user"), name))


def _row_id(row: Any) -> int | None:
    """The release a list row is: the row itself, so its own `id`. An
    inventory row is a listing, whose release is `inventory.release_id()`."""
    return row.id


def mark_rows_with(
    document: dict[str, Any], items: list[Any], key: str, value: Callable[[Any], Any]
) -> None:
    """Give each release row of a page document (`results`, projected or
    `--full`, in `items` order) `key`: `value` of its item."""
    for row, item in zip(document["results"], items, strict=True):
        if rows.is_release_row(item):
            row[key] = value(item)


def mark_rows(
    document: dict[str, Any],
    items: list[Any],
    ownership: Ownership,
    *,
    release_id: Callable[[Any], int | None] = _row_id,
) -> None:
    """Give each release row of a page document the `owned` count of its
    release (by `release_id`) in the collection read, null when undecided,
    and the document its `collection` object."""
    mark_rows_with(
        document, items, "owned", lambda item: ownership.owned(release_id(item))
    )
    document["collection"] = ownership.document()


def stat_copies(row: Any) -> int | None:
    """The user's copies of a `get versions` or `get releases` row's release,
    as the row's own stats count them; None when it carries no count."""
    return user_stat(row, "in_collection")


def stat_wanted(row: Any) -> bool | None:
    """Whether a `get versions` or `get releases` row's release is on the
    user's wantlist, as the row's own stats count it (`--wanted`); None when
    it carries no count."""
    count = user_stat(row, "in_wantlist")
    return None if count is None else count > 0


def ownership_of(
    invocation: Invocation, listing: PageResult, *, max_requests: int | None
) -> Ownership | None:
    """The ownership to mark the `listing` page with, from a read the
    invocation made or a new one (`_ownership()` says when), or None, without
    a request, when the page has no release row: there is nothing to mark.
    After a listing a 429 stopped, nothing is asked: what the invocation
    knows answers, and any other row stays undecided for that reason, which
    is not remembered. A new read keeps no record, since only
    `master_copies()` (`get owned @m...`) needs them."""
    if not any(rows.is_release_row(item) for item in listing.items):
        return None
    if listing.stop is not None and listing.stop.reason == "rate_limited":
        known: Ownership | None = invocation.ownership
        if known is None:
            return Ownership.of(unread(listing.stop))
        return known if known.complete else known.stopped_by(listing.stop)
    return _ownership(invocation, max_requests=max_requests, keep_records=False)


def unread(stop: ScanStop) -> CollectionRead:
    """A collection read that `stop` ended before it read a record."""
    return CollectionRead((), None, stop)


def _ownership(
    invocation: Invocation, *, max_requests: int | None, keep_records: bool
) -> Ownership:
    """The collection read that answers a check: of those the invocation made,
    the one that got furthest (`Invocation.ownership`), or, when
    `keep_records` needs them, the one that did with its records
    (`Invocation.owned_records`). No other read is kept (`_furthest()`).

    The collection is read again only when there is none, or a cap stopped it
    and this one may get further (`_allows_more()`). So the part that answers
    is not read again after a 429, whichever check met it. But counts do not
    answer a master: when a 429 stopped a read that kept them alone, and no
    earlier one kept records, the next master reads once more. When a later
    read gets no further, the earlier one still answers, with the later reason
    it is not whole. An error leaves nothing to reuse, so the next check tries
    again."""
    known: Ownership | None = (
        invocation.owned_records if keep_records else invocation.ownership
    )
    if known is not None and not _allows_more(invocation, known, max_requests):
        return known
    found = _read_ownership(
        invocation, max_requests=max_requests, keep_records=keep_records
    )
    counts = _furthest(invocation.ownership, found, asked=not keep_records)
    records = invocation.owned_records
    if found.keeps_records:
        records = _furthest(records, found, asked=keep_records)
    elif records is not None:
        records = _still_partial(records, found, asked=False)
    invocation.ownership, invocation.owned_records = counts, records
    return records if keep_records else counts


def _furthest(known: Ownership | None, found: Ownership, *, asked: bool) -> Ownership:
    """Which of two reads that answer the same checks to keep: the new one,
    `found`, only when it got further or is whole. No read gets further than a
    whole one, and of two, the newer is the collection as it is now."""
    if (
        known is None
        or found.complete
        or (not known.complete and found.records_read > known.records_read)
    ):
        return found
    return _still_partial(known, found, asked=asked)


def _still_partial(known: Ownership, found: Ownership, *, asked: bool) -> Ownership:
    """`known`, kept over the later read `found`. Unless it is whole, it takes
    the reason `found` stopped when a check `asked` for `found` in its place,
    and a 429 always: it holds for every read."""
    stop = found.stop
    if known.complete or stop is None or not (asked or stop.reason == "rate_limited"):
        return known
    return known.stopped_by(stop)


def _allows_more(
    invocation: Invocation, read: Ownership, max_requests: int | None
) -> bool:
    """Whether a cap stopped `read` and reading again, from the first page,
    may get further under `max_requests`: every page counts as a request,
    though the cache may hold it."""
    if read.stop is None or read.stop.reason != "max_requests":
        return False
    if max_requests is None:
        return True
    left = max_requests - invocation.trace.sends
    return left * MAX_LIMIT > read.records_read


def _read_ownership(
    invocation: Invocation,
    *,
    max_requests: int | None,
    keep_records: bool,
) -> Ownership:
    """Read the user's collection: the username, then the "All" folder at
    100 records per request, into the copies per release, and, with
    `keep_records`, the records themselves.

    `max_requests` caps the sends of the whole command, as for every scan:
    with nothing left of it, not even the username is asked for. A 429 keeps
    the records read so far, none if it answers the username or the first
    page.
    """
    if invocation.trace.spent(max_requests):
        read = unread(ScanStop("max_requests", max_requests=max_requests))
    else:
        try:
            listing = records(account.user(invocation))
            if keep_records:
                read = read_whole(invocation.trace, listing, max_requests=max_requests)
            else:
                # Read as `read_whole()` reads, holding no record past its page.
                counts: Counter[int] = Counter()
                result = fetch_filtered_page(
                    invocation.trace,
                    listing,
                    limit=None,
                    keep=keep_all,
                    max_requests=max_requests,
                    identity=_copy,
                    collect=lambda record: counts.update((record.id,)),
                )
                return Ownership((), result.total_items, result.stop, counts)
        except RateLimitError as exc:
            read = unread(rate_limited_stop(invocation.trace, exc))
    return Ownership.of(read)


def _copy(record: Any) -> int | None:
    """The copy a collection record is (`instance_id`): two copies of one
    release are two records, one copy twice is one."""
    return rows.field(record, "instance_id")


def read_whole(
    trace: Trace, listing: Listing, *, max_requests: int | None
) -> CollectionRead:
    """Every record of a folder's `listing`, 100 a request, unsorted, through
    the filtered-scan machinery: `max_requests` and a 429 after the first
    page stop it (the records read so far kept), and a 429 on the first page
    propagates. Pages that cannot be one folder (a changed total, a copy
    twice, a count short of the total) stop it with `listing_changed`, each
    copy counted once."""
    result = fetch_filtered_page(
        trace,
        listing,
        limit=None,
        keep=keep_all,
        max_requests=max_requests,
        identity=_copy,
    )
    return CollectionRead(tuple(result.items), result.total_items, result.stop)


def draw(population: int, count: int) -> list[int]:
    """`get collection --random`: `count` distinct positions out of
    `population`, uniformly (all of them when fewer), in ascending order, so
    the records print in collection order."""
    return sorted(random.sample(range(population), min(count, population)))


class CollectionChangedError(Exception):
    """A page of an unfiltered `--random` draw holds fewer records than page
    1's total puts on it, as when the folder shrank after page 1 was cached.
    Never a `ValueError`: it is not the caller's input. `errors.classify()`
    maps it to `collection_changed`."""

    def __init__(self, total: int, page: int, held: int, expected: int) -> None:
        super().__init__(
            f"The collection changed during the draw: page 1 counted {total} "
            f"records, but page {page} holds {held} of the {expected} it should."
        )


def _full_page(items: list[Any], page: int, total: int) -> list[Any]:
    """`items`, page `page` of a folder of `total` records, unless it holds
    fewer than that total puts on it."""
    expected = min(MAX_LIMIT, total - (page - 1) * MAX_LIMIT)
    if len(items) < expected:
        raise CollectionChangedError(total, page, len(items), expected)
    return items


def sample_records(listing: Listing, count: int) -> tuple[int, list[Any]]:
    """`count` records drawn from a folder's whole `listing`, unfiltered,
    and the folder's size: page 1 (100 records, unsorted) for the size, then
    each other page that holds a pick, once, in ascending order. A 429 on
    any page propagates: a draw from part of the folder would not be
    uniform. A page short of what page 1's total puts on it raises
    `CollectionChangedError`: dropping its picks would return fewer records
    than the draw picked, and redrawing from a new size would mix two
    collections."""
    first = fetch_page(listing, page=1, per_page=MAX_LIMIT)
    total = first.total_items or 0
    pages = {1: _full_page(first.items, 1, total)}
    picked: list[Any] = []
    for position in draw(total, count):
        page, row = divmod(position, MAX_LIMIT)
        if page + 1 not in pages:
            items = fetch_page(listing, page=page + 1, per_page=MAX_LIMIT).items
            pages[page + 1] = _full_page(items, page + 1, total)
        picked.append(pages[page + 1][row])
    return total, picked


@dataclass(frozen=True)
class Copies:
    """The user's copies of one release: `count` across the collection, the
    `instances` read (Discogs' first 100), and their folders by name, in the
    order the instances list them."""

    count: int
    instances: list[Any]
    folders: list[str]


def folder_names(
    invocation: Invocation, user: Any, *, required: bool = False
) -> dict[int, str]:
    """The user's folder names by id: one request (`GET .../collection/
    folders`), once per invocation when Discogs answers it. Every user has
    folders, so an empty list is one a 429 refused `master_copies()`:
    ownership checks go on without names and never ask again, a caller that
    cannot (`required`) does, and what it gets serves them all."""
    known: dict[int, str] | None = invocation.folder_names
    if known is None or (required and not known):
        known = {f.id: f.name for f in user.collection.folders.list()}
        invocation.folder_names = known
    return known


def folder_name(names: dict[int, str], folder_id: int | None) -> str | None:
    """The name of the folder a copy is in, `folder 123` for one the folder
    list does not name, or None when the copy names no folder."""
    if folder_id is None:
        return None
    return names.get(folder_id, f"folder {folder_id}")


def folders_of(names: dict[int, str], items: list[Any]) -> list[str]:
    """The names of the folders the copies `items` are in, each once, in the
    order the copies list them."""
    found: list[str] = []
    for item in items:
        name = folder_name(names, item.folder_id)
        if name is not None and name not in found:
            found.append(name)
    return found


@dataclass(frozen=True)
class CustomField:
    """One of the user's collection fields: the `name` a row prints it under
    and whether it is a dropdown, whose grade values print as short codes."""

    name: str
    dropdown: bool


def custom_fields(invocation: Invocation, user: Any) -> dict[int, CustomField]:
    """The user's notes and custom fields by id, in the order Discogs shows
    them (`position`, then id; a field with no position last): one request
    (`GET .../collection/fields`), at most once per invocation. A name
    another field also prints under becomes `Name (field N)`, so every key
    of a row is unique."""
    if invocation.custom_fields is None:
        listed = sorted(
            user.collection.fields.list(),
            key=lambda f: (f.position is None, f.position or 0, f.id),
        )
        keys = {f.id: f.name for f in listed}
        # Suffixing a shared name can produce another field's own name
        # (`Box (field 7)`), so repeat until no two keys clash. No two
        # suffixed keys can clash (each ends in its own id), so every pass
        # suffixes a plain name, and it ends.
        while True:
            counts = Counter(keys.values())
            clashing = [f for f in listed if counts[keys[f.id]] > 1]
            if not clashing:
                break
            for f in clashing:
                keys[f.id] = f"{f.name} (field {f.id})"
        invocation.custom_fields = {
            f.id: CustomField(keys[f.id], f.type == "dropdown") for f in listed
        }
    return invocation.custom_fields


def field_values(record: Any, fields: dict[int, CustomField]) -> dict[str, str]:
    """A copy's non-empty notes by field name, in the fields' order: a grade
    in a dropdown as its short code (`VG+`), anything else as sent. A note
    whose field the list lacks comes last, as `field N` (`field N (field N)`
    when a field of the list is named `field N`); one with no field id is
    dropped."""
    sent: dict[int, str] = {}
    for note in getattr(record, "notes", None) or []:
        if note.field_id is not None and note.value:
            sent.setdefault(note.field_id, note.value)
    values: dict[str, str] = {}
    for field_id, field in fields.items():
        if field_id in sent:
            value = sent[field_id]
            values[field.name] = (
                (short_grade(value) or value) if field.dropdown else value
            )
    names = {field.name for field in fields.values()}
    for field_id in sorted(sent.keys() - fields.keys()):
        key = f"field {field_id}"
        while key in names:
            key = f"{key} (field {field_id})"
        values[key] = sent[field_id]
    return values


def copies(invocation: Invocation, release_id: int, *, folders: bool) -> Copies:
    """One request for the release's instances, plus, with `folders` and at
    least one copy, the folder list (once per invocation) to name them. When
    `--max-requests` refuses the folder list, the copies are kept with their
    folders named by id (`folder 5`), and `get` reports the stop."""
    account.connect(invocation, "owned")
    user = account.user(invocation)
    page = fetch_page(
        user.collection.releases.get(release_id).list, page=1, per_page=MAX_LIMIT
    )
    names: list[str] = []
    if folders and page.items:
        known: dict[int, str] = {}
        with contextlib.suppress(RequestBudgetExhaustedError):
            known = folder_names(invocation, user)
        names = folders_of(known, page.items)
    # fetch_page always reports a total; it counts copies past the first 100.
    return Copies(page.total_items or len(page.items), page.items, names)


@dataclass(frozen=True)
class MasterCopies:
    """The user's copies of a master's releases in the part of the collection
    read: the matching `records` in collection order, `releases` as (release
    id, copies, folder names), ordered by each release's first copy, and the
    `ownership` read they come from."""

    records: list[Any]
    releases: list[tuple[int, int, list[str]]]
    ownership: Ownership

    @property
    def owned(self) -> int | None:
        """The copies found: 0 (not owned) only once the whole collection was
        read, None when the part read holds none of them."""
        if self.records or self.ownership.complete:
            return len(self.records)
        return None


def _master_id(record: Any) -> int | None:
    release = getattr(record, "basic_information", None)
    return getattr(release, "master_id", None)


def master_copies(
    invocation: Invocation, master_id: int, *, folders: bool
) -> MasterCopies:
    """The user's copies of any release of master `master_id`, from the
    collection read once per invocation (a record with no master, `None` or
    0, matches none), plus, with `folders` and at least one copy, the folder
    list (once per invocation) to name their folders. A 429 on the folder
    list keeps the answer, its folders named by id (`folder 5`): like a 429
    in the read, it never fails a master ref, and later ownership checks do
    not ask for the list again (`folder_names()`). A
    folder list `--max-requests` refuses keeps the answer the same way, and
    `get` reports the stop.

    Under `--max-requests`, `get`'s own request budget caps the read, so no
    cap is passed on: a refused page is a stop, as is a 429; any other error,
    `CacheMissError` included, is raised."""
    account.connect(invocation, "owned")
    ownership = _ownership(invocation, max_requests=None, keep_records=True)
    found = [r for r in ownership.records if master_id and _master_id(r) == master_id]
    by_release: dict[int, list[Any]] = {}
    for record in found:
        by_release.setdefault(record.id, []).append(record)
    names: dict[int, str] = {}
    if folders and found:
        try:
            names = folder_names(invocation, account.user(invocation))
        except RequestBudgetExhaustedError:
            pass
        except RateLimitError as exc:
            invocation.trace.note_rate_limit(exc)
            invocation.folder_names = names
    releases = [
        (release_id, len(items), folders_of(names, items) if folders else [])
        for release_id, items in by_release.items()
    ]
    return MasterCopies(found, releases, ownership)


# What `get collection --distinct` and `--duplicates` group copies by.
COPY_KINDS = ("release", "master")


@dataclass(frozen=True)
class CopyGroup:
    """The copies of one release or master (`kind` and `id`), in collection
    order."""

    kind: str
    id: int
    records: list[Any]

    @property
    def ref(self) -> str:
        return make_ref(self.kind, self.id)

    @functools.cached_property
    def releases(self) -> list[list[Any]]:
        """Each release's copies, in the order of its first copy."""
        by_release: dict[int, list[Any]] = {}
        for record in self.records:
            by_release.setdefault(record.id, []).append(record)
        return list(by_release.values())


@dataclass(frozen=True)
class CopyGroups:
    """`--distinct` or `--duplicates`: the records grouped, those with no
    master (0 when grouped by release), and the groups."""

    records: int
    without_master: int
    groups: list[CopyGroup]


def group_copies(records: list[Any], kind: str) -> CopyGroups:
    """`records` as one group per release, or per master (`kind`), a single
    copy included, in the order of each group's first copy. By master, a
    record with none (`None` or 0) stays in its release's own group, whose
    `kind` is then `release`: nothing says it belongs with another."""
    grouped: dict[tuple[str, int], list[Any]] = {}
    without = 0
    for record in records:
        master_id = _master_id(record) if kind == "master" else None
        if master_id:
            key = ("master", master_id)
        else:
            key = ("release", record.id)
            without += kind == "master"
        grouped.setdefault(key, []).append(record)
    groups = [CopyGroup(*key, copies) for key, copies in grouped.items()]
    return CopyGroups(len(records), without, groups)


def find_duplicates(records: list[Any], kind: str) -> CopyGroups:
    """The releases, or masters (`kind`), of which `records` hold at least two
    copies, most copies first, then by first copy. A record with no master is
    in no master group."""
    found = group_copies(records, kind)
    groups = [g for g in found.groups if g.kind == kind and len(g.records) > 1]
    # A stable sort keeps groups of as many copies in first-copy order.
    groups.sort(key=lambda group: -len(group.records))
    return CopyGroups(found.records, found.without_master, groups)
