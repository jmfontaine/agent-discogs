"""Tests for `backup_files`: a new private file for each backup, whole or not
there at all, and nothing that was in the directory changed."""

from __future__ import annotations

import contextlib
import ctypes
import errno
import itertools
import os
import runpy
import secrets
import stat
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_discogs import backup_files
from agent_discogs.backup_files import BackupFileError, make_directory, publish


def _names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


def test_a_name_already_taken_gets_a_number(tmp_path: Path) -> None:
    (tmp_path / "x.json").write_bytes(b"earlier")
    (tmp_path / "x-2.json").symlink_to(tmp_path / "nowhere")
    assert publish(tmp_path, "x", b"new") == tmp_path / "x-3.json"
    assert publish(tmp_path, "x", b"newer") == tmp_path / "x-4.json"
    assert (tmp_path / "x.json").read_bytes() == b"earlier"
    assert (tmp_path / "x-3.json").read_bytes() == b"new"
    assert _names(tmp_path) == ["x-2.json", "x-3.json", "x-4.json", "x.json"]


@pytest.mark.skipif(sys.platform == "win32", reason="no file modes")
def test_what_it_creates_is_for_its_owner_only(tmp_path: Path) -> None:
    directory = tmp_path / "a" / "b"
    make_directory(directory)
    path = publish(directory, "x", b"")
    modes = [stat.S_IMODE(p.stat().st_mode) for p in (directory.parent, directory)]
    assert modes == [0o700, 0o700]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.fixture(params=["hard link", "rename"])
def step(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Each way to give a file its name. The rename is this system's own call."""
    if request.param == "rename":
        if sys.platform == "linux" and not hasattr(ctypes.CDLL(None), "renameat2"):
            pytest.skip("this C library has no renameat2")
        _remove_links(monkeypatch)
    return request.param


def _remove_links(monkeypatch: pytest.MonkeyPatch) -> None:
    def _link(*_: object) -> None:
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(Path, "hardlink_to", _link)


def _saved(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in directory.glob("*.json")}


def _publish_watched(directory: Path, look: Callable[[], None]) -> None:
    """`publish()`, with `look` called before and after every call it makes, down
    to those of the system: all that another program could see on the way, and
    all that a process killed on the way could leave."""
    earlier = sys.getprofile()
    sys.setprofile(lambda *_: look())
    try:
        publish(directory, "x", b"new")
    finally:
        sys.setprofile(earlier)


@pytest.mark.usefixtures("step")
def test_the_final_name_never_holds_an_unfinished_file(tmp_path: Path) -> None:
    (tmp_path / "x.json").write_bytes(b"earlier")
    seen = []
    _publish_watched(tmp_path, lambda: seen.append(_saved(tmp_path)))
    before, after = {"x.json": b"earlier"}, {"x.json": b"earlier", "x-2.json": b"new"}
    changes = [found for found, _ in itertools.groupby(seen)]
    assert changes == [before, after]
    assert _names(tmp_path) == ["x-2.json", "x.json"]


# An interruption right before the file is closed leaves that to Python.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
@pytest.mark.usefixtures("step")
def test_an_interruption_at_any_moment_leaves_a_whole_file_or_none(
    tmp_path: Path,
) -> None:
    before, after = {"x.json": b"earlier"}, {"x.json": b"earlier", "x-2.json": b"new"}
    left = []
    for moment in itertools.count():
        directory = tmp_path / str(moment)
        directory.mkdir()
        (directory / "x.json").write_bytes(b"earlier")
        calls = itertools.count()

        def _interrupt(
            calls: Iterator[int] = calls, moment: int = moment, to: Path = directory
        ) -> None:
            # Once all is written: before, a file could stay open.
            written = any(path.read_bytes() == b"new" for path in to.iterdir())
            if written and next(calls) == moment:
                raise KeyboardInterrupt

        try:
            _publish_watched(directory, _interrupt)
        except KeyboardInterrupt:
            left.append(_saved(directory))
        else:
            break
    assert [found for found, _ in itertools.groupby(left)] == [before, after]


@pytest.mark.usefixtures("step")
def test_a_file_that_arrives_at_any_moment_is_left_alone(tmp_path: Path) -> None:
    arrived = []
    for moment in itertools.count():
        directory = tmp_path / str(moment)
        directory.mkdir()
        calls = itertools.count()

        def _arrive(
            calls: Iterator[int] = calls, moment: int = moment, to: Path = directory
        ) -> None:
            # Another program that also leaves a finished file alone.
            if next(calls) == moment and not any(_saved(to).values()):
                (to / "x.json").write_bytes(b"theirs")
                arrived.append(moment)

        _publish_watched(directory, _arrive)
        if next(calls) <= moment:
            break
        theirs = {"x.json": b"theirs", "x-2.json": b"new"}
        assert _saved(directory) == (
            theirs if moment in arrived else {"x.json": b"new"}
        )
    assert arrived


@pytest.mark.usefixtures("step")
@pytest.mark.parametrize("error", [OSError(28, "No space left"), KeyboardInterrupt()])
def test_a_write_that_fails_or_is_interrupted_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    (tmp_path / "x.json").write_bytes(b"earlier")

    def _fail(*_: object) -> None:
        raise error

    monkeypatch.setattr(os, "fsync", _fail)
    expected = BackupFileError if isinstance(error, OSError) else KeyboardInterrupt
    with pytest.raises(expected) as caught:
        publish(tmp_path, "x", b"new")
    if isinstance(error, OSError):
        assert (
            str(caught.value) == f"cannot write a backup in {tmp_path}: {error.args[1]}"
        )
    assert _names(tmp_path) == ["x.json"]
    assert (tmp_path / "x.json").read_bytes() == b"earlier"


def _library(number: int | None) -> SimpleNamespace:
    """A C library whose renames all fail with `number`, or that has none."""
    if number is None:
        return SimpleNamespace()

    def _fail(*_: object) -> int:
        ctypes.set_errno(number)
        return -1

    return SimpleNamespace(renamex_np=_fail, renameat2=_fail)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows renames by itself")
@pytest.mark.parametrize(
    ("missing", "reason"),
    [
        ("module", "its file system cannot add a finished file"),
        ("platform", "its file system cannot add a finished file"),
        (None, "its file system cannot add a finished file"),
        (errno.EINVAL, "its file system cannot add a finished file"),
        (errno.ENOTSUP, "its file system cannot add a finished file"),
        (errno.EACCES, os.strerror(errno.EACCES)),
    ],
)
def test_without_a_safe_way_to_name_a_file_nothing_is_added(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: object, reason: str
) -> None:
    (tmp_path / "x.json").write_bytes(b"earlier")
    _remove_links(monkeypatch)
    if missing == "module":
        monkeypatch.setattr(backup_files, "ctypes", None)
    elif missing == "platform":
        monkeypatch.setattr(sys, "platform", "sunos5")
    else:
        library = _library(missing if isinstance(missing, int) else None)
        monkeypatch.setattr(ctypes, "CDLL", lambda *_, **__: library)
    calls = (
        lambda: publish(tmp_path, "x", b"new"),  # taken
        lambda: publish(tmp_path, "y", b"new"),
        lambda: make_directory(tmp_path),  # before a caller reads anything
    )
    for call in calls:
        with pytest.raises(BackupFileError) as caught:
            call()
        assert str(caught.value).startswith(
            f"cannot write a backup in {tmp_path}: {reason}"
        )
    assert _names(tmp_path) == ["x.json"]
    assert (tmp_path / "x.json").read_bytes() == b"earlier"


def test_a_hard_link_that_fails_for_another_reason_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _full(*_: object) -> None:
        raise OSError(errno.ENOSPC, "No space left")

    monkeypatch.setattr(Path, "hardlink_to", _full)
    monkeypatch.setattr(sys, "platform", "sunos5")  # no exclusive rename known
    with pytest.raises(BackupFileError, match=r": No space left$"):
        publish(tmp_path, "x", b"new")
    assert _names(tmp_path) == []


def test_python_without_ctypes_still_publishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "ctypes", None)
    module = runpy.run_path(backup_files.__file__)
    assert module["ctypes"] is None
    assert module["publish"](tmp_path, "x", b"new").read_bytes() == b"new"


@pytest.mark.parametrize("taken", [1, 2])
def test_trying_a_directory_leaves_the_files_of_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, taken: int
) -> None:
    monkeypatch.setattr(secrets, "token_hex", lambda _: "a")
    theirs = tmp_path / f".check-{taken}.a.partial"
    theirs.write_bytes(b"theirs")
    with contextlib.suppress(BackupFileError):
        make_directory(tmp_path)
    assert _names(tmp_path) == [theirs.name]
    assert theirs.read_bytes() == b"theirs"


@pytest.mark.parametrize(
    "call", [make_directory, lambda directory: publish(directory, "x", b"new")]
)
def test_an_interruption_after_the_rename_leaves_the_files_of_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call: Callable[[Path], object]
) -> None:
    """Another program sees the temporary name become free, and takes it."""

    def _rename(partial: Path, path: Path) -> None:
        partial.replace(path)
        partial.write_bytes(b"theirs")
        raise KeyboardInterrupt

    monkeypatch.setattr(backup_files, "_rename", _rename)
    _remove_links(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        call(tmp_path)
    assert b"theirs" in [path.read_bytes() for path in tmp_path.iterdir()]


def test_windows_renames_without_hard_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Python's rename there refuses a taken name, as this one does. What another
    program then puts under the temporary name is not ours to remove."""

    def _rename(partial: Path, path: Path) -> None:
        os.link(partial, path)
        partial.unlink()
        partial.write_bytes(b"theirs")

    (tmp_path / "x.json").write_bytes(b"earlier")
    monkeypatch.setattr(Path, "rename", _rename)
    _remove_links(monkeypatch)
    monkeypatch.setattr(sys, "platform", "win32")
    assert publish(tmp_path, "x", b"new") == tmp_path / "x-2.json"
    assert _saved(tmp_path) == {"x.json": b"earlier", "x-2.json": b"new"}
    assert [p.read_bytes() for p in tmp_path.glob(".*.partial")] == [b"theirs"]


def test_a_directory_that_is_a_file_is_refused(tmp_path: Path) -> None:
    file = tmp_path / "file"
    file.write_bytes(b"mine")
    for directory in (file, file / "below"):
        with pytest.raises(BackupFileError):
            make_directory(directory)
    assert file.read_bytes() == b"mine"


def test_a_directory_that_exists_keeps_its_permissions(tmp_path: Path) -> None:
    directory = tmp_path / "shared"
    directory.mkdir(0o755)
    before = directory.stat().st_mode
    make_directory(directory)
    assert directory.stat().st_mode == before
    assert _names(directory) == []
