"""Tests for shared configuration."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from click.testing import CliRunner

from agent_discogs import config
from agent_discogs.cli import cli
from agent_discogs.config import cache_dir, config_dir
from tests.conftest import no_home


class TestCacheDir:
    @pytest.mark.parametrize("value", ["", "relative/cache", "./cache", "~/cache"])
    def test_empty_or_relative_xdg_falls_back_to_home(
        self, value: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XDG_CACHE_HOME", value)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        assert cache_dir() == tmp_path / ".cache" / "agent-discogs"

    def test_unset_xdg_falls_back_to_home(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        assert cache_dir() == tmp_path / ".cache" / "agent-discogs"

    def test_absolute_xdg_is_used_without_looking_up_home(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
        monkeypatch.setattr(Path, "home", no_home)
        assert cache_dir() == tmp_path / "agent-discogs"

    @pytest.mark.parametrize("value", [None, "", "relative/cache"])
    def test_no_home_and_no_absolute_xdg_has_no_location(
        self, value: str | None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        if value is None:
            monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
        else:
            monkeypatch.setenv("XDG_CACHE_HOME", value)
        monkeypatch.setattr(Path, "home", no_home)
        assert cache_dir() is None


class TestConfigDir:
    @pytest.mark.parametrize("value", [None, "", "relative/config", "~/config"])
    def test_without_an_absolute_xdg_it_is_in_the_home_directory(
        self, value: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        if value is None:
            monkeypatch.delenv("XDG_CONFIG_HOME")
        else:
            monkeypatch.setenv("XDG_CONFIG_HOME", value)
        monkeypatch.setenv("HOME", "set")
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        assert config_dir() == tmp_path / ".config" / "agent-discogs"
        # A home that is no absolute path would follow the working directory.
        monkeypatch.setattr(Path, "home", lambda: Path("home"))
        assert config_dir() is None
        monkeypatch.setattr(Path, "home", no_home)
        assert config_dir() is None

    def test_an_empty_home_is_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("XDG_CONFIG_HOME")
        monkeypatch.setenv("HOME", "")
        assert config_dir() is None

    def test_absolute_xdg_is_used_without_looking_up_home(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        monkeypatch.setattr(Path, "home", no_home)
        assert config_dir() == tmp_path / "agent-discogs"


@pytest.mark.parametrize("args", [["--help"], ["skills"]])
def test_cache_free_commands_work_without_a_home_directory(
    args: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setattr(Path, "home", no_home)
    # Re-run the module body, as a fresh `import` would: it must not need home.
    importlib.reload(config)
    result = CliRunner().invoke(cli, args)
    assert result.exit_code == 0, result.output
    assert "agent-discogs" in result.stdout
