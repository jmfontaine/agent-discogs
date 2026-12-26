"""The file of `--resume` on disk: who can read it, what is refused as one,
and one command at a time. What it holds is in `test_cli_resume.py`."""

from __future__ import annotations

import contextlib
import json
import os
import runpy
import signal
import stat
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path
from types import ModuleType

import pytest
from click.testing import CliRunner, Result

from agent_discogs import runfile
from agent_discogs.cli import cli
from tests.conftest import _FakeAPI, json_error


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> _FakeAPI:
    return _FakeAPI(monkeypatch, lambda path, _: {"id": 1, "title": path})


def _run(file: Path, *refs: str) -> Result:
    argv = ["tracks", *(refs or ("@r1", "@r2")), "--jsonl", "--resume", str(file)]
    return CliRunner().invoke(cli, argv)


def _kinds(file: Path) -> list[str]:
    return [json.loads(line)["kind"] for line in file.read_text().splitlines()]


@contextlib.contextmanager
def _umask(mask: int) -> Generator[None]:
    before = os.umask(mask)
    try:
        yield
    finally:
        os.umask(before)


@contextlib.contextmanager
def _seconds(limit: int) -> Generator[None]:
    """Fail, rather than hang, a block that waits for another process."""

    def late(*_: object) -> None:
        raise AssertionError(f"still waiting after {limit}s")

    previous = signal.signal(signal.SIGALRM, late)
    signal.alarm(limit)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


class TestPermissions:
    def test_a_new_file_is_its_owners_only(self, api: _FakeAPI, tmp_path: Path) -> None:
        file = tmp_path / "run.jsonl"
        with _umask(0):
            assert _run(file).exit_code == 0
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
        assert len(api.sends) == 2

    def test_an_existing_file_keeps_its_permissions(
        self, api: _FakeAPI, tmp_path: Path
    ) -> None:
        file = tmp_path / "run.jsonl"
        file.touch()
        file.chmod(0o644)
        assert _run(file).exit_code == 0
        assert stat.S_IMODE(file.stat().st_mode) == 0o644
        assert _kinds(file) == ["run", "result", "result"]
        assert len(api.sends) == 2


class TestRefusedKinds:
    def _refused(self, api: _FakeAPI, file: Path) -> str:
        with _seconds(5):
            error = json_error(_run(file))
        assert error["code"] == "invalid_argument"
        assert api.sends == []
        return error["message"]

    @pytest.mark.parametrize("saved", ["", "my notes\n", None])
    def test_a_symbolic_link(
        self, api: _FakeAPI, tmp_path: Path, saved: str | None
    ) -> None:
        """One to an empty file, to another file and to nothing."""
        target = tmp_path / "target"
        if saved is not None:
            target.write_text(saved)
        link = tmp_path / "run.jsonl"
        link.symlink_to(target)
        assert self._refused(api, link) == (
            f"--resume cannot use {link}: a symbolic link. Pass the file itself."
        )
        assert link.is_symlink()
        assert target.exists() == (saved is not None)
        assert saved is None or target.read_text() == saved

    def test_a_directory(self, api: _FakeAPI, tmp_path: Path) -> None:
        assert self._refused(api, tmp_path) == (
            f"--resume cannot use {tmp_path}: not a regular file."
        )

    def test_a_named_pipe_without_waiting(self, api: _FakeAPI, tmp_path: Path) -> None:
        pipe = tmp_path / "run.jsonl"
        os.mkfifo(pipe)
        assert "not a regular file" in self._refused(api, pipe)

    @pytest.mark.parametrize(
        "kind", ["pipe", "link", "followed link", "followed link, then a file"]
    )
    def test_one_put_there_after_the_check(
        self,
        api: _FakeAPI,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        kind: str,
    ) -> None:
        """What was opened is checked too, not only what the path named."""
        file = tmp_path / "run.jsonl"
        target = tmp_path / "target"
        if kind == "pipe":
            os.mkfifo(file)
        else:
            target.touch()
            file.symlink_to(target)

        if kind.startswith("followed"):  # no O_NOFOLLOW, as on Windows
            flags = runfile._FLAGS & ~os.O_NOFOLLOW
            monkeypatch.setattr(runfile, "_FLAGS", flags)
        real = Path.lstat
        calls: list[Path] = []

        def nothing_there_at_first(path: Path) -> os.stat_result:
            calls.append(path)
            if len(calls) == 1:
                raise FileNotFoundError
            if kind.endswith("then a file"):
                path.unlink()
                path.touch()
            return real(path)

        monkeypatch.setattr(Path, "lstat", nothing_there_at_first)
        message = self._refused(api, file)
        assert message.startswith(f"--resume cannot use {file}: ")
        assert kind == "pipe" or target.read_text() == ""


# Holds the run of `tracks @r1 @r2` as a command does, from "ready" until its
# stdin says to end it.
_HOLDER = """
import sys
from pathlib import Path
from agent_discogs.runfile import open_run

with open_run(Path(sys.argv[1]), "tracklist", ("@r1", "@r2"), {}) as run:
    run.begin()
    print("ready", flush=True)
    sys.stdin.readline()
"""


@contextlib.contextmanager
def _held(file: Path) -> Generator[subprocess.Popen[str]]:
    """Another process that has the run of `file` open."""
    with subprocess.Popen(  # noqa: S603  # our own script, on our own Python
        [sys.executable, "-c", _HOLDER, str(file)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as holder:
        try:
            assert holder.stdout is not None
            with _seconds(30):
                assert holder.stdout.readline() == "ready\n"
            yield holder
        finally:
            holder.kill()


class TestOneWriter:
    def test_a_second_command_fails_at_once(
        self, api: _FakeAPI, tmp_path: Path
    ) -> None:
        file = tmp_path / "run.jsonl"
        with _held(file) as holder:
            saved = file.read_bytes()
            with _seconds(5):
                error = json_error(_run(file))
            assert error == {
                "code": "invalid_argument",
                "message": f"{file} is in use by another --resume command. Wait "
                "until that one ends, or pass another file.",
            }
            assert api.sends == []
            assert file.read_bytes() == saved
            holder.communicate("\n", timeout=30)
        assert _run(file).exit_code == 0
        assert _kinds(file) == ["run", "result", "result"]
        assert len(api.sends) == 2

    def test_a_cut_line_is_not_repaired_under_the_writer(
        self, api: _FakeAPI, tmp_path: Path
    ) -> None:
        """What looks cut short may be a line being written."""
        file = tmp_path / "run.jsonl"
        with _held(file):
            with file.open("a") as other:
                other.write('{"kind":"resu')
            saved = file.read_bytes()
            assert "in use" in json_error(_run(file))["message"]
            assert file.read_bytes() == saved
        # The writer was killed: nothing to unlock by hand.
        resumed = _run(file)
        assert resumed.exit_code == 0
        assert resumed.stderr.startswith("resume: the last line was cut short")
        assert _kinds(file) == ["run", "result", "result"]
        assert len(api.sends) == 2

    def test_a_refused_file_is_free_again(self, api: _FakeAPI, tmp_path: Path) -> None:
        file = tmp_path / "run.jsonl"
        assert _run(file).exit_code == 0
        assert "another command" in json_error(_run(file, "@r3"))["message"]
        assert _run(file).exit_code == 0
        assert len(api.sends) == 2

    @pytest.mark.parametrize("held", [None, b"mine\n"])
    def test_a_file_system_without_locks_is_refused(
        self,
        api: _FakeAPI,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        held: bytes | None,
    ) -> None:
        def unsupported(_fd: int) -> None:
            raise OSError(95, "Operation not supported")

        monkeypatch.setattr(runfile, "_lock", unsupported)
        file = tmp_path / "run.jsonl"
        if held is not None:
            file.write_bytes(held)
        assert json_error(_run(file))["message"] == (
            f"--resume cannot use {file}: Operation not supported."
        )
        assert api.sends == []
        # An existing file is as it was; a new one stays behind, empty.
        assert file.read_bytes() == (held or b"")

    def test_the_lock_on_windows(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Windows bars other processes from reading a locked region, so the
        one byte locked lies past anything a run holds."""
        locked: list[tuple[int, int, int]] = []

        def locking(fd: int, mode: int, size: int) -> None:
            locked.append((os.lseek(fd, 0, os.SEEK_CUR), mode, size))

        msvcrt = ModuleType("msvcrt")
        monkeypatch.setattr(msvcrt, "LK_NBLCK", 2, raising=False)
        monkeypatch.setattr(msvcrt, "locking", locking, raising=False)
        monkeypatch.setitem(sys.modules, "msvcrt", msvcrt)
        with monkeypatch.context() as patch:
            patch.setattr(sys, "platform", "win32")
            windows = runpy.run_path(str(runfile.__file__))
        with (tmp_path / "run.jsonl").open("w+b") as file:
            windows["_lock"](file.fileno())
        assert locked == [(1 << 40, 2, 1)]
