"""The MCP server, through the SDK's own client: what a client discovers, and the
process an MCP client starts, from its first message to its exit.

The whole module skips where the `mcp` extra is not installed."""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import os
import subprocess
import sys
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from agent_discogs.mcp_server.server import build
from agent_discogs.mcp_server.tools import TOOLS

SERVE = [sys.executable, "-m", "agent_discogs", "mcp", "serve"]
VERSION = importlib.metadata.version("agent-discogs")


def ask(question: Callable[[Client], Awaitable[Any]]) -> Any:
    """What `question` answers, asked by a client connected to a new server."""

    async def _run() -> Any:
        async with Client(build()) as client:
            return await question(client)

    return asyncio.run(_run())


def test_a_client_discovers_the_identity_and_only_what_is_served() -> None:
    async def _discover(client: Client) -> Any:
        return client.server_info, client.server_capabilities, await client.list_tools()

    info, capabilities, listed = ask(_discover)
    assert (info.name, info.version) == ("agent-discogs", VERSION)
    assert set(capabilities.model_dump(exclude_none=True)) == {"tools"}
    assert [tool.name for tool in listed.tools] == list(TOOLS)


@pytest.fixture
def home(tmp_path: Path) -> dict[str, str]:
    """The environment of a server without credentials, whose home is empty."""
    empty = tmp_path / "home"
    empty.mkdir()
    paths = {"HOME": str(empty), "USERPROFILE": str(empty)}
    kept = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT")}
    return {**kept, **paths, "AGENT_DISCOGS_DEBUG": "1"}


def test_an_sdk_client_starts_the_process_and_discovers_it(
    home: dict[str, str], tmp_path: Path
) -> None:
    async def _discover() -> Any:
        parameters = StdioServerParameters(command=SERVE[0], args=SERVE[1:], env=home)
        with (tmp_path / "stderr").open("w") as log:
            async with (
                asyncio.timeout(60),
                Client(stdio_client(parameters, errlog=log)) as client,
            ):
                return client.server_info, await client.list_tools()

    info, listed = asyncio.run(_discover())
    assert info.version == VERSION
    assert [tool.name for tool in listed.tools] == list(TOOLS)
    assert (tmp_path / "stderr").read_text() == ""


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


def exchange(
    messages: list[dict[str, Any]], env: dict[str, str], log: Path
) -> dict[Any, Any]:
    """Start the server, send it `messages` and close stdin once each request has its
    answer: closing it cancels the others. Returns what stdout held, all of it, by id;
    `log` is given stderr. A server that hangs is killed, which fails the test."""
    requests = sum("id" in message for message in messages)
    with (
        log.open("w") as stderr,
        subprocess.Popen(  # noqa: S603  # this interpreter, fixed arguments
            SERVE,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            env=env,
        ) as process,
    ):
        assert process.stdin is not None
        assert process.stdout is not None
        limit = threading.Timer(60, process.kill)
        limit.start()
        try:
            process.stdin.writelines(f"{json.dumps(m)}\n" for m in messages)
            process.stdin.flush()
            lines = [process.stdout.readline() for _ in range(requests)]
            process.stdin.close()
            rest = process.stdout.read()
            process.wait()
        finally:
            limit.cancel()
    assert (process.returncode, rest) == (0, ""), log.read_text()
    return {answer["id"]: answer for answer in map(json.loads, lines)}


def _tool_call(number: int, name: str, arguments: Any) -> dict[str, Any]:
    params = {"name": name, "arguments": arguments}
    return {"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": params}


def test_the_process_writes_only_messages_and_stops_when_stdin_closes(
    home: dict[str, str], tmp_path: Path
) -> None:
    messages = [
        INITIALIZE,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "no/such/method"},
        {"jsonrpc": "2.0", "id": 4, "method": 5},
        _tool_call(5, "get_details", ["@r1"]),
        _tool_call(6, "no_such_tool", {}),
        _tool_call(7, "get_details", {"refs": ["1"]}),
    ]
    log = tmp_path / "stderr"
    answers = exchange(messages, home, log)
    assert answers[1]["result"]["serverInfo"]["version"] == VERSION
    assert [tool["name"] for tool in answers[2]["result"]["tools"]] == list(TOOLS)
    assert answers[3]["error"]["code"] == -32601  # method not found
    assert answers[4]["error"]["code"] == -32600  # invalid request
    # A call the protocol cannot read, and one to a tool there is not, are errors of
    # the request; arguments the tool does not take are the result of a call.
    assert answers[5]["error"]["code"] == -32602
    assert answers[6]["error"]["code"] == -32602
    assert answers[7]["result"]["isError"] is True
    # The malformed message is logged, and AGENT_DISCOGS_DEBUG adds no report.
    assert len(log.read_text().splitlines()) == 1
    assert list((tmp_path / "home").iterdir()) == []  # no cache was opened
