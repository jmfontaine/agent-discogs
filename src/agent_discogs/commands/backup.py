"""Backup command handlers: `backup collection`, `wantlist`, `lists`, `list ID...`
and `all`.

`backups` reads, checks and writes. The commands parse the list IDs, print the
path and the count of each file, and word what refused a backup (`_refusal()`).
`all` prints each outcome as it ends, a failed one on stdout like a failed ref
among several, and exits 1 if any failed."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

import click

from agent_discogs import backups, style
from agent_discogs.backups import BackupRefusedError
from agent_discogs.client import Invocation
from agent_discogs.error_view import fail, format_error
from agent_discogs.formatting import format_backup, format_backup_failed

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_discogs.backups import Backup

# As Discogs writes a list's number: ASCII digits, and few enough for `int()`.
_LIST_ID = re.compile(r"0*[1-9][0-9]{0,17}")


def _refusal(error: BackupRefusedError) -> ValueError:
    """What the CLI says about `error`. The IDs of `no_list` never get this far:
    `_list_id()` rejects them."""
    if error.problem == "cache_only":
        return ValueError(
            "backup reads everything from Discogs, so it cannot run under --cached. "
            "Run it without --cached."
        )
    *others, last = map(str, error.list_ids)
    which = (
        f"Lists {', '.join(others)} and {last} are not among your own lists"
        if others
        else f"List {last} is not one of your own lists"
    )
    return ValueError(
        f"{which}, so nothing was saved. agent-discogs --fresh get lists shows them."
    )


def _fail(invocation: Invocation, error: Exception) -> NoReturn:
    if isinstance(error, BackupRefusedError):
        error = _refusal(error)
    fail(invocation, error, json_output=False)


def _directory(output: str) -> Path:
    """The directory `--output` names. A blank one is refused, never taken for
    the current directory: a script's variable may be unset."""
    if not output.strip():
        raise ValueError(f"--output needs a directory ({output!r} given).")
    return Path(output)


def _list_id(text: str) -> int:
    if not _LIST_ID.fullmatch(text):
        shown = text if len(text) <= 40 else f"{text[:40]}..."  # noqa: PLR2004
        raise ValueError(
            f"backup list takes list IDs, plain numbers such as 123 ({shown!r} "
            "given). agent-discogs get lists shows yours."
        )
    return int(text)


def _save(
    invocation: Invocation, output: str, save: Callable[[Invocation, Path], Backup]
) -> None:
    """Run one backup and print where it is."""
    try:
        saved = save(invocation, _directory(output))
    except Exception as e:  # noqa: BLE001
        _fail(invocation, e)
    print(format_backup(saved))


_output = click.option(
    "--output",
    metavar="DIR",
    required=True,
    help="Directory for the new file, created if missing. Files already there "
    "are never changed. A drive that cannot promise that is refused, such as an "
    "exFAT or FAT one on macOS: use another directory, then copy the file.",
)


@click.group()
def backup() -> None:
    """Save your own collection, wantlist or lists to a new JSON file.

    Each backup is one dated file on this machine, which any JSON reader opens
    without Discogs, credentials or this program. On macOS and Linux, only you
    can read it. Everything is read from Discogs again, never from the cache,
    and checked against its totals: a backup that is not whole saves no file
    and exits 1. No command prompts or changes anything on
    Discogs. Put --wait before the command for a big collection or many lists,
    since each list saved is a request."""


@backup.command("collection")
@_output
@click.pass_obj
def backup_collection(invocation: Invocation, output: str) -> None:
    """Save every copy you own, with your folders and custom fields.

    Each copy keeps its pressing details, date added, rating, folder, grades,
    notes and other custom field values. Empty folders and unused custom
    fields are saved too."""
    _save(invocation, output, backups.save_collection)


@backup.command("wantlist")
@_output
@click.pass_obj
def backup_wantlist(invocation: Invocation, output: str) -> None:
    """Save every want, with its pressing details, your note and your rating.

    Prices and copies for sale are left out."""
    _save(invocation, output, backups.save_wantlist)


@backup.command("lists")
@_output
@click.pass_obj
def backup_lists(invocation: Invocation, output: str) -> None:
    """Save all your lists, public and private, in one file.

    Each list keeps its name, description, dates and items in order, with your
    comments."""
    _save(invocation, output, backups.save_lists)


@backup.command("list")
@click.argument("list_ids", metavar="ID...", nargs=-1, required=True)
@_output
@click.pass_obj
def backup_list(invocation: Invocation, list_ids: tuple[str, ...], output: str) -> None:
    """Save the lists you name by number, in one file marked as a selection.

    'agent-discogs get lists' shows the numbers. They must all be your own
    lists, not someone else's public one: otherwise the content of none is
    fetched, and nothing is saved."""
    _save(
        invocation,
        output,
        lambda invocation, directory: backups.save_lists(
            invocation, directory, [_list_id(text) for text in list_ids]
        ),
    )


@backup.command("all")
@_output
@click.pass_obj
def backup_all(invocation: Invocation, output: str) -> None:
    """Save your collection, your wantlist and your lists, one file each.

    Each is tried whatever became of the others: the files of those that
    succeed stay, and the command exits 1 if any failed.

    This is not a full account backup. The only ratings saved are those of
    your copies and wants: Discogs has no way to list your other ratings or
    your reviews. Left out on purpose: submissions and contributions, your
    seller inventory, orders, account settings, your profile, and Marketplace
    prices and valuations."""
    try:
        outcomes = backups.save_all(invocation, _directory(output))
    except Exception as e:  # noqa: BLE001
        _fail(invocation, e)
    failed = False
    for outcome in outcomes:
        # Printed at once: an interruption must not hide a file already saved.
        if outcome.backup is not None:
            print(format_backup(outcome.backup), flush=True)
        if outcome.failure is not None:
            failed = True
            print(format_backup_failed(outcome.kind))
            color = style.enabled(sys.stdout)
            print(format_error(outcome.failure, color=color), flush=True)
    if failed:
        sys.exit(1)
