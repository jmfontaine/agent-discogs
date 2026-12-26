"""Tests for `maintenance`, called by a caller that is no CLI command.
`test_cli_basics.py` and `test_cli_cache.py` cover what the CLI makes of it."""

from __future__ import annotations

import importlib.metadata
from pathlib import Path

import pytest
from discogs_sdk import CacheError, CacheMissError

from agent_discogs import keychain
from agent_discogs.client import Invocation, NoCacheLocationError
from agent_discogs.keychain import KeychainError
from agent_discogs.maintenance import Status, clear_cache, read_status
from agent_discogs.releases import read_release
from tests.conftest import FakeKeychain, RealSdk, no_home

_VERSION = importlib.metadata.version("agent-discogs")


def test_status_opens_no_cache_and_builds_no_client(real_sdk: RealSdk) -> None:
    with Invocation() as invocation:
        found = read_status(invocation)
    location = real_sdk.cache_home / "agent-discogs"
    assert found == Status(_VERSION, "token", stored=False, cache_dir=location)
    assert not location.exists()
    assert (real_sdk.clients, real_sdk.sends) == ([], [])


def test_status_names_the_stored_token_never_its_value(
    monkeypatch: pytest.MonkeyPatch, fake_keychain: FakeKeychain
) -> None:
    fake_keychain.stored = "s3cr3t-T0k3n"
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setattr(Path, "home", no_home)
    with Invocation() as invocation:
        found = read_status(invocation)
    assert found == Status(_VERSION, "token", stored=True, cache_dir=None)
    assert "s3cr3t" not in repr(found)


@pytest.mark.usefixtures("release_catalogue")
def test_clear_cache_purges_it_even_under_no_cache(real_sdk: RealSdk) -> None:
    with Invocation() as invocation:
        read_release(invocation, 2)
    with Invocation(cache_scope="cache_only") as invocation:
        read_release(invocation, 2)
    with Invocation(cache_scope="no_cache") as invocation:
        clear_cache(invocation)
    with (
        Invocation(cache_scope="cache_only") as invocation,
        pytest.raises(CacheMissError),
    ):
        read_release(invocation, 2)
    assert real_sdk.sends == ["/releases/2"]


def test_a_cache_that_cannot_be_cleared_raises(
    monkeypatch: pytest.MonkeyPatch, real_sdk: RealSdk
) -> None:
    location = real_sdk.cache_home / "agent-discogs"
    location.write_text("not a directory")
    with Invocation() as invocation, pytest.raises(CacheError):
        clear_cache(invocation)
    monkeypatch.setenv("XDG_CACHE_HOME", "relative")
    monkeypatch.setattr(Path, "home", no_home)
    with (
        Invocation(cache_scope="no_cache") as invocation,
        pytest.raises(NoCacheLocationError),
    ):
        clear_cache(invocation)
    assert real_sdk.sends == []


@pytest.mark.usefixtures("release_catalogue")
def test_a_client_built_without_a_cache_purges_nothing(
    monkeypatch: pytest.MonkeyPatch, real_sdk: RealSdk
) -> None:
    """A read without a cache built the invocation's client first: the purge
    must not pass for done, even once there is a location."""
    monkeypatch.setenv("XDG_CACHE_HOME", "relative")
    monkeypatch.setattr(Path, "home", no_home)
    with Invocation(cache_scope="no_cache") as invocation:
        read_release(invocation, 2)
        with pytest.raises(NoCacheLocationError):
            clear_cache(invocation)
        monkeypatch.setenv("XDG_CACHE_HOME", str(real_sdk.cache_home))
        with pytest.raises(NoCacheLocationError):
            clear_cache(invocation)


@pytest.mark.usefixtures("release_catalogue")
def test_a_client_that_was_never_built_does_not_prevent_a_purge(
    monkeypatch: pytest.MonkeyPatch, real_sdk: RealSdk, fake_keychain: FakeKeychain
) -> None:
    """A Keychain that could not be read is asked again (`credentials()`), so
    the client the purge uses is the first one, with the cache's location."""
    fake_keychain.stored = "t"
    monkeypatch.delenv("DISCOGS_TOKEN")
    monkeypatch.setenv("XDG_CACHE_HOME", "relative")
    with Invocation(cache_scope="no_cache") as invocation:
        with monkeypatch.context() as patch:
            patch.setattr(Path, "home", no_home)
            patch.setattr(keychain, "_SECURITY", str(real_sdk.cache_home / "absent"))
            with pytest.raises(KeychainError):
                read_release(invocation, 2)
        monkeypatch.setenv("XDG_CACHE_HOME", str(real_sdk.cache_home))
        clear_cache(invocation)
    assert len(real_sdk.clients) == 1
