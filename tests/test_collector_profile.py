"""Tests for `collector_profile`, called by a caller that is no CLI command:
what it raises, and what a write or a read that fails halfway leaves behind.
`test_cli_profile.py` covers the commands."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Generator
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from agent_discogs import collector_profile
from agent_discogs.cli import cli
from agent_discogs.collector_profile import ProfileError
from tests.conftest import text_error


@pytest.fixture
def file(tmp_path: Path) -> Path:
    path = collector_profile.location()
    assert path.is_relative_to(tmp_path)
    path.parent.mkdir(parents=True)
    return path


@pytest.mark.parametrize(
    ("content", "line"),
    [
        (b"private\n\xff", 2),
        (b"\xef\xbb\xbfA\n\xff", 2),
        (b"A\rB\r\n\r\nC \xff\n", 4),
        (b"\xff\xfe#\x00", 1),  # UTF-16
    ],
)
def test_a_text_that_is_not_utf8_is_in_no_part_of_the_error(
    file: Path, content: bytes, line: int
) -> None:
    file.write_bytes(content)
    with pytest.raises(ProfileError) as caught:
        collector_profile.read()
    error = caught.value
    assert (error.problem, error.path) == ("not_utf8", file)
    assert error.detail == f"line {line}"
    # The decoder's own exception holds the whole file.
    assert (error.__cause__, error.__context__) == (None, None)


def test_a_failed_write_deletes_nothing(
    file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The path can hold another file by then, which is not `create()`'s."""
    fdopen = os.fdopen

    @contextlib.contextmanager
    def _full(fd: int, mode: str) -> Generator[SimpleNamespace]:
        def _write(_: bytes) -> None:
            file.unlink()
            file.write_text("mine", encoding="utf-8")
            raise OSError(28, "No space left on device")

        with fdopen(fd, mode):
            yield SimpleNamespace(write=_write)

    monkeypatch.setattr(os, "fdopen", _full)
    result = CliRunner().invoke(cli, ["profile", "init"])
    assert text_error(result) == (
        f"✗ Could not finish writing {file}: No space left on device. The file "
        "may be incomplete: check it and move it away, then run agent-discogs "
        "profile init again.\n"
    )
    assert file.read_text(encoding="utf-8") == "mine"


def test_a_file_gone_after_it_refused_the_creation(
    file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _open(*_: object) -> None:
        raise FileExistsError(17, "File exists")

    monkeypatch.setattr(collector_profile, "open_new", _open)
    with pytest.raises(ProfileError) as caught:
        collector_profile.create()
    assert (caught.value.problem, caught.value.path) == ("exists", file)


def _pipe(file: Path, _: Path) -> None:
    os.mkfifo(file)


def _link(file: Path, target: Path) -> None:
    file.symlink_to(target)


def _link_to_it(file: Path, target: Path) -> None:
    file.symlink_to(target.with_name("mine"))


def _dangling(file: Path, target: Path) -> None:
    file.symlink_to(target.with_name("nothing"))


def _nothing(_: Path, __: Path) -> None:
    """The file is gone: it was there, so it is not reported as absent."""


def _file(file: Path, target: Path) -> None:
    target.replace(file)


@pytest.mark.skipif(os.name == "nt", reason="needs named pipes and links")
@pytest.mark.parametrize("follows", [False, True])
@pytest.mark.parametrize("put", [_pipe, _link, _link_to_it, _dangling, _nothing, _file])
def test_what_takes_its_place_before_it_is_opened_is_not_read(
    put: Callable[[Path, Path], None],
    file: Path,
    follows: bool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Between the check of its kind and its opening. The check after it holds
    on its own: with an open that `follows` links, nothing is read either. A
    pipe is not waited for."""
    file.write_text("mine", encoding="utf-8")
    target = tmp_path / "other"
    target.write_text("another file", encoding="utf-8")
    os_open = os.open

    def _open(path: Path, flags: int) -> int:
        file.rename(tmp_path / "mine")  # keeps its inode, so none reuses it
        put(file, target)
        return os_open(path, flags & ~os.O_NOFOLLOW if follows else flags)

    monkeypatch.setattr(os, "open", _open)
    with pytest.raises(ProfileError) as caught:
        collector_profile.read()
    problem = "not_regular" if put is _pipe else "unreadable"
    assert (caught.value.problem, caught.value.path) == (problem, file)
