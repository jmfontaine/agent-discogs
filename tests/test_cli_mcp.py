"""`mcp serve` as a command of the CLI: its help, the message without the MCP SDK,
the global options it refuses, and that serving leaves nothing but the protocol on
stdout. What the server answers is in test_mcp_server.py.

The tests that need the SDK skip where the `mcp` extra is not installed."""

from __future__ import annotations

import json
import signal
import sys
from typing import Any

import click
import pytest
from click.testing import CliRunner

from agent_discogs.cli import cli
from tests.conftest import FakeKeychain, text_error

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}


def _remove_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make this an installation without the `mcp` extra."""
    for name in list(sys.modules):
        if name.startswith(("mcp.", "agent_discogs.mcp_server")):
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "mcp", None)


def test_without_the_sdk_serving_fails_with_what_to_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _remove_sdk(monkeypatch)
    result = CliRunner().invoke(cli, ["mcp", "serve"], input=json.dumps(INITIALIZE))
    error = text_error(result)
    assert error.startswith("✗ mcp serve needs the MCP SDK")
    assert 'pipx install --force "agent-discogs[mcp]"' in error


def test_the_help_works_without_the_sdk_and_explains_the_extra(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _remove_sdk(monkeypatch)
    result = CliRunner().invoke(cli, ["mcp", "serve", "--help"])
    assert result.exit_code == 0
    assert (
        'uvx --python ">=3.11" --from "agent-discogs[mcp]" agent-discogs mcp serve'
        in result.stdout
    )


def test_a_broken_package_module_is_not_reported_as_a_missing_extra(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "agent_discogs.mcp_server.server", None)
    error = text_error(CliRunner().invoke(cli, ["mcp", "serve"]))
    assert "Unexpected error" in error
    assert "agent-discogs[mcp]" not in error


@pytest.mark.parametrize(
    ("typed", "named"),
    [
        (["--cached"], "--cached"),
        (["--fresh"], "--fresh"),
        (["--max-age", "10m"], "--max-age"),
        (["--wait"], "--wait"),
        (["--debug"], "--debug"),
        (["--budget-json", "--color", "never"], "--budget-json, --color"),
    ],
)
def test_a_global_option_is_refused(typed: list[str], named: str) -> None:
    result = CliRunner().invoke(cli, [*typed, "mcp", "serve"])
    assert result.exit_code == 2
    assert result.stdout == ""
    assert f"takes no global option, and {named} was given" in result.stderr


@pytest.mark.parametrize("args", [["serve", "--cached"], ["--cached", "serve"]])
def test_a_global_option_after_mcp_is_not_sent_before_it(args: list[str]) -> None:
    result = CliRunner().invoke(cli, ["mcp", *args])
    assert result.exit_code == 2
    error = click.NoSuchOption("--cached", possibilities=[])
    assert result.stderr.endswith(f"\n\nError: {error.format_message()}\n")


@pytest.mark.parametrize("debug", [False, True])
def test_only_protocol_messages_reach_stdout(
    debug: bool, monkeypatch: pytest.MonkeyPatch, fake_keychain: FakeKeychain
) -> None:
    pytest.importorskip("mcp")
    if debug:
        monkeypatch.setenv("AGENT_DISCOGS_DEBUG", "1")
    monkeypatch.setattr("agent_discogs.client.Discogs", _never_built)
    before = signal.getsignal(signal.SIGINT)
    # One message: the end of stdin cancels a request that has no answer yet, but
    # for `initialize`, which is answered before the next line is read.
    result = CliRunner().invoke(
        cli, ["mcp", "serve"], input=f"{json.dumps(INITIALIZE)}\n"
    )
    assert (result.exit_code, result.stderr) == (0, "")
    answer = json.loads(result.stdout)
    assert (answer["jsonrpc"], answer["id"]) == ("2.0", 1)
    assert answer["result"]["serverInfo"]["name"] == "agent-discogs"
    assert fake_keychain.calls == []
    assert signal.getsignal(signal.SIGINT) is before


def _never_built(**_: Any) -> None:
    raise AssertionError("discovery built a Discogs client")
