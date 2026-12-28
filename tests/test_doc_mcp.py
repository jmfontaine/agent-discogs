"""`docs/mcp.md` against the server: a client can start each configuration, and the
guide names the tools and the arguments that a client discovers.

The examples of answers are checked next to each tool, in `test_mcp_*.py`. The tests
that ask the server skip where the `mcp` extra is not installed."""

from __future__ import annotations

import asyncio
import importlib
import json
import re
import shlex
import tomllib
from typing import TYPE_CHECKING, Any

import pytest

from tests.conftest import REPO_ROOT

if TYPE_CHECKING:
    from collections.abc import Callable

GUIDE = (REPO_ROOT / "docs" / "mcp.md").read_text(encoding="utf-8")
PACKAGE = "agent-discogs[mcp]"
# What each launcher needs before the command it starts.
LAUNCHERS = {
    "agent-discogs": [],
    "uvx": ["--python", ">=3.11", "--from", PACKAGE, "agent-discogs"],
    "pipx": ["run", "--spec", PACKAGE, "agent-discogs"],
}


def _blocks(language: str, text: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```", text, re.DOTALL | re.MULTILINE)


def _claude() -> list[dict[str, Any]]:
    """The server of each JSON configuration. Every JSON block before the tools is one,
    so a misspelled key fails here."""
    setup = GUIDE.partition("\n## Tools\n")[0]
    return [
        json.loads(block)["mcpServers"]["discogs"] for block in _blocks("json", setup)
    ]


def _chatgpt() -> list[dict[str, Any]]:
    return [tomllib.loads(b)["mcp_servers"]["discogs"] for b in _blocks("toml", GUIDE)]


def _launcher(command: str) -> str:
    return re.split(r"[/\\]", command)[-1].removesuffix(".exe")


def _section(heading: str) -> str:
    (section,) = re.findall(
        rf"^#+ {heading}\n(.*?)(?=^#+ |\Z)", GUIDE, re.DOTALL | re.MULTILINE
    )
    return section


def _rows(heading: str, header: str) -> list[list[str]]:
    """The cells of the table of a section that starts with `header`, row by row."""
    _, found, table = _section(heading).partition(f"{header}\n")
    lines = table.split("\n\n")[0].splitlines()[1:] if found else []
    return [[cell.strip() for cell in line.split(" | ")] for line in lines]


def _names(text: str) -> set[str]:
    return set(re.findall(r"`(\w+)`", text))


def _tools() -> dict[str, set[str]]:
    """The arguments of each tool, by the name of the tool, as a client discovers."""
    pytest.importorskip("mcp")
    client_of = importlib.import_module("mcp").Client
    build = importlib.import_module("agent_discogs.mcp_server.server").build

    async def _run() -> Any:
        async with client_of(build()) as client:
            return (await client.list_tools()).tools

    tools = asyncio.run(_run())
    return {tool.name: set(tool.input_schema.get("properties", {})) for tool in tools}


def test_a_client_can_start_each_configuration() -> None:
    servers = [*_claude(), *_chatgpt()]
    assert {_launcher(server["command"]) for server in servers} == set(LAUNCHERS)
    for server in servers:
        before = LAUNCHERS[_launcher(server["command"])]
        assert server["args"] == [*before, "mcp", "serve"]
        assert set(server) <= {"command", "args", "env"}


@pytest.mark.parametrize("configurations", [_claude, _chatgpt])
def test_only_the_systems_without_a_keychain_need_a_token_in_the_file(
    configurations: Callable[[], list[dict[str, Any]]],
) -> None:
    given = [
        (server["command"], server.get("env"))
        for server in configurations()
        if "you" in server["command"]
    ]
    token = {"DISCOGS_TOKEN": "your-token-here"}
    assert given == [
        ("/Users/you/.local/bin/agent-discogs", None),
        ("/home/you/.local/bin/agent-discogs", token),
        (r"C:\Users\you\.local\bin\agent-discogs.exe", token),
    ]


def test_the_table_of_launchers_agrees_with_the_configurations() -> None:
    rows = _rows("Install, launch and remove", "| | Install | `command` | `args` |")
    assert {command.strip("`") for _, _, command, _ in rows} == set(LAUNCHERS)
    for _, _, command, args in rows:
        before = LAUNCHERS[command.strip("`")]
        assert re.findall(r"`([^`]+)`", args) == [*before, "mcp", "serve"]


def test_the_command_to_run_first_has_the_arguments_of_the_configuration() -> None:
    lines = [
        shlex.split(line)
        for block in _blocks("bash", GUIDE)
        for line in block.split("\n")
    ]
    warmed = {words[0]: words[1:] for words in lines if words[-1:] == ["--version"]}
    assert warmed == {
        name: [*args, "--version"] for name, args in LAUNCHERS.items() if args
    }


def test_the_setup_names_every_tool_a_client_discovers() -> None:
    tools = _tools()
    setup = _section("Set up Claude Desktop")
    (listed,) = re.findall(r"^(`get_details`, .*)$", setup, re.MULTILINE)
    assert sorted(re.findall(r"`(\w+)`", listed)) == sorted(tools)
    counts = re.findall(r"\b(\d+) tools\b", GUIDE)
    assert counts
    assert set(counts) == {str(len(tools))}


def test_the_workflows_name_tools_that_exist() -> None:
    rows = _rows("Things to ask", "| Goal | Ask, for example | Tools | Good to know |")
    named = {name for _, _, tools, _ in rows for name in _names(tools)}
    assert named
    assert named <= set(_tools())


def test_the_tables_of_arguments_are_those_a_client_discovers() -> None:
    tools = _tools()
    header = "| Argument | Type | Meaning |"
    documented = {
        name: {arg for row in _rows(name, header) for arg in _names(row[0])}
        for name in tools
    }
    # Two sections say in words what another table lists.
    of_a_list = {"sort", "descending", "page", "limit", "after", "custom_fields"}
    documented["analyze_collection"] |= documented["get_collection"] - of_a_list
    documented["get_collection_value"] = {"cache", "max_age_seconds"}
    assert documented == tools
