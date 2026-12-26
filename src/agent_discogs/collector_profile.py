"""The collector's own profile: one optional Markdown file on this machine,
for `profile path`, `profile init`, `profile show` and any other caller.

It holds what the collector chose to write, in no required form. Nothing here
interprets it, and no other module reads it, so it never changes what a
lookup returns. It belongs to the person at this machine, whatever Discogs
account is in use, so nothing here takes an `Invocation`, and no operation
needs credentials, the cache or the network.

Only a regular file at the path itself counts: a symbolic link there is never
followed, though a directory on the way to it may be one."""

from __future__ import annotations

import contextlib
import os
import stat
from typing import TYPE_CHECKING, Literal

from agent_discogs.config import config_dir

if TYPE_CHECKING:
    from pathlib import Path

ProfileProblem = Literal[
    "exists",
    "incomplete",
    "link",
    "no_location",
    "not_regular",
    "not_utf8",
    "unreadable",
    "unwritable",
]

# Without following a link, and without waiting for the other end of a named
# pipe put there after the check. Windows has neither flag, and is alone with
# O_BINARY.
_SAFELY = (
    getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_BINARY", 0)
)
_READ = os.O_RDONLY | _SAFELY
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _SAFELY
_OWNER_FILE = 0o600
_OWNER_DIRECTORY = 0o700

# Questions only: an untouched template states no preference.
TEMPLATE = """\
# Collector Profile

<!--
Notes for the AI agents you use with agent-discogs. Every section is optional:
answer in your own words, rename, add or delete any of them. An empty section
says nothing about you.

An agent that reads this file can include its text in what it sends to its
model. Keep passwords, tokens and anything private out of it.
-->

## Formats

<!-- Which formats do you collect? Are there any you never want? -->

## Pressings

<!-- What makes you choose one edition over another? -->

## Completeness

<!-- What does a copy need to have: inserts, bonus tracks, the original sleeve? -->

## Condition

<!-- What is the lowest grade you accept, for the media and for the sleeve? -->

## Buying

<!-- What are your budget and currency? Where may a copy ship from? -->

## Collection Organization

<!-- How do you use folders? How do you feel about duplicates? -->

## Suggestions

<!-- What should agents suggest to you, and what should they stop suggesting? -->
"""


class ProfileError(ValueError):
    """The profile cannot be located, read or created, for the reason `problem`
    gives. `detail` says more: what the system answered or, for `not_utf8`, the
    first line that is not. Neither quotes the file."""

    def __init__(
        self, problem: ProfileProblem, path: Path | None = None, detail: str = ""
    ) -> None:
        super().__init__(": ".join(filter(None, (problem, str(path or ""), detail))))
        self.problem = problem
        self.path = path
        self.detail = detail


def location() -> Path:
    """Where the profile is, or would be. Touches no file."""
    directory = config_dir()
    if directory is None:
        raise ProfileError("no_location")
    return directory / "collector.md"


def create() -> Path:
    """Write `TEMPLATE` to a new file, only its owner's where the system has
    file modes, and return its path. Makes the directories that are missing.
    Whatever is at the path already, a dangling link included, stays as it is."""
    path = location()
    try:
        for directory in reversed(path.parents):
            directory.mkdir(_OWNER_DIRECTORY, exist_ok=True)
    except OSError as e:
        raise _failed("unwritable", path, e) from e
    try:
        fd = os.open(path, _CREATE, _OWNER_FILE)
    except FileExistsError as e:
        with contextlib.suppress(OSError):  # gone again: it did exist
            _check_kind(path, path.lstat().st_mode)
        raise ProfileError("exists", path) from e
    except OSError as e:
        raise _failed("unwritable", path, e) from e
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(TEMPLATE.encode())
    except OSError as e:
        # It stays: by now the path can hold somebody else's file.
        raise _failed("incomplete", path, e) from e
    return path


def read() -> str | None:
    """The text of the profile as its owner wrote it, without a byte order
    mark, or None when there is none. The text is the owner's, but can hold
    anything: neutralize it before printing."""
    path = location()
    try:
        data = _read(path)
    except OSError as e:
        raise _failed("unreadable", path, e) from e
    if data is None:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        # `e.object`, not `data`: its positions start after a byte order mark.
        line = len((e.object[: e.start] + b"x").splitlines())
    # Outside the `except`: that error holds the whole file, and even
    # `from None` would keep it in __context__.
    raise ProfileError("not_utf8", path, f"line {line}")


def _read(path: Path) -> bytes | None:
    """The bytes at `path`, None when nothing is there. Its kind is checked
    before it is opened, as opening a device can have effects. What was opened
    must be the file found there before and after: where there is no
    O_NOFOLLOW, a link put there meanwhile was followed, and is not read."""
    try:
        found = path.lstat()
    except FileNotFoundError:
        return None
    _check_kind(path, found.st_mode)
    with os.fdopen(os.open(path, _READ), "rb") as file:
        opened = os.fstat(file.fileno())
        _check_kind(path, opened.st_mode)
        if not all(os.path.samestat(opened, s) for s in (found, path.lstat())):
            raise ProfileError("unreadable", path, "it was replaced meanwhile")
        return file.read()


def _check_kind(path: Path, mode: int) -> None:
    if stat.S_ISLNK(mode):
        raise ProfileError("link", path)
    if not stat.S_ISREG(mode):
        raise ProfileError("not_regular", path)


def _failed(problem: ProfileProblem, path: Path, e: OSError) -> ProfileError:
    return ProfileError(problem, path, e.strerror or str(e))
