"""The server: its identity, its tools and its life on stdin and stdout.

The SDK owns the protocol. `Server` answers discovery, for clients of both protocol
eras, and advertises only what has a handler here. `stdio_server()` keeps the protocol
channel to itself while it serves: file descriptor 1 leads to stderr, so no stray
output, a child process's included, mixes with the messages, and descriptor 0 to the
null device, so nothing can ask for input."""

from __future__ import annotations

import asyncio
import signal
from importlib.metadata import version
from typing import Any

from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.types import ListToolsResult, PaginatedRequestParams

_NAME = "agent-discogs"


async def _list_tools(
    _context: ServerRequestContext[Any], _params: PaginatedRequestParams | None
) -> ListToolsResult:
    return ListToolsResult(tools=[])


def build() -> Server[Any]:
    """The server, not yet connected. Building it reads no credentials and no cache,
    and sends nothing."""
    return Server(
        _NAME,
        version=version(_NAME),
        title="Discogs",
        description="The Discogs music database. This version offers no tool yet.",
        website_url="https://github.com/jmfontaine/agent-discogs",
        on_list_tools=_list_tools,
    )


async def _run() -> None:
    server = build()
    async with stdio_server() as (messages, answers):
        await server.run(messages, answers, server.create_initialization_options())


def serve() -> None:
    """Serve one client until it closes stdin, or until Ctrl-C.

    The SDK reads stdin on a thread that only a line or the end of stdin wakes, so
    Python's own handling of Ctrl-C would wait for it. The system's ends the process
    at once: a request on its way to Discogs is a read, and the cache is on disk."""
    previous = signal.signal(signal.SIGINT, signal.SIG_DFL)
    try:
        asyncio.run(_run())
    finally:
        signal.signal(signal.SIGINT, previous)
