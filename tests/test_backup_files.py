"""Tests for `backup_files`: a new private file for each backup, whole or not
there at all, and nothing that was in the directory changed."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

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


def _no_links(*_: object) -> None:
    raise NotImplementedError


@pytest.mark.parametrize("call", [(os, "fsync"), (Path, "replace")])
@pytest.mark.parametrize("error", [OSError(28, "No space left"), KeyboardInterrupt()])
def test_a_write_that_fails_or_is_interrupted_leaves_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    call: tuple[object, str],
    error: BaseException,
) -> None:
    (tmp_path / "x.json").write_bytes(b"earlier")

    def _fail(*_: object) -> None:
        raise error

    monkeypatch.setattr(*call, _fail)
    if call[1] == "replace":  # called only without hard links
        monkeypatch.setattr(Path, "hardlink_to", _no_links)
    expected = BackupFileError if isinstance(error, OSError) else KeyboardInterrupt
    with pytest.raises(expected) as caught:
        publish(tmp_path, "x", b"new")
    if isinstance(error, OSError):
        assert (
            str(caught.value) == f"cannot write a backup in {tmp_path}: {error.args[1]}"
        )
    assert _names(tmp_path) == ["x.json"]
    assert (tmp_path / "x.json").read_bytes() == b"earlier"


@pytest.mark.parametrize("links", [True, False])
def test_a_file_made_meanwhile_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, links: bool
) -> None:
    link, calls = Path.hardlink_to, []

    def _link(path: Path, target: Path) -> None:
        if not calls:
            path.write_bytes(b"theirs")
        calls.append(path)
        if not links:
            raise OSError(45, "Operation not supported")
        link(path, target)

    monkeypatch.setattr(Path, "hardlink_to", _link)
    assert publish(tmp_path, "x", b"new") == tmp_path / "x-2.json"
    assert (tmp_path / "x.json").read_bytes() == b"theirs"
    assert (tmp_path / "x-2.json").read_bytes() == b"new"
    assert _names(tmp_path) == ["x-2.json", "x.json"]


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
