"""Tests for `keychain`: what it asks `security` and what it makes of the
answer, against the fake program `fake_keychain` installs."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from agent_discogs import keychain
from tests.conftest import FakeKeychain

_ENTERED = "s3cr3t-T0k3n~!"


@pytest.mark.parametrize(
    ("platform", "expected"), [("darwin", True), ("linux", False), ("win32", False)]
)
def test_available_on_macos_only(
    platform: str, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.undo()  # drop the stand-in `_isolate_env` puts in its place
    monkeypatch.setattr(sys, "platform", platform)
    assert keychain.available() is expected


def test_write_then_read_returns_the_token(fake_keychain: FakeKeychain) -> None:
    keychain.write(_ENTERED)
    assert keychain.read() == _ENTERED
    assert fake_keychain.stored == _ENTERED


def test_a_second_write_replaces_the_first(fake_keychain: FakeKeychain) -> None:
    keychain.write("first")
    keychain.write("second")
    assert keychain.read() == "second"
    writes = [call["stdin"] for call in fake_keychain.calls if call["argv"] == ["-i"]]
    assert ["-U" in stdin.split() for stdin in writes] == [True, True]


def test_delete_says_whether_a_token_was_stored(fake_keychain: FakeKeychain) -> None:
    fake_keychain.stored = _ENTERED
    assert keychain.delete() is True
    assert keychain.delete() is False
    assert fake_keychain.stored is None


@pytest.mark.usefixtures("fake_keychain")
def test_read_with_nothing_stored_is_none() -> None:
    assert keychain.read() is None


def test_read_without_the_keychain_runs_nothing(
    fake_keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_keychain.stored = _ENTERED
    monkeypatch.setattr(keychain, "available", lambda: False)
    assert keychain.read() is None
    assert fake_keychain.calls == []


@pytest.mark.parametrize(
    ("call", "action"),
    [
        (keychain.read, keychain.READ),
        (lambda: keychain.write(_ENTERED), keychain.STORE),
        (keychain.delete, keychain.REMOVE),
    ],
    ids=["read", "write", "delete"],
)
@pytest.mark.parametrize(
    ("stderr", "detail"),
    [
        (
            "security: User interaction is not allowed.\n",
            "security: User interaction is not allowed.",
        ),
        ("", "exit status 36"),
    ],
    ids=["stderr", "silent"],
)
def test_a_failing_program_raises_what_it_said(
    fake_keychain: FakeKeychain,
    call: Callable[[], object],
    action: str,
    stderr: str,
    detail: str,
) -> None:
    fake_keychain.fail(stderr)
    with pytest.raises(keychain.KeychainError) as caught:
        call()
    assert (caught.value.action, caught.value.detail) == (action, detail)
    assert str(caught.value) == f"could not {action}: {detail}"


def test_a_read_that_hangs_gives_up(
    fake_keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_keychain.hang()
    monkeypatch.setattr(keychain, "_READ_TIMEOUT", 0.2)
    with pytest.raises(keychain.KeychainError) as caught:
        keychain.read()
    assert caught.value.detail == (
        "no answer after 0.2s (the keychain may be waiting for its password)"
    )


@pytest.mark.usefixtures("fake_keychain")
def test_a_missing_program_is_a_keychain_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(keychain, "_SECURITY", str(tmp_path / "absent"))
    with pytest.raises(keychain.KeychainError) as caught:
        keychain.read()
    assert caught.value.action == keychain.READ
    assert "absent" in caught.value.detail


def test_the_token_is_never_an_argument(fake_keychain: FakeKeychain) -> None:
    keychain.write(_ENTERED)
    keychain.read()
    keychain.delete()
    payload = _ENTERED.encode().hex()
    argv = [arg for call in fake_keychain.calls for arg in call["argv"]]
    assert [arg for arg in argv if _ENTERED in arg or payload in arg] == []
    assert payload in fake_keychain.calls[0]["stdin"]
    assert _ENTERED not in fake_keychain.calls[0]["stdin"]


def test_every_call_names_the_login_keychain(fake_keychain: FakeKeychain) -> None:
    """Not the default keychain, which a user may have changed."""
    keychain.write(_ENTERED)
    keychain.read()
    keychain.delete()
    write, read, delete = fake_keychain.calls
    assert write["stdin"].split()[-1] == "login.keychain"
    assert read["argv"][-1] == delete["argv"][-1] == "login.keychain"


def test_a_failed_write_hides_the_token(fake_keychain: FakeKeychain) -> None:
    payload = _ENTERED.encode().hex()
    fake_keychain.fail(f"security: could not add -X {payload}")
    with pytest.raises(keychain.KeychainError) as caught:
        keychain.write(_ENTERED)
    assert caught.value.detail == "security: could not add -X <token>"
    assert payload not in str(caught.value)
    assert _ENTERED not in str(caught.value)
