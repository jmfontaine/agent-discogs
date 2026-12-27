"""Backups of the user's own collection, wantlist and lists, each a new JSON file
on this machine, for `backup` and any other caller.

A backup is read from Discogs, never from the cache, and checked before a file
appears: the pages must hold as many different copies, wants or lists as Discogs
counts, and every folder and custom field a copy names must be saved with it.
Whatever fails, no file is added and none is changed. It sends only the reads a
backup needs: no Marketplace request, and no list that is not the user's own.

A file holds the values Discogs sent, dates and markup as written, under the
names `docs/backups.md` describes. It leaves out images, links and prices. Change
`FORMAT_VERSION` when a reader of the earlier files would misread the new ones."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from discogs_sdk import NotFoundError

from agent_discogs import account, sanitize
from agent_discogs.backup_files import make_directory, publish
from agent_discogs.errors import Entity, Failure, OperationError, classify
from agent_discogs.pagination import IncompleteReadError, read_complete

if TYPE_CHECKING:
    from pathlib import Path

    from agent_discogs.client import Invocation

FORMAT_VERSION = 1

BackupKind = Literal["collection", "wantlist", "lists"]
RefusalProblem = Literal["cache_only", "no_list", "not_owned"]


# "All" and "Uncategorized", which every collection has.
_PERMANENT_FOLDERS = {0, 1}


class BackupRefusedError(ValueError):
    """The backup asked for cannot be made, for the reason `problem` gives: it may
    not be read from the cache alone (`cache_only`), and a selection needs the
    IDs of lists (`no_list`), all the user's own (`not_owned`: `list_ids` are
    not). Nothing was saved, and no list was fetched."""

    def __init__(self, problem: RefusalProblem, list_ids: Sequence[int] = ()) -> None:
        super().__init__(" ".join([problem, *map(str, list_ids)]))
        self.problem = problem
        self.list_ids: tuple[int, ...] = tuple(list_ids)


@dataclass(frozen=True)
class Backup:
    """A backup that was saved: the file and how many copies, wants or lists it
    holds. `selection`: the lists the caller named, not all of them."""

    kind: BackupKind
    path: Path
    count: int
    selection: bool = False


@dataclass(frozen=True)
class BackupOutcome:
    """How one backup of `save_all()` ended: the `backup`, or the `failure`."""

    kind: BackupKind
    backup: Backup | None = None
    failure: Failure | None = None


def save_collection(invocation: Invocation, directory: Path) -> Backup:
    """Save every copy, every folder and every custom field, used or not."""
    _start(invocation, directory)
    created = _now()
    collection = account.user(invocation).collection
    folders = [{"id": f.id, "name": f.name} for f in collection.folders.list()]
    fields = [_field(field) for field in collection.fields.list()]
    folder_ids = {folder["id"] for folder in folders}
    if not folder_ids >= _PERMANENT_FOLDERS:
        raise IncompleteReadError("Discogs did not send all the folders.")
    field_ids = {field["id"] for field in fields}
    copies = []
    records = collection.folders.get(0).releases.list
    for record in read_complete(records, "instance_id", "copy", "copies"):
        _check_links(record, folder_ids, field_ids)
        copies.append(_copy(record))
    username = account.username(invocation)
    return _save(
        directory,
        created,
        username,
        "collection",
        len(copies),
        {"folders": folders, "fields": fields, "copies": copies},
    )


def save_wantlist(invocation: Invocation, directory: Path) -> Backup:
    """Save every want, with its rating and note."""
    _start(invocation, directory)
    created = _now()
    listing = account.user(invocation).wantlist.list
    wants = [_want(want) for want in read_complete(listing, "id", "want", "wants")]
    username = account.username(invocation)
    return _save(directory, created, username, "wantlist", len(wants), {"wants": wants})


def save_lists(
    invocation: Invocation, directory: Path, list_ids: Sequence[int] | None = None
) -> Backup:
    """Save every list of the user, private ones included, or only `list_ids`,
    in that order. All IDs are looked for among the user's own lists before any
    list is fetched: Discogs would send another user's public list too."""
    chosen = None if list_ids is None else list(dict.fromkeys(list_ids))
    if chosen is not None and not (chosen and min(chosen) > 0):
        raise BackupRefusedError("no_list", chosen)
    _start(invocation, directory)
    created = _now()
    listing = account.user(invocation).lists.list
    own = [found.id for found in read_complete(listing, "id", "list", "lists")]
    if chosen is not None and (others := [n for n in chosen if n not in own]):
        raise BackupRefusedError("not_owned", others)
    lists = [_list(invocation, n) for n in (own if chosen is None else chosen)]
    username = account.username(invocation)
    scope = (
        {"scope": "all"}
        if chosen is None
        else {"scope": "selection", "requested_ids": chosen}
    )
    return _save(
        directory, created, username, "lists", len(lists), {**scope, "lists": lists}
    )


def save_all(invocation: Invocation, directory: Path) -> Iterator[BackupOutcome]:
    """Save the collection, the wantlist and all lists, each whatever became of
    the others, and yield each outcome before the next is read. What would refuse
    all three is raised at once."""
    _start(invocation, directory)
    return _save_each(invocation, directory)


def _save_each(invocation: Invocation, directory: Path) -> Iterator[BackupOutcome]:
    for kind, save in _SAVES:
        try:
            outcome = BackupOutcome(kind, backup=save(invocation, directory))
        except Exception as e:  # noqa: BLE001
            outcome = BackupOutcome(kind, failure=classify(invocation, e))
        yield outcome


# What `save_all()` saves, in order.
_SAVES: tuple[tuple[BackupKind, Callable[[Invocation, Path], Backup]], ...] = (
    ("collection", save_collection),
    ("wantlist", save_wantlist),
    ("lists", save_lists),
)


def _start(invocation: Invocation, directory: Path) -> None:
    """What every backup checks before its first request, ending with a directory
    to write to. From here on the invocation reads past the cache."""
    if invocation.cache_scope == "cache_only":
        raise BackupRefusedError("cache_only")
    invocation.bypass_cache()
    account.connect(invocation, "backup")
    make_directory(directory)


def _now() -> datetime:
    """The current time, in UTC; tests patch it."""
    return datetime.now(UTC)


def _save(
    directory: Path,
    created: datetime,
    username: str,
    kind: BackupKind,
    count: int,
    content: dict[str, Any],
) -> Backup:
    selection = content.get("scope") == "selection"
    document = {
        "backup_type": kind,
        "format_version": FORMAT_VERSION,
        "created_at": f"{created:%Y-%m-%dT%H:%M:%SZ}",
        "username": username,
        "count": count,
        **content,
    }
    text = sanitize.json_text(json.dumps(document, ensure_ascii=False, indent=2))
    label = f"{kind}-selection" if selection else kind
    name = f"discogs-{label}-{created:%Y-%m-%dT%H%M%SZ}"
    path = publish(directory, name, f"{text}\n".encode())
    return Backup(kind, path, count, selection)


def _field(field: Any) -> dict[str, Any]:
    return {
        "id": field.id,
        "name": field.name,
        "type": field.type,
        "position": field.position,
        "public": field.public,
        "options": field.options,
        "lines": field.lines,
    }


def _check_links(record: Any, folder_ids: set[int], field_ids: set[int]) -> None:
    """Raise when the folder of a copy, or the custom field of one of its values,
    is not among those saved: the user changed them during the read."""
    copy = f"The copy with ID {record.instance_id}"
    if record.folder_id not in folder_ids:
        raise IncompleteReadError(
            f"{copy} is in folder {record.folder_id}, which is not in the list of "
            "folders."
        )
    for note in record.notes or []:
        if note.field_id not in field_ids:
            raise IncompleteReadError(
                f"{copy} has a value for field {note.field_id}, which is not in the "
                "list of custom fields."
            )


def _copy(record: Any) -> dict[str, Any]:
    return {
        "instance_id": record.instance_id,
        "release_id": record.id,
        "folder_id": record.folder_id,
        "date_added": record.raw.get("date_added"),
        "rating": record.rating,
        "field_values": [
            {"field_id": note.field_id, "value": note.value}
            for note in record.notes or []
        ],
        "release": _release(record.basic_information),
    }


def _want(want: Any) -> dict[str, Any]:
    return {
        "release_id": want.id,
        "rating": want.rating,
        "notes": want.notes,
        "release": _release(want.basic_information),
    }


def _release(info: Any) -> dict[str, Any]:
    """The pressing of a copy or a want, with every key whatever Discogs sent, so
    a reader needs no check for a missing one."""

    def rows(name: str, keys: tuple[str, ...]) -> list[dict[str, Any]]:
        found = getattr(info, name, None) or []
        return [{key: getattr(row, key) for key in keys} for row in found]

    return {
        "title": getattr(info, "title", None),
        "artists": rows("artists", ("id", "name", "name_variation", "join")),
        "labels": rows("labels", ("id", "name", "catalog_number")),
        "formats": rows("formats", ("name", "quantity", "descriptions", "text")),
        "year": getattr(info, "year", None),
        "master_id": getattr(info, "master_id", None),
        "genres": getattr(info, "genres", None) or [],
        "styles": getattr(info, "styles", None) or [],
    }


def _list(invocation: Invocation, list_id: int) -> dict[str, Any]:
    """One list with its items, in Discogs' order. Discogs sends no item count, so
    nothing can say whether they are all there."""
    failure = None
    found: Any = invocation.client().lists.get(list_id)
    try:
        items = found.items
    except NotFoundError as e:
        failure = classify(invocation, e, Entity("list", str(list_id)))
    if failure is not None:  # raised here, so it does not hold the response
        raise OperationError(failure)
    if found.id != list_id:
        raise IncompleteReadError(f"Discogs sent list {found.id} for list {list_id}.")
    if items is None:
        raise IncompleteReadError(f"Discogs sent list {list_id} without its items.")
    return {
        "id": found.id,
        "name": found.name,
        "description": found.description,
        "public": found.public,
        "created_at": found.raw.get("created_ts"),
        "modified_at": found.raw.get("modified_ts"),
        "items": [
            {
                "type": item.type,
                "id": item.id,
                "display_title": item.display_title,
                "comment": item.comment,
            }
            for item in items
        ],
    }
