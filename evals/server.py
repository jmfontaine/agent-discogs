"""The MCP server of a run, and the official SDK's client that calls it.

`Server` starts `agent-discogs mcp serve` from the run's own PATH, as an MCP client
does: through the launcher of `program`, in the sandbox and with the environment of
`shell`, to which the SDK's client adds a few variables of the harness's own
(`evals/README.md`, Isolation). The CLI and the server of a run are therefore the same
installed package, and share its cache and its synthetic Discogs.

This is the one module here that needs the `mcp` extra. Nothing imports it by name but
through `importlib`, once a run needs it.
"""

from __future__ import annotations

import contextlib
import json
import tempfile
from functools import partial
from typing import IO, Any, Self

from anyio.from_thread import start_blocking_portal
from mcp import Client, MCPError, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, TextContent, Tool

from evals.goals import SetupError
from evals.shell import Shell

_START_LIMIT = 60.0  # seconds for each answer until the server is ready


def parameters(shell: Shell) -> StdioServerParameters:
    """What an MCP client is configured with to start the server of `shell`."""
    launcher = str(shell.bin / "agent-discogs")
    command, *args = shell.bounded([launcher, "mcp", "serve"])
    return StdioServerParameters(
        command=command, args=args, env=shell.env, cwd=shell.work
    )


def text_of(result: CallToolResult) -> str:
    """The text a client gives the model."""
    blocks = (b.text for b in result.content if isinstance(b, TextContent))
    return "\n".join(blocks)


class Server:
    """A context manager over one server process and its client. `mode` is how the
    client starts, as the SDK names it. A server that does not start is a
    `SetupError`."""

    def __init__(self, shell: Shell, mode: str = "auto") -> None:
        self._parameters = parameters(shell)
        self._mode = mode
        self._stack = contextlib.ExitStack()
        self._log: IO[str]
        self.portal: Any  # what runs the client, in a thread
        self.client: Any
        self.protocol = ""  # the version agreed on
        self.tools: list[Tool] = []
        self.instructions = ""

    def __enter__(self) -> Self:
        with contextlib.ExitStack() as stack:
            self._log = stack.enter_context(tempfile.TemporaryFile("w+"))
            self.portal = stack.enter_context(start_blocking_portal())
            transport = stdio_client(self._parameters, self._log)
            client = Client(
                transport, mode=self._mode, read_timeout_seconds=_START_LIMIT
            )
            try:
                self.client = stack.enter_context(
                    self.portal.wrap_async_context_manager(client)
                )
                self.tools = self.portal.call(client.list_tools).tools
            except (MCPError, OSError, ExceptionGroup) as e:
                raise SetupError(f"agent-discogs mcp serve: {e}: {self.log()}") from e
            self.protocol = client.protocol_version
            self.instructions = client.instructions or ""
            self._stack = stack.pop_all()
        return self

    def __exit__(self, *error: object) -> None:
        self._stack.close()

    def call(
        self, name: str, arguments: dict[str, Any], time_limit: float = 60.0
    ) -> CallToolResult:
        """The result of one call. A request the server refuses, or does not answer
        in time, raises `MCPError`."""
        call = partial(self.client.call_tool, read_timeout_seconds=time_limit)
        return self.portal.call(call, name, arguments)

    def answer(
        self, name: str, arguments: dict[str, Any], time_limit: float
    ) -> tuple[str, bool]:
        """What the model reads of one call, and whether the call failed."""
        try:
            result = self.call(name, arguments, time_limit)
        except MCPError as e:
            return f"error: {e}", True
        return text_of(result), bool(result.is_error)

    def guide(self) -> str:
        """The guide that the instructions of the server say to load first."""
        text, failed = self.answer("get_guide", {"guide": "core"}, 60)
        if failed:
            raise SetupError(f"get_guide failed: {text}")
        return text

    def definitions(self) -> list[dict[str, Any]]:
        """The tools as a chat API takes them, as the server describes them."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": json.loads(json.dumps(tool.input_schema)),
                },
            }
            for tool in self.tools
        ]

    def log(self) -> str:
        """What the server wrote to stderr so far."""
        self._log.seek(0)
        return self._log.read()
