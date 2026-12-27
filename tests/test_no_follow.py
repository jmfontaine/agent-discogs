"""Tests for `no_follow`: a link at the path is refused by the open itself.

What a caller sees is tested with the calls of this system and, off Windows,
with those of Windows too, over `_Kernel`: it follows a link, or not, as
Microsoft documents `CreateFileW`, but only a run on Windows proves the calls
themselves. `TestWindowsHandles` runs over it alone."""

from __future__ import annotations

import ctypes
import errno
import os
import runpy
import stat
import sys
from collections.abc import Callable, Generator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from click.testing import CliRunner

from agent_discogs import collector_profile, no_follow
from agent_discogs.cli import cli
from agent_discogs.collector_profile import ProfileError
from tests.conftest import text_error

_ON_WINDOWS = os.name == "nt"
_REPARSE_FLAG = 0x00200000  # FILE_FLAG_OPEN_REPARSE_POINT
_SYMLINK = 0xA000000C  # IO_REPARSE_TAG_SYMLINK
_CLOUD = 0x9000001A  # IO_REPARSE_TAG_CLOUD: a file whose data is elsewhere
_HANDLES = 0x1000  # a handle is not a descriptor


class _Stat:
    """What `os.fstat` found, and the attributes that Windows adds."""

    def __init__(self, found: os.stat_result, attributes: int) -> None:
        self._found = found
        self.st_file_attributes = attributes

    def __getattr__(self, name: str) -> Any:
        return getattr(self._found, name)


class _Kernel:
    """The calls of kernel32 and msvcrt over the files of this system."""

    def __init__(self) -> None:
        self.tags: dict[int, int] = {}  # of the reparse points, by descriptor
        self.held: set[int] = set()
        self.cloud = False  # whether every file is one of a cloud folder
        self.followed: list[str] = []  # the links
        self.failing = ""  # the call that fails
        self.error = 0

    def prototype(self, *_: object, use_last_error: bool) -> Callable[..., Any]:
        assert use_last_error
        calls = {
            "CreateFileW": self._create,
            "ReOpenFile": self._reopen,
            "GetFileInformationByHandleEx": self._information,
            "CloseHandle": lambda handle: self.close(handle - _HANDLES),
        }
        return lambda spec: calls[spec[0]]

    def _held(self, opened: Callable[[], int], tag: int = 0) -> int | None:
        try:
            fd = opened()
        except OSError as e:
            self.error = e.errno or 0
            return ctypes.c_void_p(-1).value
        self.held.add(fd)
        if tag:
            self.tags[fd] = tag
        return fd + _HANDLES

    def _create(self, *args: Any) -> int | None:
        path, _, _, _, disposition, flags, _ = args
        itself = flags & _REPARSE_FLAG
        where = path if itself else os.path.realpath(path)
        if not itself and Path(path).is_symlink():
            self.followed.append(path)
        if disposition == 1:  # CREATE_NEW
            new = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            return self._held(lambda: os.open(where, new))
        if itself and Path(path).is_symlink():
            return self._held(lambda: os.open(os.devnull, os.O_RDONLY), _SYMLINK)
        tag = _CLOUD if self.cloud and itself else 0
        return self._held(lambda: os.open(where, os.O_RDONLY), tag)

    def _reopen(self, handle: int, _: int, __: int, flags: int) -> int | None:
        assert not flags & _REPARSE_FLAG
        return self._held(lambda: os.dup(handle - _HANDLES))

    def _information(self, handle: int, kind: int, found: Any, size: int) -> bool:
        assert (kind, size) == (9, 8)  # FileAttributeTagInfo
        found._obj.tag = self.tags[handle - _HANDLES]
        self.error = errno.EIO
        return self.failing != "information"

    def descriptor(self, handle: int, _: int) -> int:
        if self.failing == "descriptor":
            raise OSError(errno.EMFILE, os.strerror(errno.EMFILE))
        return handle - _HANDLES

    def close(self, fd: int) -> None:
        self.held.discard(fd)
        self.tags.pop(fd, None)
        self._close(fd)

    _close = staticmethod(os.close)


@pytest.fixture
def kernel(monkeypatch: pytest.MonkeyPatch) -> Generator[_Kernel]:
    """`no_follow` as Windows runs it, for its callers too."""
    kernel = _Kernel()
    msvcrt: Any = ModuleType("msvcrt")
    msvcrt.open_osfhandle = kernel.descriptor
    msvcrt.get_osfhandle = lambda fd: fd + _HANDLES
    fstat = os.fstat

    def _fstat(fd: int) -> _Stat:
        reparse = stat.FILE_ATTRIBUTE_REPARSE_POINT if fd in kernel.tags else 0
        return _Stat(fstat(fd), reparse)

    def _error(number: int) -> OSError:
        return OSError(number, "in the words of Windows")

    monkeypatch.setitem(sys.modules, "msvcrt", msvcrt)
    monkeypatch.setattr(ctypes, "WinDLL", str, raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", kernel.prototype, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: kernel.error, raising=False)
    monkeypatch.setattr(ctypes, "WinError", _error, raising=False)
    monkeypatch.setattr(os, "O_NOINHERIT", 0x80, raising=False)
    monkeypatch.setattr(os, "close", kernel.close)
    monkeypatch.setattr(os, "fstat", _fstat)
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", "win32")
        windows = runpy.run_path(str(no_follow.__file__))
    for module in (no_follow, collector_profile):
        for name in ("open_existing", "open_new"):
            monkeypatch.setattr(module, name, windows[name])
    yield kernel
    assert kernel.followed == []


@pytest.fixture(
    params=[
        "native",
        pytest.param(
            "windows",
            marks=pytest.mark.skipif(_ON_WINDOWS, reason="native covers it"),
        ),
    ]
)
def system(request: pytest.FixtureRequest) -> str:
    if request.param == "windows":
        request.getfixturevalue("kernel")
    return request.param


@pytest.fixture
def linked(tmp_path: Path) -> Path:
    """A name for a link, on a system that lets this user make one."""
    probe = tmp_path / "probe"
    try:
        probe.symlink_to(tmp_path)
    except OSError:
        pytest.skip("this user cannot make a link")
    probe.unlink()
    return tmp_path / "linked"


@pytest.mark.usefixtures("system")
def test_a_file_is_opened_and_a_new_one_made(tmp_path: Path) -> None:
    path = tmp_path / "file"
    with os.fdopen(no_follow.open_new(path), "wb") as file:
        file.write(b"a\r\nb")
    with os.fdopen(no_follow.open_existing(path), "rb") as file:
        assert file.read() == b"a\r\nb"


@pytest.mark.usefixtures("system")
@pytest.mark.parametrize("target", ["file", "nothing"])
def test_a_link_is_refused_and_its_target_left_alone(
    target: str, linked: Path, tmp_path: Path
) -> None:
    (tmp_path / "file").write_text("another file", encoding="utf-8")
    linked.symlink_to(tmp_path / target)
    with pytest.raises(OSError, match=r"link|exist") as caught:
        no_follow.open_existing(linked)
    assert not isinstance(caught.value, FileNotFoundError)
    with pytest.raises(FileExistsError):
        no_follow.open_new(linked)
    assert linked.is_symlink()
    assert not (tmp_path / "nothing").exists()
    assert (tmp_path / "file").read_text(encoding="utf-8") == "another file"


@pytest.mark.usefixtures("system")
def test_a_directory_on_the_way_can_be_a_link(linked: Path, tmp_path: Path) -> None:
    linked.symlink_to(tmp_path, target_is_directory=True)
    os.close(no_follow.open_new(linked / "file"))
    os.close(no_follow.open_existing(linked / "file"))


@pytest.mark.usefixtures("system")
def test_an_error_is_in_the_words_of_the_system(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError) as caught:
        no_follow.open_existing(tmp_path / "nothing")
    assert caught.value.strerror == os.strerror(errno.ENOENT)


@pytest.mark.usefixtures("linked", "system")
@pytest.mark.parametrize("call", ["read", "create"])
def test_a_link_put_at_the_profile_as_it_is_opened_is_not_followed(
    call: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After every check of `collector_profile`, before the system's open."""
    path = collector_profile.location()
    path.parent.mkdir(parents=True)
    target = tmp_path / "target"
    if call == "read":
        path.write_text("mine", encoding="utf-8")
        target.write_text("another file", encoding="utf-8")
    name = "open_existing" if call == "read" else "open_new"
    opens = getattr(collector_profile, name)
    opened: list[int] = []

    def _late(at: Path) -> int:
        at.unlink(missing_ok=True)
        at.symlink_to(target)
        opened.append(opens(at))
        return opened[0]

    monkeypatch.setattr(collector_profile, name, _late)
    with pytest.raises(ProfileError) as caught:
        getattr(collector_profile, call)()
    assert opened == []  # refused by the open, not by a check after it
    problem = "unreadable" if call == "read" else "link"
    assert (caught.value.problem, caught.value.path) == (problem, path)
    assert target.exists() == (call == "read")


@pytest.mark.skipif(_ON_WINDOWS, reason="needs the stand-in")
class TestWindowsHandles:
    def test_a_file_of_a_cloud_folder_is_no_link(
        self, kernel: _Kernel, tmp_path: Path
    ) -> None:
        """It is a reparse point too, whose data the system has to fetch."""
        (tmp_path / "file").write_bytes(b"far away")
        kernel.cloud = True
        with os.fdopen(no_follow.open_existing(tmp_path / "file"), "rb") as file:
            assert len(kernel.held) == 1
            assert kernel.tags == {}
            assert file.read() == b"far away"

    @pytest.mark.parametrize("failing", ["descriptor", "information"])
    def test_a_failure_on_the_way_leaves_nothing_open(
        self, failing: str, kernel: _Kernel, tmp_path: Path
    ) -> None:
        (tmp_path / "file").touch()
        kernel.cloud, kernel.failing = True, failing
        with pytest.raises(OSError, match=r"\w") as caught:
            no_follow.open_existing(tmp_path / "file")
        number = errno.EMFILE if failing == "descriptor" else errno.EIO
        assert caught.value.errno == number
        assert kernel.held == set()

    def test_with_no_descriptor_left_no_file_is_made(
        self, kernel: _Kernel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A retry would find the file, and refuse it as one that exists."""

        os_open = os.open

        def _none_left(path: str, *args: int) -> int:
            if path == os.devnull:
                raise OSError(errno.EMFILE, os.strerror(errno.EMFILE))
            return os_open(path, *args)

        kernel.failing = "descriptor"
        monkeypatch.setattr(os, "open", _none_left)
        with pytest.raises(OSError, match=os.strerror(errno.EMFILE)):
            no_follow.open_new(tmp_path / "file")
        assert not (tmp_path / "file").exists()
        assert kernel.held == set()

    def test_a_refused_link_leaves_nothing_open(
        self, kernel: _Kernel, linked: Path, tmp_path: Path
    ) -> None:
        linked.symlink_to(tmp_path)
        with pytest.raises(OSError, match="it is a link"):
            no_follow.open_existing(linked)
        assert kernel.held == set()


@pytest.mark.skipif(_ON_WINDOWS, reason="Windows has its own way")
def test_a_system_that_can_only_follow_links_opens_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(os, "O_NOFOLLOW")
    path = collector_profile.location()
    problem = "this system cannot open a file without following links"
    result = CliRunner().invoke(cli, ["profile", "init"])
    assert f"Cannot create {path}: {problem}." in text_error(result)
    assert not path.exists()
    path.write_text("mine", encoding="utf-8")
    result = CliRunner().invoke(cli, ["profile", "show"])
    assert f"Cannot read {path}: {problem}." in text_error(result)
