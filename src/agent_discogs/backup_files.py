"""Writing a backup to a file of its own: whole, or not at all.

A backup is written under a temporary name beside its final one, and gets the
final name once it is on disk. Nothing already in the directory is replaced,
whatever program put it there, and at whatever moment."""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
import sys
from typing import TYPE_CHECKING

from agent_discogs.no_follow import open_new

try:
    import ctypes
except ImportError:  # a Python built without it
    ctypes = None

if TYPE_CHECKING:
    from pathlib import Path

_OWNER_DIRECTORY = 0o700
# The C call that renames a file unless the name is taken, by platform, with what
# goes before each path (AT_FDCWD) and the flag that asks for it.
_RENAMES: dict[str, tuple[str, tuple[int, ...], int]] = {
    "darwin": ("renamex_np", (), 0x4),  # RENAME_EXCL
    "linux": ("renameat2", (-100,), 0x1),  # RENAME_NOREPLACE
}
# What the call says on a file system, or a kernel, that cannot do it, and what
# a hard link says there.
_UNSUPPORTED = {errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP}
_NO_LINKS = {*_UNSUPPORTED, errno.EPERM}
_NO_SAFE_NAME = (
    "its file system cannot add a finished file without a risk to the others; "
    "use a directory on another one"
)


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
    One where `publish()` could not add a file is refused now, before a caller
    spends requests on what it could not save."""
    try:
        for path in (*reversed(directory.parents), directory):
            path.mkdir(_OWNER_DIRECTORY, exist_ok=True)
        _try_names(directory)
    except OSError as e:
        raise BackupFileError(directory, e) from e


def _try_names(directory: Path) -> None:
    """Give an empty file of ours a second name, as `publish()` does with the
    backup, then remove it. Both are names of temporary files."""
    token = secrets.token_hex(8)
    first, second = (directory / f".check-{n}.{token}.partial" for n in (1, 2))
    fd = open_new(first)
    try:
        os.close(fd)
        given = _give_name(first, second)
    except OSError:
        first.unlink()
        raise
    (second if given else first).unlink()  # the other is not ours


def publish(directory: Path, name: str, content: bytes) -> Path:
    """Write `content` to a new file in `directory`, readable by its owner only
    where the system has file modes, and return its path: `<name>.json`, or
    `<name>-2.json` and so on when that is taken. The final name appears with the
    whole file or not at all, whatever interrupts this: an interruption right after
    that leaves the file. A killed process, or an interruption while the file gets
    its name, can leave the temporary one, `.<name>.*.partial`."""
    # A name of its own, so two backups never write to the same file.
    partial = directory / f".{name}.{secrets.token_hex(8)}.partial"
    try:
        fd = open_new(partial)
        try:
            with os.fdopen(fd, "wb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
        except BaseException:
            _remove(partial)
            raise
        path, number = directory / f"{name}.json", 1
        try:
            while not _give_name(partial, path):
                number += 1
                path = directory / f"{name}-{number}.json"
        # Not on an interruption: it may follow the rename, and what has the
        # temporary name then is not ours.
        except OSError:
            _remove(partial)
            raise
    except OSError as e:
        raise BackupFileError(directory, e) from e
    return path


def _remove(partial: Path) -> None:
    with contextlib.suppress(OSError):
        partial.unlink()


def _give_name(partial: Path, path: Path) -> bool:
    """Give a written file its final name in place of the temporary one, unless
    it is taken: whether it was free. The system refuses a taken name in the one
    step that gives it, so the name never holds anything but the whole file."""
    try:
        path.hardlink_to(partial)
    except FileExistsError:
        return False
    except (OSError, NotImplementedError) as no_link:
        try:
            _rename(partial, path)
        except FileExistsError:
            return False
        except OSError as no_rename:
            if no_rename.errno not in _UNSUPPORTED:
                raise
            # A full disk, say, is no lack of hard links: it keeps its own reason.
            if isinstance(no_link, OSError) and no_link.errno not in _NO_LINKS:
                raise no_link from None
            raise OSError(no_rename.errno, _NO_SAFE_NAME) from None
    else:
        _remove(partial)
    return True


def _rename(partial: Path, path: Path) -> None:
    """Rename a file, unless the name is taken, which is a `FileExistsError`.
    Python's own rename replaces a file everywhere but on Windows, so elsewhere
    this is the system's call, and an error of `_UNSUPPORTED` where there is
    none."""
    if sys.platform == "win32":
        partial.rename(path)
        return
    call = None
    if ctypes is not None and sys.platform in _RENAMES:
        name, start, flag = _RENAMES[sys.platform]
        call = getattr(ctypes.CDLL(None, use_errno=True), name, None)
    if ctypes is None or call is None:
        raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))
    if call(*start, os.fsencode(partial), *start, os.fsencode(path), flag) != 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
