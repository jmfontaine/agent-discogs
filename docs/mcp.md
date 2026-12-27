# MCP server

`agent-discogs mcp serve` is a local [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server. An MCP client starts it as a child process, writes messages to its stdin and reads answers from its stdout. It opens no network port and never asks for input.

An agent that can run shell commands does not need it: the commands print less, and `agent-discogs skills get core` explains them. The server is for clients that only speak MCP.

The server has no tool yet. A client can connect to it and discover it, and nothing more.

## Install

The server needs the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), which the extra `mcp` adds. The commands work without it.

```bash
pipx install "agent-discogs[mcp]"
uv tool install "agent-discogs[mcp]"
pip install "agent-discogs[mcp]"
```

To add it to an existing pipx installation, run `pipx install --force "agent-discogs[mcp]"`. The Homebrew formula does not include the extra: use pipx or uv for the server.

Without the extra, `mcp serve` exits 1 with [a message that says how to install it](errors.md#mcp-serve-without-its-extra).

## Set up a client

Most clients read a JSON configuration with an `mcpServers` object. For an installed agent-discogs:

```json
{
  "mcpServers": {
    "discogs": {
      "command": "agent-discogs",
      "args": ["mcp", "serve"]
    }
  }
}
```

A client started from the desktop may not find a program on your shell's `PATH`. Then give the full path, which `command -v agent-discogs` prints.

`uvx` and `pipx run` start the same command without an installation:

```json
{
  "mcpServers": {
    "discogs": {
      "command": "uvx",
      "args": ["--from", "agent-discogs[mcp]", "agent-discogs", "mcp", "serve"]
    }
  }
}
```

For pipx, the command is `pipx` and the arguments are `run`, `--spec`, `agent-discogs[mcp]`, `agent-discogs`, `mcp`, `serve`.

## What the server does with its streams

- **stdout** carries protocol messages only. While the server runs, any other output of the process goes to stderr.
- **stdin** carries the client's messages. When the client closes it, the server stops and exits 0. Ctrl-C stops it too.
- **stderr** carries log lines, such as a warning about a malformed message. It is not a sign of failure.

Starting the server and discovering it reads no credentials and no cache, and sends nothing to Discogs.

`mcp serve` takes no [global option](errors.md#a-global-option-with-mcp-serve). Under `AGENT_DISCOGS_DEBUG=1` it prints no debug panel, so a shell that exports it for the other commands does no harm.
