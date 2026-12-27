"""JSON output helpers for --json flag.

Build a document inside a command's error boundary and print it outside, so
a failure never leaves half a document on stdout. Every document goes out
through `dumps()` (never `json.dumps` directly), the error envelope included,
and every `--full` path through `full_dump()`: never print `model.raw` or a
Python-mode `model_dump()`."""

from __future__ import annotations

import codecs
import json
import sys
from collections.abc import Callable
from typing import Any, NamedTuple

from agent_discogs import sanitize
from agent_discogs.pagination import PageResult

Projector = Callable[[Any], Any]


class Mode(NamedTuple):
    """How a command should emit: text, projected JSON, or the full SDK
    record; `lines` (`--jsonl`, which sets `json` too) writes one record per
    ref instead of one document."""

    json: bool = False
    full: bool = False
    lines: bool = False

    def entity(self, obj: Any, project: Projector) -> Any:
        """The JSON document for one entity under this mode."""
        return full_dump(obj) if self.full else project(obj)

    def page(self, result: PageResult, project: Projector) -> dict[str, Any]:
        """The JSON envelope for one page under this mode."""
        return page_document(result, project, full=self.full)


def _stdout_is_utf8() -> bool:
    # A stream without an encoding (StringIO) gets the safe ASCII output.
    encoding = getattr(sys.stdout, "encoding", None) or "ascii"
    return codecs.lookup(encoding).name == "utf-8"


def dumps(data: Any) -> str:
    """Compact JSON for stdout: non-ASCII literal when stdout is UTF-8, else
    `\\uXXXX` so the document is valid in any encoding. What
    `sanitize.json_text()` escapes is escaped either way, an astral character
    as a `\\uXXXX\\uXXXX` surrogate pair."""
    text = json.dumps(
        data, separators=(",", ":"), default=str, ensure_ascii=not _stdout_is_utf8()
    )
    return sanitize.json_text(text)


def _emit(data: Any) -> None:
    print(dumps(data))


def full_dump(model: Any) -> dict[str, Any]:
    """The `--full` document for one SDK model (or lazy proxy): its JSON-mode dump.

    That is the SDK's normalized record: its field names (`catalog_number`,
    `extra_artists`, a track's `type`), RFC 3339 timestamps with an offset,
    `None` for a timestamp that is absent or does not parse, and any field the
    SDK does not model as Discogs sent it.
    """
    return model.model_dump(mode="json")


def dump(data: Any) -> None:
    """Print an already-projected document."""
    _emit(data)


def dump_line(data: Any, keep: Callable[[str], None] | None = None) -> None:
    """Print one `--jsonl` record and flush it, so a reader has it before
    the next one is built and keeps it when the run is interrupted. The
    record and its newline go out in one write. `keep` gets the same line
    first (`--resume`), so a reader never has a record it was not given."""
    line = dumps(data) + "\n"
    if keep is not None:
        keep(line)
    sys.stdout.write(line)
    sys.stdout.flush()


def page_document(
    result: PageResult, project: Projector, *, full: bool
) -> dict[str, Any]:
    """Paginated results as a JSON envelope.

    Client-side filtered pages add `filtered` (total is an upper bound),
    `capped`, and `next_cursor` (pass back via `--after`). A page that left
    out rows repeating the row before them adds `duplicates_dropped`. A
    capped page adds `stop_reason` (`max_requests`, `rate_limited`, or
    `listing_changed` with its `hint` when a read it needs first found its
    list changing between pages) and, after a 429 that said, `retry_after`.
    Totals are null when the scan stopped before reading any listing page.
    """
    pagination: dict[str, Any] = {
        "page": result.page,
        "total_items": result.total_items,
        "total_pages": result.total_pages,
    }
    if result.filtered:
        pagination["filtered"] = True
        pagination["capped"] = result.capped
        pagination["next_cursor"] = result.next_cursor
    if result.duplicates_dropped:
        pagination["duplicates_dropped"] = result.duplicates_dropped
    if result.stop is not None:
        pagination.update(result.stop.document())
    rows = [full_dump(item) if full else project(item) for item in result.items]
    return {"pagination": pagination, "results": rows}
