"""Tests for the CLI group: version and help, `status`, command aliases,
the `main()` entry point, and exception handling."""

from __future__ import annotations

import errno
import importlib
import importlib.metadata
import io
import runpy
import sys
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from agent_discogs.cli import cli, main
from tests.conftest import (
    FakeKeychain,
    RealSdk,
    UseClient,
    fake_client,
    json_error,
    text_error,
)


class TestCLIBasics:
    def test_version(self) -> None:
        result = CliRunner().invoke(cli, ["--version"])
        assert result.exit_code == 0
        assert "agent-discogs" in result.stdout
        expected = importlib.metadata.version("agent-discogs")
        assert expected in result.stdout

    def test_help(self) -> None:
        result = CliRunner().invoke(cli, ["--help"])
        assert result.exit_code == 0
        # Commands section
        assert "search [type] <query>" in result.stdout
        assert "get <noun> <ref>" in result.stdout
        assert "tracks <ref>" in result.stdout
        assert "price <ref>" in result.stdout
        assert "cache clear" in result.stdout
        assert "status" in result.stdout
        assert "completion bash|zsh|fish" in result.stdout
        # Aliases
        assert "aliases: find, query" in result.stdout
        assert "aliases: fetch, show" in result.stdout
        # Get nouns, global flags, and where the detail lives
        assert "Get Nouns:" in result.stdout
        for flag in ("--cached", "--fresh", "--debug", "--color"):
            assert f"\n  {flag} " in result.stdout
        assert "agent-discogs <command> --help" in result.stdout
        assert "agent-discogs skills get core" in result.stdout
        # Ref system explanation
        assert "@a3857 (artist)" in result.stdout
        assert "@r847868 (release)" in result.stdout
        # Environment
        assert "DISCOGS_TOKEN" in result.stdout
        # Examples
        assert "Examples:" in result.stdout
        assert 'agent-discogs search "The Downward Spiral"' in result.stdout

    def test_no_args_shows_help(self) -> None:
        result = CliRunner().invoke(cli, [])
        assert result.exit_code == 0
        assert result.stdout == CliRunner().invoke(cli, ["--help"]).stdout

    def test_search_help(self) -> None:
        result = CliRunner().invoke(cli, ["search", "--help"])
        assert result.exit_code == 0
        assert "--year" in result.stdout
        assert "--genre" in result.stdout
        assert "--limit" in result.stdout
        assert "runout" in result.stdout

    def test_get_help(self) -> None:
        result = CliRunner().invoke(cli, ["get", "--help"])
        assert result.exit_code == 0
        assert "release" in result.stdout
        assert "artist" in result.stdout
        assert "tracklist" in result.stdout
        assert "price" in result.stdout

    def test_unknown_command(self) -> None:
        result = CliRunner().invoke(cli, ["nonexistent"])
        assert result.exit_code == 2
        assert result.stdout == ""
        assert result.stderr.endswith("\n\nError: No such command 'nonexistent'.\n")

    @pytest.mark.parametrize(
        ("typed", "flag"),
        [
            (["--cached"], "--cached"),
            (["--fresh"], "--fresh"),
            (["--debug"], "--debug"),
            (["--wait"], "--wait"),
            (["--color", "never"], "--color"),
            (["--color=never"], "--color"),
            (["--max-age", "10m"], "--max-age"),
            (["--max-age=1h"], "--max-age"),
        ],
    )
    @pytest.mark.parametrize(
        ("args", "command"),
        [
            (["get", "collection"], "get"),
            (["search", "release", "x"], "search"),
            (["price", "@r847868"], "price"),
            (["fetch", "release", "@r847868"], "get"),
            (["find", "x"], "search"),
        ],
    )
    def test_global_flag_after_the_command(
        self, typed: list[str], flag: str, args: list[str], command: str
    ) -> None:
        result = CliRunner().invoke(cli, [*args, *typed])
        assert result.exit_code == 2
        assert result.stdout == ""
        assert "Did you mean" not in result.stderr
        examples = {"--color": "--color never", "--max-age": "--max-age 10m"}
        example = examples.get(flag, flag)
        assert result.stderr.endswith(
            f"\n\nError: No such option '{flag}'. It is a global option: put it"
            f" before the command, as in 'agent-discogs {example} {command} ...'.\n"
        )

    def test_global_flag_after_the_command_with_json(self) -> None:
        result = CliRunner().invoke(
            cli, ["get", "release", "@r847868", "--json", "--fresh"]
        )
        assert result.exit_code == 2
        assert result.stdout == ""
        assert result.stderr.endswith(
            "\n\nError: No such option '--fresh'. It is a global option: put it"
            " before the command, as in 'agent-discogs --fresh get ...'.\n"
        )

    @pytest.mark.parametrize(
        "args",
        [
            ["--json", "get", "release", "@r847868"],
            ["--json", "fetch", "release", "@r847868"],
            ["--fresh", "--json", "tracks", "@r847868"],
            ["--json", "--color", "never", "price", "1"],
            ["--json", "search", "x", "--full"],
            ["--json", "cache", "clear"],
            ["--json", "skills", "list"],
            ["--json", "search", "--", "--json"],
            ["--json", "get", "release"],
            ["--json", "get", "collection", "--artist"],
            ["--help", "--json", "get", "release", "@r847868"],
        ],
    )
    def test_json_before_the_command(self, args: list[str]) -> None:
        """The example is fixed: it never repeats the caller's arguments,
        which may fail another way or hold text the error should not show."""
        result = CliRunner().invoke(cli, args)
        assert result.exit_code == 2
        assert result.stdout == ""
        assert "Did you mean" not in result.stderr
        assert result.stderr.endswith(
            "\n\nError: No such option '--json'. --json is an option of the"
            " command, not of agent-discogs: put it after the command, as in"
            " 'agent-discogs get release @r847868 --json'.\n"
        )

    @pytest.mark.parametrize(
        "args",
        [
            ["--json", "--debug", "--full", "get", "release", "@r1"],
            ["--full", "--debug", "--json", "get", "release", "@r1"],
        ],
    )
    def test_json_and_full_before_the_command_move_together(
        self, args: list[str]
    ) -> None:
        result = CliRunner().invoke(cli, args)
        assert result.exit_code == 2
        assert result.stdout == ""
        assert result.stderr.endswith(
            f"\n\nError: No such option '{args[0]}'. --json and --full are options"
            " of the command, not of agent-discogs: put them after the command,"
            " as in 'agent-discogs get release @r847868 --json --full'.\n"
        )

    def test_full_alone_before_the_command_keeps_clicks_message(self) -> None:
        result = CliRunner().invoke(cli, ["--full", "get", "release", "@r1", "--json"])
        assert result.exit_code == 2
        error = click.NoSuchOption("--full", possibilities=[])
        assert result.stderr.endswith(f"\n\nError: {error.format_message()}\n")

    @pytest.mark.parametrize(
        ("args", "lacking"),
        [
            (["status"], ", and 'agent-discogs status' takes no --json"),
            (
                ["skills", "get", "core"],
                ", and 'agent-discogs skills get' takes no --json",
            ),
            (["skills"], ", and 'agent-discogs skills' takes no --json"),
            (["nonexistent"], ""),
            ([], ""),
            (["--xyzzy", "get", "release", "@r1"], ""),
            (["--", "get"], ""),
        ],
    )
    def test_json_before_a_command_without_it(
        self, args: list[str], lacking: str
    ) -> None:
        """Never an example that would fail again: a command that takes no
        --json is named, and the example is one that takes it."""
        result = CliRunner().invoke(cli, ["--json", *args])
        assert result.exit_code == 2
        assert result.stdout == ""
        assert result.stderr.endswith(
            "\n\nError: No such option '--json'. --json is an option of the"
            f" command, not of agent-discogs{lacking}: put it after a command"
            " that takes it, as in 'agent-discogs get release @r847868 --json'.\n"
        )

    @pytest.mark.parametrize(
        ("args", "lacking"),
        [
            (["--json", "--full", "cache", "clear"], "cache' takes no --full"),
            (["--full", "--json", "status"], "status' takes no --json"),
        ],
    )
    def test_json_and_full_before_a_command_without_both(
        self, args: list[str], lacking: str
    ) -> None:
        result = CliRunner().invoke(cli, args)
        assert result.exit_code == 2
        assert result.stderr.endswith(
            f"\n\nError: No such option '{args[0]}'. --json and --full are options"
            f" of the command, not of agent-discogs, and 'agent-discogs {lacking}:"
            " put them after a command that takes them, as in"
            " 'agent-discogs get release @r847868 --json --full'.\n"
        )

    @pytest.mark.parametrize(
        ("args", "names", "where", "example"),
        [
            (
                ["--jsonl", "get", "release", "@r1"],
                "--jsonl is an option",
                "it after the command",
                "'agent-discogs get release @r847868 --jsonl'",
            ),
            (
                ["--progress", "tracks", "@r1", "--jsonl"],
                "--progress is an option",
                "it after the command",
                (
                    "'agent-discogs get release @r847868 --jsonl --progress',"
                    " with the --jsonl it needs"
                ),
            ),
            (
                ["--progress", "--debug", "--jsonl", "price", "@r1"],
                "--jsonl and --progress are options",
                "them after the command",
                "'agent-discogs get release @r847868 --jsonl --progress'",
            ),
            (
                ["--jsonl", "--full", "--progress", "show", "release", "@r1"],
                "--jsonl, --full and --progress are options",
                "them after the command",
                "'agent-discogs get release @r847868 --jsonl --full --progress'",
            ),
            (
                ["--json", "--jsonl", "get", "release", "@r1"],
                "--json and --jsonl are options",
                "one output format after the command",
                (
                    "'agent-discogs get release @r847868 --json' or"
                    " 'agent-discogs get release @r847868 --jsonl'"
                ),
            ),
            (
                ["--progress", "--full", "--json", "get", "release", "@r1"],
                "--json, --full and --progress are options",
                "one output format after the command",
                (
                    "'agent-discogs get release @r847868 --json --full' or"
                    " 'agent-discogs get release @r847868 --jsonl --full --progress'"
                ),
            ),
            (
                ["--jsonl"],
                "--jsonl is an option",
                "it after a command that takes it",
                "'agent-discogs get release @r847868 --jsonl'",
            ),
        ],
    )
    def test_jsonl_and_progress_before_the_command(
        self, args: list[str], names: str, where: str, example: str
    ) -> None:
        """Every example works as shown: `--progress` with its `--jsonl`,
        and one example per output format when both were typed."""
        result = CliRunner().invoke(cli, args)
        assert result.exit_code == 2
        assert result.stdout == ""
        assert "Did you mean" not in result.stderr
        assert result.stderr.endswith(
            f"\n\nError: No such option '{args[0]}'. {names} of the command, not"
            f" of agent-discogs: put {where}, as in {example}.\n"
        )

    @pytest.mark.parametrize(
        ("args", "lacking", "where", "example"),
        [
            (
                ["--jsonl", "search", "x"],
                "search' takes no --jsonl",
                "it after a command that takes it",
                "'agent-discogs get release @r847868 --jsonl'",
            ),
            (
                ["--progress", "status"],
                "status' takes no --progress",
                "it after a command that takes it",
                (
                    "'agent-discogs get release @r847868 --jsonl --progress',"
                    " with the --jsonl it needs"
                ),
            ),
            (
                ["--jsonl", "fetch", "collection"],
                "get collection' takes no --jsonl",
                "it after a command that takes it",
                "'agent-discogs get release @r847868 --jsonl'",
            ),
            (
                ["--jsonl", "get", "--limit", "2", "collection"],
                "get collection' takes no --jsonl",
                "it after a command that takes it",
                "'agent-discogs get release @r847868 --jsonl'",
            ),
            (
                ["--jsonl", "get", "collection", "--random", "-1"],
                "get collection' takes no --jsonl",
                "it after a command that takes it",
                "'agent-discogs get release @r847868 --jsonl'",
            ),
            (
                ["--jsonl", "show", "--sort", "listed", "inventory", "seller"],
                "get inventory' takes no --jsonl",
                "it after a command that takes it",
                "'agent-discogs get release @r847868 --jsonl'",
            ),
            (
                ["--progress", "get", "inventory", "seller"],
                "get inventory' takes no --progress",
                "it after a command that takes it",
                (
                    "'agent-discogs get release @r847868 --jsonl --progress',"
                    " with the --jsonl it needs"
                ),
            ),
            (
                ["--jsonl", "--json", "get", "wantlist"],
                "get wantlist' takes no --jsonl",
                "one output format after a command that takes it",
                (
                    "'agent-discogs get release @r847868 --json' or"
                    " 'agent-discogs get release @r847868 --jsonl'"
                ),
            ),
        ],
    )
    def test_jsonl_before_a_command_without_it(
        self, args: list[str], lacking: str, where: str, example: str
    ) -> None:
        """A command, or a `get` noun, that takes no ref list is named, and
        the example is one that takes the flags."""
        result = CliRunner().invoke(cli, args)
        assert result.exit_code == 2
        assert result.stdout == ""
        flag = (
            "--json and --jsonl are options"
            if "--json" in args
            else (f"{args[0]} is an option")
        )
        assert result.stderr.endswith(
            f"\n\nError: No such option '{args[0]}'. {flag} of the command, not of"
            f" agent-discogs, and 'agent-discogs {lacking}: put {where}, as in"
            f" {example}.\n"
        )

    @pytest.mark.parametrize(
        "args",
        [
            ["--jsonl", "get", "--limit", "2", "release", "@r1"],
            ["--jsonl", "get", "--", "release", "@r1"],
            ["--jsonl", "get", "--xyzzy", "collection"],
            ["--jsonl", "get"],
        ],
    )
    def test_jsonl_before_get_with_a_noun_that_takes_refs_or_none(
        self, args: list[str]
    ) -> None:
        """The noun is read past `get`'s options; arguments that do not parse
        name no noun, so only the command is judged."""
        result = CliRunner().invoke(cli, args)
        assert result.exit_code == 2
        assert result.stderr.endswith(
            "\n\nError: No such option '--jsonl'. --jsonl is an option of the"
            " command, not of agent-discogs: put it after the command, as in"
            " 'agent-discogs get release @r847868 --jsonl'.\n"
        )

    def test_json_before_get_collection_still_goes_after_it(self) -> None:
        """`get collection` takes `--json`: only the ref-list flags are
        missing from a noun with no refs."""
        result = CliRunner().invoke(cli, ["--json", "get", "collection"])
        assert result.exit_code == 2
        assert result.stderr.endswith(
            "\n\nError: No such option '--json'. --json is an option of the"
            " command, not of agent-discogs: put it after the command, as in"
            " 'agent-discogs get release @r847868 --json'.\n"
        )

    @pytest.mark.parametrize(
        ("option", "possibilities"),
        [
            ("--xyzzy", []),
            # One close match only: `--ful` would also suggest `--folder`.
            ("--fulll", ["--full"]),
        ],
    )
    def test_other_unknown_option_keeps_clicks_message(
        self, option: str, possibilities: list[str]
    ) -> None:
        # Click's own wording, which changed in 8.4 (quotes, a full stop):
        # the CLI must pass through whatever the installed click says.
        error = click.NoSuchOption(option, possibilities=possibilities)
        result = CliRunner().invoke(cli, ["get", "release", "@r847868", option])
        assert result.exit_code == 2
        assert result.stdout == ""
        assert result.stderr.endswith(f"\n\nError: {error.format_message()}\n")

    def test_global_flag_hint_drops_the_whole_program_name(self) -> None:
        result = CliRunner().invoke(
            cli, ["get", "collection", "--fresh"], prog_name="python -m agent_discogs"
        )
        assert result.exit_code == 2
        assert result.stderr.endswith("as in 'agent-discogs --fresh get ...'.\n")

    def test_global_flag_before_the_command(self) -> None:
        result = CliRunner().invoke(cli, ["--fresh", "status"])
        assert result.exit_code == 0


class TestStatusCommand:
    def test_status(self) -> None:
        result = CliRunner().invoke(cli, ["status"])
        assert result.exit_code == 0
        version = importlib.metadata.version("agent-discogs")
        assert f"agent-discogs v{version}" in result.stdout
        assert "Auth:" in result.stdout
        assert "Cache:" in result.stdout

    @pytest.mark.parametrize(
        ("env", "auth"),
        [
            ({"DISCOGS_TOKEN": "t"}, "token configured (environment, not checked)"),
            (
                {"DISCOGS_CONSUMER_KEY": "k", "DISCOGS_CONSUMER_SECRET": "s"},
                "consumer configured (app only, not a user, not checked)",
            ),
            (
                {
                    "DISCOGS_CONSUMER_KEY": "k",
                    "DISCOGS_CONSUMER_SECRET": "s",
                    "DISCOGS_ACCESS_TOKEN": "a",
                    "DISCOGS_ACCESS_TOKEN_SECRET": "b",
                },
                "oauth configured (environment, not checked)",
            ),
            ({}, "none (no credentials: Discogs rejects every request)"),
        ],
        ids=["token", "consumer", "oauth", "none"],
    )
    def test_reports_the_auth_mode_in_use(
        self,
        env: dict[str, str],
        auth: str,
        monkeypatch: pytest.MonkeyPatch,
        real_sdk: RealSdk,
    ) -> None:
        monkeypatch.delenv("DISCOGS_TOKEN")
        for name, value in env.items():
            monkeypatch.setenv(name, f"secret-{value}-example")
        result = CliRunner().invoke(cli, ["status"])
        assert result.exit_code == 0
        assert f"Auth: {auth}" in result.stdout.splitlines()
        assert "secret-" not in result.stdout
        assert result.stderr == ""
        assert not real_sdk.clients
        assert not real_sdk.sends
        assert not (real_sdk.cache_home / "agent-discogs").exists()

    def test_never_touches_the_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("DISCOGS_TOKEN", "t")
        not_a_dir = tmp_path / "file"
        not_a_dir.write_text("")
        monkeypatch.setenv("XDG_CACHE_HOME", str(not_a_dir))
        result = CliRunner().invoke(cli, ["status"])
        assert result.exit_code == 0, result.output
        assert (
            "Auth: token configured (environment, not checked)"
            in result.stdout.splitlines()
        )

        absent = tmp_path / "absent"
        monkeypatch.setenv("XDG_CACHE_HOME", str(absent))
        result = CliRunner().invoke(cli, ["status"])
        assert result.exit_code == 0, result.output
        assert not absent.exists()

    def test_reports_a_token_stored_in_the_keychain(
        self,
        fake_keychain: FakeKeychain,
        real_sdk: RealSdk,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("DISCOGS_TOKEN")
        fake_keychain.stored = "stored-secret"
        result = CliRunner().invoke(cli, ["status"])
        assert result.exit_code == 0, result.output
        assert (
            "Auth: token configured (macOS Keychain, not checked)"
            in result.stdout.splitlines()
        )
        assert "stored-secret" not in result.stdout
        assert result.stderr == ""
        assert not real_sdk.clients
        assert not real_sdk.sends
        assert not (real_sdk.cache_home / "agent-discogs").exists()

    def test_environment_credentials_win_without_reading_the_keychain(
        self, fake_keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_keychain.stored = "stored"
        monkeypatch.setenv("DISCOGS_TOKEN", "t")
        result = CliRunner().invoke(cli, ["status"])
        assert result.exit_code == 0, result.output
        assert (
            "Auth: token configured (environment, not checked)"
            in result.stdout.splitlines()
        )
        assert fake_keychain.calls == []

    def test_a_keychain_that_cannot_be_read_exits_1(
        self,
        fake_keychain: FakeKeychain,
        real_sdk: RealSdk,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("DISCOGS_TOKEN")
        fake_keychain.fail(
            "security: SecKeychainSearchCopyNext: User interaction is not allowed."
        )
        result = CliRunner().invoke(cli, ["status"])
        assert result.exit_code == 1
        assert result.stdout == ""
        assert not real_sdk.clients
        assert not real_sdk.sends
        assert not (real_sdk.cache_home / "agent-discogs").exists()
        assert result.stderr.splitlines() == [
            (
                "✗ macOS Keychain error: could not read the stored token: security: "
                "SecKeychainSearchCopyNext: User interaction is not allowed."
            ),
            (
                "  Unlock the login keychain and retry, or set DISCOGS_TOKEN, which is "
                "used instead of the stored token."
            ),
        ]


class TestAliases:
    def test_find_alias(self) -> None:
        result = CliRunner().invoke(cli, ["find", "--help"])
        assert result.exit_code == 0
        assert "--year" in result.stdout
        assert result.stdout.startswith("Usage: cli search ")  # canonical name

    def test_fetch_alias(self) -> None:
        result = CliRunner().invoke(cli, ["fetch", "--help"])
        assert result.exit_code == 0
        assert "release" in result.stdout
        assert result.stdout.startswith("Usage: cli get ")

    def test_query_alias(self) -> None:
        result = CliRunner().invoke(cli, ["query", "--help"])
        assert result.exit_code == 0
        assert "--year" in result.stdout
        assert result.stdout.startswith("Usage: cli search ")

    def test_show_alias(self) -> None:
        result = CliRunner().invoke(cli, ["show", "--help"])
        assert result.exit_code == 0
        assert "release" in result.stdout
        assert result.stdout.startswith("Usage: cli get ")


class TestMainEntry:
    def test_main_invokes_cli(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """main() delegates to cli()."""
        calls: list[object] = []
        monkeypatch.setattr("agent_discogs.cli.cli", lambda *a, **kw: calls.append(1))
        main()
        assert len(calls) == 1

    def test_dunder_main(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """`python -m agent_discogs` runs main()."""
        calls: list[object] = []
        monkeypatch.setattr("agent_discogs.cli.main", lambda: calls.append(1))
        runpy.run_module("agent_discogs", run_name="__main__")
        assert calls == [1]


class TestExceptionHandling:
    def test_abort_propagates(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _raise_abort(
            *_a: object,
            **_kw: object,
        ) -> None:
            raise click.exceptions.Abort

        monkeypatch.setattr("agent_discogs.commands.get._dispatch", _raise_abort)
        result = CliRunner().invoke(cli, ["get", "artist", "@a1"])
        # click's own abort, not reported as an unexpected error
        assert text_error(result) == "Aborted!\n"

    def test_keyboard_interrupt(self, use_client: UseClient) -> None:
        def _raise(_id: int) -> None:
            raise KeyboardInterrupt

        use_client(fake_client(artists_get=_raise))
        result = CliRunner().invoke(cli, ["get", "artist", "@a1"])
        assert result.exit_code == 130
        assert (result.stdout, result.stderr) == ("", "")  # no traceback

    def test_generic_exception_in_invoke(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Exception escaping a command with no boundary of its own -> text error.

        `get`/`search` catch everything (incl. client creation) so `--json`
        callers get an envelope; this last resort only sees the rest.
        """

        def _raise(_invocation: object) -> str:
            raise RuntimeError("kaboom")

        monkeypatch.setattr("agent_discogs.client.Invocation.credentials", _raise)
        result = CliRunner().invoke(cli, ["status"])
        assert result.exit_code == 1
        first = result.stderr.splitlines()[0]
        assert first.startswith("✗ ")
        assert "RuntimeError" in first
        assert "kaboom" in first

    def test_broken_stdout_pipe_exits_quietly(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`agent-discogs ... | head -1`: the reader closed the pipe, which is
        not an error to report. click's EPIPE handling exits 1 silently."""

        class _ClosedPipe(io.StringIO):
            def write(self, _s: str) -> int:
                raise BrokenPipeError(errno.EPIPE, "Broken pipe")

        stderr = io.StringIO()
        monkeypatch.setattr(sys, "stdout", _ClosedPipe())
        monkeypatch.setattr(sys, "stderr", stderr)
        with pytest.raises(SystemExit) as exc:
            cli.main(["status"], prog_name="agent-discogs")
        assert exc.value.code == 1
        assert stderr.getvalue() == ""

    def test_client_failure_is_inside_the_json_boundary(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(_invocation: object) -> None:
            raise RuntimeError("client setup failed")

        monkeypatch.setattr("agent_discogs.client._build", _raise)
        result = CliRunner().invoke(cli, ["get", "--json", "artist", "@a1"])
        error = json_error(result)
        assert error == {
            "code": "unexpected",
            "message": "Unexpected error: RuntimeError: client setup failed",
        }

        result = CliRunner().invoke(cli, ["search", "--json", "x"])
        assert json_error(result) == error

    @pytest.mark.parametrize(
        "argv",
        [
            ["get", "collection"],
            ["search", "x", "--owned"],
            ["search", "x", "--wanted"],
            ["get", "inventory", "x", "--owned"],
            ["get", "releases", "@a1", "--owned"],
        ],
    )
    def test_user_preflight_is_inside_the_boundary(
        self, monkeypatch: pytest.MonkeyPatch, argv: list[str]
    ) -> None:
        """The check that the credentials name a user can fail too (a Keychain
        it cannot read): that is the coded error, an envelope under --json."""

        def _raise(_invocation: object) -> str:
            raise RuntimeError("boom")

        def _build(_invocation: object) -> None:
            pytest.fail("built the client before the check")

        monkeypatch.setattr("agent_discogs.client.Invocation.credentials", _raise)
        monkeypatch.setattr("agent_discogs.client._build", _build)
        command, *rest = argv
        result = CliRunner().invoke(cli, [command, "--json", *rest])
        assert json_error(result) == {
            "code": "unexpected",
            "message": "Unexpected error: RuntimeError: boom",
        }
        result = CliRunner().invoke(cli, argv)
        first = text_error(result).splitlines()[0]
        assert first == "✗ Unexpected error: RuntimeError: boom"
