"""The MCP server behind `agent-discogs mcp serve`.

An interface of its own, beside the CLI: its modules import the MCP SDK (the `mcp`
extra) and the shared modules, never click or a module of the CLI. Only
`commands/mcp.py` loads them, through `importlib` once it must serve, so that no other
command needs the SDK or pays for it (`tests/test_imports.py`)."""
