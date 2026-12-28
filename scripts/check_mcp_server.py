#!/usr/bin/env python
"""Check the MCP server of an installed agent-discogs, as an MCP client starts it.

Usage::

    python scripts/check_mcp_server.py [<command>...]

Run with the interpreter of an environment that has the MCP SDK. <command> starts the
server, by default the console script next to this interpreter. Another one checks a
launcher, here with the wheel `uv build` made::

    python scripts/check_mcp_server.py \\
        uvx --python ">=3.11" --from "$(echo dist/*.whl)[mcp]" \\
        agent-discogs mcp serve

First an SDK client starts the command, discovers the server, reads its guides and
leaves. A name that is no guide must be refused, a path included, and no answer may
hold the collector profile of the home it runs in. Then the script speaks to the server
directly, to see both streams whole: stdout must hold protocol messages only, with
AGENT_DISCOGS_DEBUG set, and closing stdin must end the process with exit status 0. The
server runs without credentials and must create no cache. Nothing is sent to Discogs.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
from importlib.metadata import version
from pathlib import Path

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from agent_discogs.collector_profile import location

DEFAULT = (str(Path(sys.executable).with_name("agent-discogs")), "mcp", "serve")
# Every tool a client is to find, and no other: none logs in, writes a file, clears the
# cache or runs a command.
TOOLS = (
    *("get_details", "get_tracklist", "search", "get_releases", "get_versions"),
    *("get_market_stats", "get_price_suggestions", "get_wantlist"),
    *("get_seller_inventory", "get_lists", "get_collection", "check_ownership"),
    *("analyze_collection", "get_collection_value", "get_guide"),
)
# Written to the collector profile, and looked for in what the server says.
PRIVATE = "PRIVATE-PROFILE"
# A launcher may have to install the package first.
SECONDS = 300


def fail(message: str) -> None:
    print(f"check_mcp_server: {message}", file=sys.stderr)
    raise SystemExit(1)


async def discover(command: list[str], env: dict[str, str]) -> None:
    server = StdioServerParameters(command=command[0], args=command[1:], env=env)
    async with asyncio.timeout(SECONDS), Client(stdio_client(server)) as client:
        found = client.server_info
        tools = (await client.list_tools()).tools
        read = await read_guides(client, env)
    installed = version("agent-discogs")
    if found is None or (found.name, found.version) != ("agent-discogs", installed):
        fail(f"the server does not say it is agent-discogs {installed}: {found}")
    names = [tool.name for tool in tools]
    if names != list(TOOLS):
        fail(f"the server does not serve the tools expected, but {names}")
    print(f"discovery ok: agent-discogs {installed}, tools: {', '.join(names)}")
    print(f"guides ok: {read} read, and nothing outside them")


async def read_guides(client: Client, env: dict[str, str]) -> int:
    """How many guides and references the server lists, all of which it can read."""

    async def _ask(**given: str) -> tuple[bool, str]:
        result = await client.call_tool("get_guide", given)
        text = "".join(getattr(block, "text", "") for block in result.content)
        if PRIVATE in text:
            fail(f"get_guide {given} shows the collector profile")
        return bool(result.is_error), text

    failed, listed = await _ask()
    names = re.findall(r"^- `([\w-]+)`: ", listed, re.MULTILINE)
    pairs = re.findall(r'"guide": "([\w-]+)", "reference": "([\w-]+)"', listed)
    if failed or not names or not pairs or version("agent-discogs") not in listed:
        fail(f"get_guide does not list the guides of this version:\n{listed}")
    given = [{"guide": name} for name in names]
    given += [{"guide": guide, "reference": ref} for guide, ref in pairs]
    for arguments in given:
        failed, text = await _ask(**arguments)
        if failed or not text.startswith("# "):
            fail(f"get_guide {arguments} is no guide:\n{text}")
    profile = location()
    if not profile.is_relative_to(env["XDG_CONFIG_HOME"]):
        fail(f"the server would look for the collector profile elsewhere: {profile}")
    refused: list[dict[str, str]] = [
        {"guide": "nope"},
        {"guide": "review"},
        {"guide": "/etc/passwd"},
        {"guide": "../skills/core"},
        {"guide": str(profile)},
        {"guide": "core", "reference": "pressings-guide"},
        {"guide": "core", "reference": "../../pressings/references/pressings-guide"},
        {"guide": "core", "reference": str(profile.with_suffix(""))},
    ]
    for arguments in refused:
        failed, text = await _ask(**arguments)
        if not failed:
            fail(f"get_guide {arguments} is not refused:\n{text}")
    return len(given)


def check_streams(command: list[str], env: dict[str, str]) -> None:
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "check_mcp_server", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    with (
        tempfile.TemporaryFile("w+") as log,
        subprocess.Popen(  # noqa: S603  # the command of whoever runs this script
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            env=env,
            start_new_session=True,
        ) as process,
    ):
        assert process.stdin is not None  # noqa: S101  # for the type checker
        assert process.stdout is not None  # noqa: S101  # for the type checker
        # A launcher runs the server as its child: a hang ends both.
        limit = threading.Timer(SECONDS, os.killpg, (process.pid, signal.SIGKILL))
        limit.start()
        try:
            process.stdin.writelines(f"{json.dumps(m)}\n" for m in messages)
            process.stdin.flush()
            # Closing stdin cancels a request that has no answer yet.
            answers = process.stdout.readline() + process.stdout.readline()
            process.stdin.close()
            stdout = answers + process.stdout.read()
            process.wait()
        finally:
            limit.cancel()
        log.seek(0)
        stderr = log.read()
    if process.returncode != 0:
        fail(f"exit status {process.returncode} once stdin closed:\n{stderr}")
    if [json.loads(line).get("id") for line in stdout.splitlines()] != [1, 2]:
        fail(f"stdout is not the two answers expected:\n{stdout}")
    if "── debug" in stderr or "api:" in stderr:
        fail(f"stderr holds a report of the CLI:\n{stderr}")
    print("streams ok: two answers on stdout, exit status 0 once stdin closed")


def main(command: list[str]) -> None:
    with tempfile.TemporaryDirectory() as cache, tempfile.TemporaryDirectory() as home:
        os.environ["XDG_CONFIG_HOME"] = home
        profile = location()
        profile.parent.mkdir()
        profile.write_text(PRIVATE, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("DISCOGS_")}
        env |= {"XDG_CACHE_HOME": cache, "AGENT_DISCOGS_DEBUG": "1"}
        asyncio.run(discover(command, env))
        check_streams(command, env)
        if (Path(cache) / "agent-discogs").exists():
            fail("the server opened the cache")


if __name__ == "__main__":
    main(sys.argv[1:] or list(DEFAULT))
