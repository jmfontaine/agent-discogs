"""Pagination helpers that expose full pagination metadata from Discogs API."""

from __future__ import annotations

import math
import shlex
from collections.abc import Callable, Hashable
from dataclasses import dataclass, replace
from typing import Any, Literal

import click
from discogs_sdk import RateLimitError, RequestBudgetExhaustedError, SyncPage

from agent_discogs import sanitize
from agent_discogs.trace import ScanNote, Trace

DEFAULT_LIMIT = 5
MAX_LIMIT = 100  # Discogs' largest per_page

Listing = Callable[..., SyncPage[Any]]
"""A paginated SDK resource method with its filters bound, such as
`functools.partial(client.search, q="x")` or `artist.releases.list`. It is
called with `page` and `per_page` keywords and returns the listing they name."""


def paging_error(limit: int, page: int | None) -> str | None:
    """Why `--limit`/`--page` cannot be sent, or None. Checked before any
    request: a non-positive limit can never fill a page, so a filtered scan
    would read the whole listing for it."""
    if not 1 <= limit <= MAX_LIMIT:
        return f"--limit must be between 1 and {MAX_LIMIT} ({limit} given)."
    if page is not None and page < 1:
        return f"--page must be 1 or more ({page} given)."
    return None


def max_requests_error(max_requests: int | None) -> str | None:
    """Why `--max-requests` cannot cap a scan, or None. Checked before any
    request: a cap below one could never send the first page."""
    if max_requests is not None and max_requests < 1:
        return f"--max-requests must be 1 or more ({max_requests} given)."
    return None


def sort_params(sort: str | None, desc: bool) -> dict[str, str]:
    """Server-side ordering; `--desc` only means something with `--sort`."""
    if not sort:
        return {}
    return {"sort": sort, "sort_order": "desc" if desc else "asc"}


@dataclass(frozen=True)
class ScanStop:
    """Why a client-side scan returned before filling its page or reaching the
    end of the listing: the command's `--max-requests` budget ran out
    (`max_requests` is that budget), Discogs answered 429 after the scan
    had read at least one page (`retry_after`, in whole seconds rounded up,
    when Discogs said), or a whole-list read found pages that cannot be one
    list (`listing_changed`: the list changed between them, as cached pages
    of two moments show it)."""

    reason: Literal["max_requests", "rate_limited", "listing_changed"]
    max_requests: int | None = None
    retry_after: int | None = None

    def document(self) -> dict[str, Any]:
        """The one JSON form of a stop, merged into whatever document reports
        it: `stop_reason`, then `retry_after` unless Discogs sent none (`0`,
        "retry now", is kept), or for `listing_changed` a `hint` to read
        every page anew. `max_requests` is for the text notes only."""
        doc: dict[str, Any] = {"stop_reason": self.reason}
        if self.retry_after is not None:
            doc["retry_after"] = self.retry_after
        if self.reason == "listing_changed":
            doc["hint"] = LISTING_CHANGED_HINT
        return doc


LISTING_CHANGED_HINT = "The list changed between pages; rerun with --fresh."


@dataclass
class PageResult:
    """A single page of results with pagination metadata.

    For client-side filtered pages (`filtered=True`), `total_items` is the
    unfiltered API total (an upper bound), and continuation is expressed by
    `next_cursor` rather than by page arithmetic. Both totals are None when
    the scan stopped before it read any listing page, so nothing is known
    about the listing yet. `stop` says why the scan stopped short; the caller
    then presents the cursor as "continue scanning" rather than "next page".
    `duplicates_dropped` counts the rows left out for repeating the row
    Discogs sent just before them (`DropRepeats`); the totals still count
    them.
    """

    items: list[Any]
    page: int
    total_items: int | None
    total_pages: int | None
    filtered: bool = False
    stop: ScanStop | None = None
    next_cursor: str | None = None
    duplicates_dropped: int = 0

    @property
    def capped(self) -> bool:
        """The scan stopped before filling the page or reaching the end."""
        return self.stop is not None

    @property
    def has_next(self) -> bool:
        if self.filtered:
            return self.next_cursor is not None
        return self.total_pages is not None and self.page < self.total_pages


def parse_cursor(cursor: str | None) -> tuple[int, int, int]:
    """Decode a continuation cursor into (display_page, api_page, offset).

    The cursor is opaque to agents: `"<display_page>:<row>"`, where `row` is
    the 0-based position in the listing of the first row not scanned yet,
    copied verbatim from a previous `Next page:`/`Continue scan:` line. It
    names a row rather than an API page, so it does not depend on the scan's
    page size; a cursor from an older version (`2:3.4`) is rejected rather
    than read at another size.
    """
    if cursor is None:
        return 1, 1, 0
    try:
        page_str, row_str = cursor.split(":", 1)
        page, row = int(page_str), int(row_str)
    except ValueError:
        page = row = -1
    if page < 1 or row < 0:
        raise ValueError(
            f"Invalid --after cursor {cursor!r}. "
            "Copy it from the previous Next page / Continue scan line."
        )
    api_page, offset = divmod(row, MAX_LIMIT)
    return page, api_page + 1, offset


def _cursor(page: int, api_page: int, offset: int) -> str:
    """The cursor naming row `offset` of 100-row API page `api_page`."""
    return f"{page}:{(api_page - 1) * MAX_LIMIT + offset}"


def unscanned(cursor: str | None, stop: ScanStop) -> PageResult:
    """The page of a filtered scan that never started, because a read its
    filter needs first stopped short (`stop`): empty, with no totals, and
    continuing from `cursor`, where it was asked to start. A read that found
    its list changing between pages (`listing_changed`) gets no cursor:
    continuing would replay the same cached pages, so only `--fresh` helps."""
    page, api_page, offset = parse_cursor(cursor)
    return PageResult(
        items=[],
        page=page,
        total_items=None,
        total_pages=None,
        filtered=True,
        stop=stop,
        next_cursor=None
        if stop.reason == "listing_changed"
        else _cursor(page, api_page, offset),
    )


def next_page_cmd(
    argv: list[str],
    result: PageResult,
    *,
    limit: int,
    positionals: tuple[str, ...] = (),
    arguments: str = "an argument",
    **flags: object,
) -> str | None:
    """The text after a list's `Next page:`/`Continue scan:` label: the
    shell-safe command that continues `result`, or None at the end.

    It continues by cursor (`--after`) after a client-side filtered page and
    by `--page N+1` otherwise, keeps a non-default `--limit`, and repeats this
    invocation's global `--cached`/`--fresh` before the subcommand, so the
    next page is read under the same cache policy. `positionals` (user text,
    such as a search query) follow an explicit `--`, so a query starting with
    `-` is never parsed as an option.

    Flags whose value is None/""/False are omitted; `True` renders as a bare
    switch; underscores become dashes. Every token is quoted by `shlex.join`,
    so titles with quotes and labels like `R & S Records` paste back unchanged.

    A token that `sanitize.line()` would change (a tab, a line break, another
    control or bidi character) cannot be pasted back from the text view, so
    the command is not printed: a note names the first such token, by its
    flag or by `arguments` (what the words of `argv` and `positionals` that
    the caller typed are, such as "the search query"), its first such
    character, and the `--page`/`--after` to add to the command that ran.
    """
    if not result.has_next:
        return None
    flags.update(
        limit=limit if limit != DEFAULT_LIMIT else None,
        after=result.next_cursor,
        page=None if result.filtered else result.page + 1,
    )
    words = [(word, arguments) for word in argv]  # each with what it is
    for flag, value in flags.items():
        if value in (None, "", False):
            continue
        option = f"--{flag.replace('_', '-')}"
        words.append((option, option))
        if value is not True:
            words.append((str(value), option))
    if positionals:
        words += [("--", "--"), *((word, arguments) for word in positionals)]
    for word, name in words:
        lost = next((char for char in word if sanitize.line(char) != char), None)
        if lost is not None:
            resume = (
                f"--after {result.next_cursor}"
                if result.filtered
                else f"--page {result.page + 1}"
            )
            return (
                f"not printed, because {name} holds U+{ord(lost):04X}, which a "
                f"pasted command would not keep. Run the same command with {resume}."
            )
    return shlex.join(["agent-discogs", *_global_flags(), *(w for w, _ in words)])


def _global_flags() -> list[str]:
    """The global flags this invocation runs under that the next page needs
    too: the cache flag (`--cached`/`--fresh`) and `--wait`.

    Every caller builds a footer inside a click command, so there is always a
    current context.
    """
    params = click.get_current_context().find_root().params
    return [f"--{name}" for name in ("cached", "fresh", "wait") if params.get(name)]


def fetch_page(listing: Listing, *, page: int, per_page: int) -> PageResult:
    """Fetch a single page from the Discogs API with full pagination metadata.

    `SyncPage.fetch()` sends exactly one request, where iterating the listing
    would fetch the next page as soon as this one runs out. The SDK checks the
    envelope and validates the items, and keeps a page that fails either out
    of the cache. Metadata Discogs leaves out reads as one page holding the
    items it sent.
    """
    fetched = listing(page=page, per_page=per_page).fetch()
    return PageResult(
        items=fetched.items,
        page=1 if fetched.page is None else fetched.page,
        total_items=(
            len(fetched.items) if fetched.total_items is None else fetched.total_items
        ),
        total_pages=1 if fetched.total_pages is None else fetched.total_pages,
    )


def _advance(
    page: int, api_page: int, next_idx: int, n_items: int, total_pages: int
) -> str | None:
    """Cursor for the row after the one that filled the page, or None at the end."""
    if next_idx < n_items:
        return _cursor(page + 1, api_page, next_idx)
    if api_page < total_pages:
        return _cursor(page + 1, api_page + 1, 0)
    return None


def keep_all(_item: Any) -> bool:
    """The `keep` of a scan that reads a whole listing (`limit=None`)."""
    return True


def rate_limited_stop(trace: Trace, exc: RateLimitError) -> ScanStop:
    """The stop for a 429, with Discogs' Retry-After in whole seconds, rounded
    up as the error envelope rounds it, so a retry is never suggested before
    the server asked. `trace` is the invocation's, which records the 429."""
    trace.note_rate_limit(exc)
    seconds = exc.retry_after_seconds
    return ScanStop(
        "rate_limited", retry_after=None if seconds is None else math.ceil(seconds)
    )


_NO_ROW = object()


class DropRepeats:
    """A `keep` that also drops a row equal to the row just before it in the
    listing (`==` on the SDK model: every field the same), so a run of equal
    rows keeps its first. The row before is the previous one shown, kept or
    not, and the first row shown is never a repeat. `dropped` counts the
    repeats `keep` would have kept. Discogs sends some label catalogue rows
    twice in a row."""

    def __init__(self, keep: Callable[[Any], bool]) -> None:
        self._keep = keep
        self._previous: Any = _NO_ROW
        self.dropped: int = 0

    def __call__(self, item: Any) -> bool:
        repeat = item == self._previous
        self._previous = item
        if not self._keep(item):
            return False
        if repeat:
            self.dropped += 1
        return not repeat


def without_repeats(result: PageResult) -> PageResult:
    """`result` without the rows equal to the row just before them on the
    page (`DropRepeats`), counted in `duplicates_dropped`. The totals and the
    page number stay as Discogs sent them."""
    keep = DropRepeats(keep_all)
    items = [item for item in result.items if keep(item)]
    return replace(result, items=items, duplicates_dropped=keep.dropped)


def fetch_filtered_page(
    trace: Trace,
    listing: Listing,
    *,
    limit: int | None,
    keep: Callable[[Any], bool],
    cursor: str | None = None,
    max_requests: int | None = None,
    keep_sends: bool = False,
    totals_only: bool = False,
    identity: Callable[[Any], Hashable | None] | None = None,
    collect: Callable[[Any], object] | None = None,
) -> PageResult:
    """Fetch one page of client-side filtered results, resuming from `cursor`.

    The API has no server-side filter for these cases, so we scan raw API
    pages of Discogs' largest size (100 rows) and keep matching items until
    the page is full or the listing ends. Scanning resumes exactly where the
    previous call stopped, never rescanning from page 1. A `limit` of None
    reads the whole listing (the `--owned` collection read).

    It stops short, with a `stop` and a cursor to continue from, in two
    cases. `max_requests` caps the HTTP sends of the whole command, header
    lookups included: once `trace`, the invocation's, counts that many, no
    further page is asked for, so the page can be short or empty. A 429 after
    at least one page returns the rows read so far; a 429 on the first page
    propagates.
    Under the SDK's own budget, which `get` opens around the nouns that take
    refs, `max_requests` stays None: the page the budget refuses stops the
    scan the same way, on any page, and a cached page is read however little
    is left.

    With `keep_sends`, `keep` itself may send a request (the wantlist's
    `--for-sale` stats lookup): the cap is then checked before each row too,
    a page is asked for only while a send would remain to check a row of it,
    and a 429 from `keep` stops the scan with the rows kept so far, on any
    page. Either way the cursor names the row `keep` did not decide, so a
    continuation checks it first and never checks a row twice. When the cap
    leaves too few sends for the next page and a row of it, at a page
    boundary, the scan stops with the boundary cursor, without reading that
    page.

    With `totals_only`, no row can match (`--in-wantlist` against an empty
    wantlist read whole): only the page the scan would start on is read,
    after the same cap check, for its totals, no row is kept, and the scan
    ends complete, with no cursor.

    With `identity`, a whole-list read (`limit` None, from the start) checks
    that its pages are one list: a page whose total differs from the first
    page's, a row whose identity an earlier row had (dropped, so it never
    counts twice), or a read that reached the end with another number of
    distinct rows than the total stops it with `listing_changed` once that
    page is read, and no cursor, since only `--fresh` reads the pages anew.
    A row whose identity is None is not compared. The totals stay the first
    page's.

    With `collect`, each kept row is handed to it instead of kept: the
    result's items stay empty, so a whole-list read that needs only counts or
    ids (`--owned`, the wantlist) holds no row past the page it is on. The
    trace still counts the rows kept.

    A returned cursor guarantees unscanned raw rows remain, not that they
    match `keep`.
    """
    page, api_page, offset = parse_cursor(cursor)
    collected: list[Any] = []
    next_cursor: str | None = None
    stop: ScanStop | None = None
    api_calls = rows = kept_rows = 0
    total_items: int | None = None
    total_pages: int | None = None
    seen: set[Hashable] = set()
    distinct = 0
    changed = False

    # A `keep` that sends needs one send left after the page, or the page
    # would be read and none of its rows checked.
    page_cost = 2 if keep_sends else 1
    while True:
        if max_requests is not None and trace.sends + page_cost > max_requests:
            stop = ScanStop("max_requests", max_requests=max_requests)
            break
        try:
            result = fetch_page(listing, page=api_page, per_page=MAX_LIMIT)
        except RateLimitError as exc:
            if not api_calls:
                raise
            stop = rate_limited_stop(trace, exc)
            break
        except RequestBudgetExhaustedError as exc:
            stop = ScanStop("max_requests", max_requests=exc.limit)
            break
        api_calls += 1
        rows += len(result.items)
        if identity is not None and api_calls > 1:
            changed = result.total_items != total_items
        else:
            # fetch_page always reports both totals.
            total_items, last_page = result.total_items, result.total_pages or 0
            total_pages = last_page
        if totals_only:
            break

        for idx in range(offset, len(result.items)):
            item = result.items[idx]
            if identity is not None:
                key = identity(item)
                if key is not None:
                    if key in seen:
                        changed = True
                        continue
                    seen.add(key)
                distinct += 1
            kept = False
            if keep_sends and max_requests is not None and trace.sends >= max_requests:
                stop = ScanStop("max_requests", max_requests=max_requests)
            else:
                try:
                    kept = keep(item)
                except RateLimitError as exc:  # only a `keep_sends` keep sends
                    stop = rate_limited_stop(trace, exc)
            if stop is not None:
                offset = idx
                break
            if not kept:
                continue
            kept_rows += 1
            if collect is None:
                collected.append(item)
            else:
                collect(item)
            if kept_rows == limit:  # never with no limit
                next_cursor = _advance(
                    page, api_page, idx + 1, len(result.items), last_page
                )
                break

        if changed:
            stop = ScanStop("listing_changed")
            break
        if stop is not None or next_cursor or api_page >= last_page:
            break
        api_page, offset = api_page + 1, 0

    if identity is not None and stop is None and distinct != total_items:
        stop = ScanStop("listing_changed")
    if stop is not None and stop.reason != "listing_changed":
        # `api_page` and `offset` name the first row not scanned yet, and the
        # loop only went on because that row exists. A scan that read nothing
        # continues on the same page number, from where it was asked to start.
        next_cursor = _cursor(page + 1 if api_calls else page, api_page, offset)

    reason = None if stop is None else stop.reason
    trace.note_scan(ScanNote(api_calls, rows, kept_rows, reason))
    return PageResult(
        items=collected,
        page=page,
        total_items=total_items,
        total_pages=total_pages,
        filtered=True,
        stop=stop,
        next_cursor=next_cursor,
    )
