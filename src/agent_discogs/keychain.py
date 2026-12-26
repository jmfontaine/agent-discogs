"""The Discogs token `auth login` stores in the macOS login Keychain.

One generic password item (service `SERVICE`, account `ACCOUNT`) in the login
keychain, read and written through `/usr/bin/security`, so the CLI needs no
new dependency and macOS shows no dialog when the Python binary changes.
Every call names the login keychain (`_KEYCHAIN`): without one, `security`
adds to the default keychain, which a user may have changed. Every other
system has no store: `available()` is false there, `read()` returns `None`
and only `DISCOGS_TOKEN` authenticates.

The token never enters a process argument list: `write()` sends its command
to `security -i` on stdin, with the token hex-encoded (`-X`), so no quoting
rule applies. This module imports nothing from the package.
"""

from __future__ import annotations

import subprocess
import sys

SERVICE = "agent-discogs"  # the item's service name (also its label)
ACCOUNT = "token"  # the item's account name
NAME = "macOS Keychain"  # how every message names the store
# KeychainError.action values: what failed, as `could not <action>` reads it.
READ = "read the stored token"
STORE = "store the token"
REMOVE = "remove the stored token"
_SECURITY = "/usr/bin/security"  # tests point this at a fake program
# The login keychain, by the name `security` resolves in ~/Library/Keychains
# (login.keychain-db), so no call needs `security login-keychain` first.
# tests/test_keychain_macos.py points this at a disposable keychain.
_KEYCHAIN = "login.keychain"
_NOT_FOUND = 44  # errSecItemNotFound (-25300) as an exit status
# A locked keychain can open a password dialog that an unattended agent never
# answers; only read() runs unattended, so only it gives up.
_READ_TIMEOUT = 30.0  # seconds


class KeychainError(Exception):
    """`security` failed, timed out or could not run. `action` is one of
    `READ`, `STORE`, `REMOVE`; `detail` is what went wrong, never the token."""

    def __init__(self, action: str, detail: str) -> None:
        super().__init__(f"could not {action}: {detail}")
        self.action = action
        self.detail = detail


def available() -> bool:
    """Whether this system has the Keychain (macOS)."""
    return sys.platform == "darwin"


def _security(
    action: str, *args: str, stdin: str | None = None, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    try:
        # A fixed program and arguments built in this module, no shell.
        return subprocess.run(  # noqa: S603
            [_SECURITY, *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        detail = (
            f"no answer after {timeout:g}s "
            "(the keychain may be waiting for its password)"
        )
        raise KeychainError(action, detail) from None
    except OSError as exc:
        raise KeychainError(action, str(exc)) from None


def _failure(action: str, result: subprocess.CompletedProcess[str]) -> KeychainError:
    return KeychainError(
        action, result.stderr.strip() or f"exit status {result.returncode}"
    )


def read() -> str | None:
    """The stored token, or `None` when none is stored or this system has no
    Keychain (then nothing runs)."""
    if not available():
        return None
    result = _security(
        READ,
        "find-generic-password",
        "-s",
        SERVICE,
        "-a",
        ACCOUNT,
        "-w",
        _KEYCHAIN,
        timeout=_READ_TIMEOUT,
    )
    if result.returncode == 0:
        return result.stdout.strip() or None
    if result.returncode == _NOT_FOUND:
        return None
    raise _failure(READ, result)


def write(token: str) -> None:
    """Store `token`, replacing any stored one (`-U`). Only
    `stored_token.store()` calls it, after its own `available()` check; the
    person who entered the token is at the keyboard, so there is no timeout."""
    payload = token.encode().hex()
    result = _security(
        STORE,
        "-i",
        stdin=(
            f"add-generic-password -U -s {SERVICE} -a {ACCOUNT} -X {payload} "
            f"{_KEYCHAIN}\n"
        ),
    )
    if result.returncode != 0:
        error = _failure(STORE, result)
        raise KeychainError(STORE, error.detail.replace(payload, "<token>"))


def delete() -> bool:
    """Remove the stored token: `True` if one was stored, `False` if not."""
    result = _security(
        REMOVE, "delete-generic-password", "-s", SERVICE, "-a", ACCOUNT, _KEYCHAIN
    )
    if result.returncode == 0:
        return True
    if result.returncode == _NOT_FOUND:
        return False
    raise _failure(REMOVE, result)
