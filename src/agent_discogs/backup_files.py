"""Writing a backup to a file of its own: whole, or not at all.

A backup is written under a temporary name beside its final one, and gets the
final name once it is on disk. Nothing already in the directory is replaced,
whatever program put it there, and at whatever moment."""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
from typing import TYPE_CHECKING

from agent_discogs.no_follow import open_new

if TYPE_CHECKING:
    from pathlib import Path

_OWNER_DIRECTORY = 0o700


class BackupFileError(Exception):
    """A backup cannot be written in `directory`, for the reason the system
    gave. No file was added, and none was changed."""

    def __init__(self, directory: Path, error: OSError) -> None:
        reason = error.strerror or str(error)
        super().__init__(f"cannot write a backup in {directory}: {reason}")
        self.directory = directory


def make_directory(directory: Path) -> None:
    """Create `directory` and those that lead to it, when missing, each for its
    owner only where the system has file modes. One that exists stays as it is.
    One that takes no new file is refused now, before a caller spends requests on
    what it could not save."""
    try:
        for path in (*reversed(directory.parents), directory):
            path.mkdir(_OWNER_DIRECTORY, exist_ok=True)
        if not os.access(directory, os.W_OK | os.X_OK):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
    except OSError as e:
        raise BackupFileError(directory, e) from e


def publish(directory: Path, name: str, content: bytes) -> Path:
    """Write `content` to a new file in `directory`, readable by its owner only
    where the system has file modes, and return its path: `<name>.json`, or
    `<name>-2.json` and so on when that is taken. An interruption leaves no file
    either; a killed process can leave the temporary one, `.<name>.*.partial`."""
    # A name of its own, so two backups never write to the same file.
    partial = directory / f".{name}.{secrets.token_hex(8)}.partial"
    try:
        fd = open_new(partial)
        try:
            with os.fdopen(fd, "wb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            path, number = directory / f"{name}.json", 1
            while not _give_name(partial, path):
                number += 1
                path = directory / f"{name}-{number}.json"
        finally:
            with contextlib.suppress(OSError):  # gone, once renamed
                partial.unlink()
    except OSError as e:
        raise BackupFileError(directory, e) from e
    return path


def _give_name(partial: Path, path: Path) -> bool:
    """Give a written file its final name, unless it is taken: whether it was
    free."""
    try:
        path.hardlink_to(partial)
    except FileExistsError:
        return False
    except (OSError, NotImplementedError):
        return _rename(partial, path)
    return True


def _rename(partial: Path, path: Path) -> bool:
    """`_give_name()` on a file system without hard links. A rename can replace a
    file, so an empty one of ours takes the name first, for it to replace."""
    try:
        fd = open_new(path)
    except FileExistsError:
        return False
    try:
        os.close(fd)
        partial.replace(path)
    except BaseException:
        path.unlink()
        raise
    return True
