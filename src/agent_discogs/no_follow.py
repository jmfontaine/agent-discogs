"""Opening the file at a path itself, never the target of a link there.

The system refuses the link as it opens the path, so one put there at any
moment changes nothing. Directories on the way may be links. Both calls give a
file descriptor that no child inherits, for binary data, and raise `OSError`."""

from __future__ import annotations

import errno
import os
import stat
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

if sys.platform == "win32":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    # Python has no name for the flag that opens a link instead of its target,
    # so these are the calls behind `os.open`, with its sharing.
    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _SHARED = 0x1 | 0x2  # FILE_SHARE_READ, FILE_SHARE_WRITE
    _CREATE_NEW = 1
    _OPEN_EXISTING = 3
    _ATTRIBUTE_NORMAL = 0x80
    _OPEN_REPARSE_POINT = 0x00200000
    _ATTRIBUTE_TAG_INFO = 9
    # In the tag of a reparse point that stands for another path, as a symbolic
    # link does. A file kept in the cloud, say, has a tag without it.
    _NAME_SURROGATE = 0x20000000
    _INVALID_HANDLE = wintypes.HANDLE(-1).value

    class _AttributeTag(ctypes.Structure):
        _fields_ = (("attributes", ctypes.c_uint32), ("tag", ctypes.c_uint32))

    _kernel32 = ctypes.WinDLL("kernel32")

    def _call(name: str, result: Any, *arguments: Any) -> Any:
        prototype = ctypes.WINFUNCTYPE(result, *arguments, use_last_error=True)
        return prototype((name, _kernel32))

    _create_file = _call(
        "CreateFileW",
        wintypes.HANDLE,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    _reopen_file = _call(
        "ReOpenFile",
        wintypes.HANDLE,
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
    )
    _file_information = _call(
        "GetFileInformationByHandleEx",
        wintypes.BOOL,
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    )
    _close_handle = _call("CloseHandle", wintypes.BOOL, wintypes.HANDLE)

    def _last_error() -> OSError:
        """The error of the last call, in the words of `os.open`."""
        number = ctypes.WinError(ctypes.get_last_error()).errno or errno.EINVAL
        return OSError(number, os.strerror(number))

    def _descriptor(handle: int | None) -> int:
        """A file descriptor that owns `handle`, the answer of an open."""
        if handle is None or handle == _INVALID_HANDLE:
            raise _last_error()
        try:
            return msvcrt.open_osfhandle(handle, os.O_NOINHERIT)
        except BaseException:
            _close_handle(handle)
            raise

    def _open(path: Path, access: int, disposition: int) -> int:
        flags = _ATTRIBUTE_NORMAL | _OPEN_REPARSE_POINT
        # Holds a descriptor until the handle needs one: with none left, this
        # fails before a new file is made, not after.
        spare = os.open(os.devnull, os.O_RDONLY)
        try:
            handle = _create_file(
                str(path), access, _SHARED, None, disposition, flags, None
            )
        finally:
            os.close(spare)
        return _descriptor(handle)

    def _resolved(fd: int) -> int:
        """The file `fd` holds, opened again for the system to find its data.
        By its handle, not its path, which can name something else by now."""
        handle = msvcrt.get_osfhandle(fd)
        found = _AttributeTag()
        if not _file_information(
            handle, _ATTRIBUTE_TAG_INFO, ctypes.byref(found), ctypes.sizeof(found)
        ):
            raise _last_error()
        if found.tag & _NAME_SURROGATE:
            raise OSError(errno.ELOOP, "it is a link")
        return _descriptor(_reopen_file(handle, _GENERIC_READ, _SHARED, 0))

    def open_existing(path: Path) -> int:
        """Open the file at `path` to read it."""
        fd = _open(path, _GENERIC_READ, _OPEN_EXISTING)
        try:
            attributes = os.fstat(fd).st_file_attributes
            if not attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return fd
            resolved = _resolved(fd)
        except BaseException:
            os.close(fd)
            raise
        os.close(fd)
        return resolved

    def open_new(path: Path) -> int:
        """Make a file at `path` to write it, unless anything is there: a link
        to nothing too. Who can read it follows from its directory."""
        return _open(path, _GENERIC_WRITE, _CREATE_NEW)

else:

    def _flags() -> int:
        """Without following a link, and without waiting for the other end of
        a named pipe."""
        no_follow = getattr(os, "O_NOFOLLOW", None)
        if no_follow is None:
            problem = "this system cannot open a file without following links"
            raise OSError(errno.ENOTSUP, problem)
        return no_follow | os.O_NONBLOCK

    def open_existing(path: Path) -> int:
        """Open the file at `path` to read it."""
        return os.open(path, os.O_RDONLY | _flags())

    def open_new(path: Path) -> int:
        """Make a file at `path` to write it, unless anything is there: a link
        to nothing too. Only its owner can read it."""
        return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _flags(), 0o600)
