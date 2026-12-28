"""`mcp serve`: run the MCP server for the client that started this process.

The server (`mcp_server/`) needs the MCP SDK, which only the `mcp` extra installs. So
this module names it as a string and loads it when it must serve: the CLI starts, and
shows this command's help, without the SDK."""

from __future__ import annotations

import importlib

import click
from click.core import ParameterSource

from agent_discogs.client import Invocation
from agent_discogs.error_view import fail

_SERVER = "agent_discogs.mcp_server.server"

_NO_SDK = (
    "mcp serve needs the MCP SDK, which this installation does not have. Install "
    "agent-discogs with its mcp extra: 'pipx install --force \"agent-discogs[mcp]\"', "
    "'uv tool install \"agent-discogs[mcp]\"' or 'pip install \"agent-discogs[mcp]\"'."
)


@click.group()
def mcp() -> None:
    """Serve Discogs to an MCP client (needs the extra agent-discogs[mcp])."""


def _refuse_global_options(ctx: click.Context) -> None:
    """Each global option is about one command's requests or output, and the server
    answers many calls, on a stdout that belongs to the protocol. One typed here
    would be ignored, so it is refused. `AGENT_DISCOGS_DEBUG` may be set for the
    whole session, so it is not: the group leaves its report out instead."""
    root = ctx.find_root()
    typed = [
        param.opts[0]
        for param in root.command.params
        if param.name is not None
        and root.get_parameter_source(param.name) is ParameterSource.COMMANDLINE
    ]
    if typed:
        msg = (
            f"mcp serve takes no global option, and {', '.join(typed)} was given. "
            "Run 'agent-discogs mcp serve'."
        )
        raise click.UsageError(msg)


@mcp.command()
@click.pass_context
def serve(ctx: click.Context) -> None:
    """Run the MCP server on stdin and stdout, until stdin closes.

    An MCP client starts this command itself: it is no way to read Discogs from a
    shell. It opens no network port and never asks for input. It takes no global
    option. Ask the server for its available tools.

    It needs the MCP SDK, which the extra "mcp" adds. Install agent-discogs with it,
    or have the client start one of these, which install nothing for good:

    \b
      uvx --python ">=3.11" --from "agent-discogs[mcp]" agent-discogs mcp serve
      pipx run --spec "agent-discogs[mcp]" agent-discogs mcp serve

    Client configuration:
    https://github.com/jmfontaine/agent-discogs/blob/main/docs/mcp.md
    """
    _refuse_global_options(ctx)
    invocation: Invocation = ctx.obj
    try:
        server = importlib.import_module(_SERVER)
    except ImportError as e:
        if e.name is None or e.name.partition(".")[0] != "mcp":
            raise
        fail(invocation, ValueError(_NO_SDK), json_output=False)
    server.serve()
