"""Tests for `profile path`, `profile init` and `profile show`: the exit status,
both streams and what is on disk after each, and that no other command reads the
file. `test_collector_profile.py` covers what fails below the CLI."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

import agent_discogs.client as client_module
from agent_discogs import collector_profile, keychain
from agent_discogs.cli import cli
from agent_discogs.client import Invocation
from agent_discogs.collector_profile import TEMPLATE
from tests.conftest import RealSdk, no_home, text_error

_COMMANDS = ("path", "init", "show")
_NONE = "No collector profile.\n"
_NOWHERE = (
    "✗ The collector profile has no location: there is no home directory, and "
    "XDG_CONFIG_HOME is not an absolute path. Set it to one (export "
    "XDG_CONFIG_HOME=/path/to/config).\n"
)
_AS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


def _run(*args: str) -> Result:
    return CliRunner().invoke(cli, ["profile", *args])


def _printed(result: Result) -> str:
    """stdout of a success that says nothing on stderr."""
    assert (result.exit_code, result.stderr) == (0, ""), result.output
    return result.stdout


@pytest.fixture
def base(tmp_path: Path) -> Path:
    """The configuration directory `_isolate_env` chose, which does not exist."""
    return tmp_path / "config"


@pytest.fixture
def file(base: Path) -> Path:
    """The path of the profile, in a directory that exists."""
    path = base / "agent-discogs" / "collector.md"
    path.parent.mkdir(parents=True)
    return path


# Where the file is.


def test_path_and_show_create_nothing(base: Path) -> None:
    path = base / "agent-discogs" / "collector.md"
    assert _printed(_run("path")) == f"{path}\n"
    result = _run("show")
    assert (result.exit_code, result.stdout, result.stderr) == (0, "", _NONE)
    assert not base.exists()


@pytest.mark.parametrize("value", [None, "", "relative/config"])
def test_without_an_absolute_base_the_file_is_in_the_home_directory(
    value: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", "set")
    monkeypatch.setattr(Path, "home", lambda: home)
    if value is None:
        monkeypatch.delenv("XDG_CONFIG_HOME")
    else:
        monkeypatch.setenv("XDG_CONFIG_HOME", value)
    path = home / ".config" / "agent-discogs" / "collector.md"
    assert _printed(_run("path")) == f"{path}\n"
    assert _printed(_run("init")) == f"{path}\n"
    assert _printed(_run("show")) == TEMPLATE
    assert sorted(p.name for p in tmp_path.iterdir()) == ["home"]


@pytest.mark.parametrize("command", _COMMANDS)
def test_without_any_base_each_command_says_how_to_set_one(
    command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative")
    monkeypatch.setenv("HOME", "")
    assert text_error(_run(command)) == _NOWHERE
    monkeypatch.delenv("HOME")
    for home in (no_home, lambda: Path("relative-home")):
        monkeypatch.setattr(Path, "home", home)
        assert text_error(_run(command)) == _NOWHERE
    assert list(tmp_path.iterdir()) == []


# Creating it.


@pytest.mark.skipif(os.name == "nt", reason="Windows has no file modes")
def test_init_makes_private_directories_and_a_private_file(base: Path) -> None:
    path = base / "agent-discogs" / "collector.md"
    assert _printed(_run("init")) == f"{path}\n"
    assert path.read_text(encoding="utf-8") == TEMPLATE
    modes = [p.stat().st_mode & 0o777 for p in (base, path.parent, path)]
    assert modes == [0o700, 0o700, 0o600]


def test_init_says_why_it_could_not_create_the_file(
    file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _refuse(*_: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(collector_profile, "open_new", _refuse)
    assert text_error(_run("init")) == (
        f"✗ Cannot create {file}: Permission denied. Check the directories that "
        "lead to it, their permissions and the free space, or set "
        "XDG_CONFIG_HOME to another absolute path.\n"
    )
    assert not file.exists()


@pytest.mark.parametrize("content", [b"", b"# Mine\r\n\xff", TEMPLATE.encode()])
def test_init_never_overwrites_a_file(file: Path, content: bytes) -> None:
    file.write_bytes(content)
    for _ in range(2):
        assert text_error(_run("init")) == (
            f"✗ {file} already exists, and profile init never overwrites it. "
            "Edit it, or move it away to start from the template.\n"
        )
        assert file.read_bytes() == content


def test_a_second_init_keeps_the_edits_made_after_the_first(base: Path) -> None:
    path = Path(_printed(_run("init")).strip())
    path.write_text("Only 7-inch singles.", encoding="utf-8")
    assert "already exists" in text_error(_run("init"))
    assert path.is_relative_to(base)
    assert _printed(_run("show")) == "Only 7-inch singles.\n"


# Printing it.


@pytest.mark.parametrize(
    ("content", "shown"),
    [
        (b"", ""),
        ("Pas de réédition.\n\n宇宙 🎵\n".encode(), "Pas de réédition.\n\n宇宙 🎵\n"),
        (b"no heading, no final line break", "no heading, no final line break\n"),
        # No option of the CLI, no markup and no ref is interpreted.
        (b"--limit 3\n**LP** [a3857] <b>\n", "--limit 3\n**LP** [a3857] <b>\n"),
        (b"\xef\xbb\xbf# Marked\r\n- a\r\n\t- b\r", "# Marked\n- a\n    - b\n"),
        (
            "\x1b[2J\x07 a\x00\u202eb\u2028c\u200b\x9b\n".encode(),
            "\\x1b[2J\\x07 a\\x00\\u202eb c\\u200b\\x9b\n",
        ),
    ],
    ids=["empty", "unicode", "free text", "markup", "windows", "controls"],
)
def test_show_prints_the_text_as_safe_terminal_text(
    file: Path, content: bytes, shown: str
) -> None:
    file.write_bytes(content)
    assert _printed(_run("show")) == shown
    assert file.read_bytes() == content


def test_show_says_where_the_text_is_not_utf8_and_quotes_none_of_it(
    file: Path,
) -> None:
    file.write_bytes(b"# Mine\nsecret taste \xff\xfe\n")
    message = (
        f"✗ Cannot read {file}: line 2 is not valid UTF-8. Save the file as "
        "UTF-8 and retry.\n"
    )
    assert text_error(_run("show")) == message
    debug = CliRunner().invoke(cli, ["--debug", "profile", "show"])
    assert (debug.exit_code, debug.stdout) == (1, "")
    assert message in debug.stderr
    assert "secret taste" not in debug.stderr


@pytest.mark.skipif(_AS_ROOT or os.name == "nt", reason="ignores a file's mode")
def test_an_unreadable_file_is_no_missing_one(file: Path) -> None:
    file.write_text("private", encoding="utf-8")
    for closed in (file, file.parent):
        mode = closed.stat().st_mode
        closed.chmod(0)
        try:
            error = text_error(_run("show"))
        finally:
            closed.chmod(mode)
        assert error == (
            f"✗ Cannot read {file}: Permission denied. Check the permissions of "
            "the file and of the directories that lead to it, then retry.\n"
        )


def test_a_file_where_a_directory_belongs(base: Path) -> None:
    base.write_text("in the way", encoding="utf-8")
    assert "Not a directory" in text_error(_run("show"))
    error = text_error(_run("init"))
    path = base / "agent-discogs" / "collector.md"
    assert error.startswith(f"✗ Cannot create {path}: ")
    assert "XDG_CONFIG_HOME" in error
    assert base.read_text(encoding="utf-8") == "in the way"


@pytest.mark.parametrize("command", ["init", "show"])
def test_a_link_at_the_path_is_never_followed(
    command: str, file: Path, tmp_path: Path
) -> None:
    target = tmp_path / "elsewhere.md"
    file.symlink_to(target)
    message = (
        f"✗ {file} is a symbolic link, which agent-discogs does not follow "
        "there. Put the file itself in its place.\n"
    )
    assert text_error(_run(command)) == message  # dangling
    assert not target.exists()
    target.write_text("not the profile", encoding="utf-8")
    assert text_error(_run(command)) == message
    assert target.read_text(encoding="utf-8") == "not the profile"
    assert file.is_symlink()


@pytest.mark.parametrize("command", ["init", "show"])
def test_a_directory_at_the_path_is_refused(command: str, file: Path) -> None:
    file.mkdir()
    assert text_error(_run(command)) == (
        f"✗ {file} is not a regular file. Move it away, then run agent-discogs "
        "profile init.\n"
    )
    assert list(file.iterdir()) == []


def test_a_linked_directory_on_the_way_is_followed(base: Path, tmp_path: Path) -> None:
    dotfiles = tmp_path / "dotfiles"
    dotfiles.mkdir()
    base.symlink_to(dotfiles)
    _printed(_run("init"))
    assert (dotfiles / "agent-discogs" / "collector.md").is_file()
    assert _printed(_run("show")) == TEMPLATE


# What it is apart from.


def _forbidden(*_: object) -> None:
    raise AssertionError("a profile command never needs this")


@pytest.mark.parametrize("flags", [[], ["--cached"], ["--fresh"], ["--wait"]])
def test_the_commands_need_no_account_no_cache_and_no_network(
    flags: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(Invocation, "credentials", _forbidden)
    monkeypatch.setattr(client_module, "_build", _forbidden)
    monkeypatch.setattr(keychain, "available", _forbidden)
    found = set()
    for token in ("one-account", "another"):
        monkeypatch.setenv("DISCOGS_TOKEN", token)
        found.add(_printed(CliRunner().invoke(cli, [*flags, "profile", "path"])))
    assert len(found) == 1
    _printed(CliRunner().invoke(cli, [*flags, "profile", "init"]))
    shown = CliRunner().invoke(cli, [*flags, "profile", "show"])
    assert _printed(shown) == TEMPLATE
    assert not (tmp_path / "cache").exists()


@pytest.mark.usefixtures("release_catalogue")
def test_a_lookup_never_reads_the_profile(
    real_sdk: RealSdk, file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands = (
        ["--fresh", "get", "release", "@r1", "-v"],
        ["--fresh", "get", "release", "@r1", "--json"],
        ["status"],
        ["skills", "get", "core"],
    )

    def _all() -> list[tuple[int, str, str]]:
        results = [CliRunner().invoke(cli, argv) for argv in commands]
        return [(r.exit_code, r.stdout, r.stderr) for r in results]

    without = _all()
    file.write_text("Only CDs. --limit 1", encoding="utf-8")
    opened: list[str] = []
    os_open = os.open

    def _open(path: str | Path, *args: int, **kwargs: int) -> int:
        opened.append(str(path))
        return os_open(path, *args, **kwargs)

    monkeypatch.setattr(collector_profile, "location", _forbidden)
    monkeypatch.setattr(os, "open", _open)
    assert _all() == without
    assert [code for code, _, _ in without] == [0, 0, 0, 0]
    assert str(file) not in opened
    assert real_sdk.sends == ["/releases/1"] * 4


def test_the_group_and_the_index_name_the_three_commands() -> None:
    text = CliRunner().invoke(cli, ["profile", "--help"]).stdout
    for command in _COMMANDS:
        assert f"\n  {command} " in text
    assert "profile path|init|show" in CliRunner().invoke(cli, ["--help"]).stdout
