"""Tests for `keychain` against the real `/usr/bin/security`, which the fake
program of `fake_keychain` stands in for everywhere else: the exit status of
a missing item, the `security -i` command `write()` sends on stdin and the
hex form of the token.

Opt-in (`macos_keychain` marker, `just test-keychain`) and macOS only. Each
test works in a disposable keychain it creates under `tmp_path` and deletes
afterwards, even when the test fails, and points `keychain._KEYCHAIN` at it,
so the login keychain is never read or changed. Every token is synthetic."""

from __future__ import annotations

import contextlib
import re
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path

import pytest

from agent_discogs import keychain

pytestmark = [
    pytest.mark.macos_keychain,
    pytest.mark.skipif(
        sys.platform != "darwin", reason="needs the macOS security program"
    ),
]

_SECURITY = "/usr/bin/security"
_NAME = "agent-discogs-test.keychain"
# Unlocks the disposable keychain only; it never holds a real token.
_PASSWORD = "agent-discogs-test"  # noqa: S105
# Two distinct tokens with the spaces and quotes a `security -i` command line
# would otherwise need quoted; write() sends them hex-encoded (`-X`) instead.
_FIRST = 'synthetic "token" #1'
_SECOND = "synthetic 'token' #2"


def _run(*args: str) -> None:
    subprocess.run(  # noqa: S603  # a fixed program and arguments, no shell
        [_SECURITY, *args], check=True, capture_output=True, text=True, timeout=30
    )


def _files(path: Path) -> list[Path]:
    """The files `security` may have created for `path` (it may append `-db`)."""
    candidates = (path, path.with_name(f"{path.name}-db"))
    return [candidate for candidate in candidates if candidate.exists()]


@contextlib.contextmanager
def _disposable_keychain(
    monkeypatch: pytest.MonkeyPatch, root: Path
) -> Generator[Path]:
    """An unlocked, empty keychain under `root` that `keychain` uses instead of
    the login keychain; deleted on exit, whatever happened inside. Raises
    before any `keychain` call when that isolation cannot be set up."""
    path = root / _NAME
    if not re.fullmatch(r"[\w./-]+", str(path)):
        # write() sends the keychain's name unquoted on a `security -i` line,
        # whose parser splits on whitespace and reads quotes and backslashes;
        # an allowlist keeps clear of all three.
        pytest.fail(f"unsupported characters in the disposable keychain's path: {path}")
    try:
        _run("create-keychain", "-p", _PASSWORD, str(path))
        if not _files(path):
            pytest.fail(f"security create-keychain made no file for {path}")
        _run("set-keychain-settings", str(path))  # no timeout, so it never locks
        _run("unlock-keychain", "-p", _PASSWORD, str(path))
        monkeypatch.setattr(keychain, "_KEYCHAIN", str(path))
        # Only now may `keychain` run: `_isolate_env` made it unavailable.
        monkeypatch.setattr(keychain, "available", lambda: True)
        if str(path) != keychain._KEYCHAIN or keychain._SECURITY != _SECURITY:
            pytest.fail("keychain does not use the disposable keychain")
        yield path
    finally:
        if _files(path):  # also after a create-keychain that failed halfway
            _run("delete-keychain", str(path))


@pytest.fixture
def disposable_keychain(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Generator[Path]:
    with _disposable_keychain(monkeypatch, tmp_path) as path:
        yield path


@pytest.mark.usefixtures("disposable_keychain")
def test_a_missing_item_is_none_and_not_deleted() -> None:
    assert keychain.read() is None
    assert keychain.delete() is False


@pytest.mark.usefixtures("disposable_keychain")
def test_write_read_replace_and_delete() -> None:
    keychain.write(_FIRST)
    assert keychain.read() == _FIRST
    keychain.write(_SECOND)  # the same service and account: replaced
    assert keychain.read() == _SECOND
    assert keychain.delete() is True
    assert keychain.read() is None
    assert keychain.delete() is False


def _fail_inside(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    with _disposable_keychain(monkeypatch, root) as path:
        keychain.write(_FIRST)
        assert _files(path)
        raise RuntimeError("inside")


def test_the_keychain_is_deleted_after_a_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(RuntimeError, match="inside"):
        _fail_inside(monkeypatch, tmp_path)
    assert _files(tmp_path / _NAME) == []
