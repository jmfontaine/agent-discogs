"""The package's import graph: which modules belong to the CLI and which to the MCP
server, that no other module depends on them or on what they need, that neither
interface imports the other, that the leaf modules import none, and that no module
imports another that imports it back, even from inside a function.

The last tests run in a new process, since the test process has loaded the CLI
already: the shared modules where click cannot be imported, and the CLI where
ctypes, or the MCP SDK, cannot."""

from __future__ import annotations

import ast
import subprocess
import sys
from graphlib import TopologicalSorter
from pathlib import Path

import pytest

import agent_discogs

PACKAGE = "agent_discogs"
ROOT = Path(agent_discogs.__file__).parent

# The CLI: the entry points, the commands, and what words, colors and prints
# their output. Every module but these and those of MCP is shared, a new one
# included: any caller may use it, the CLI or not.
CLI = (
    "__main__",
    "cli",
    "commands",
    "error_view",
    "formatting",
    "json_output",
    "runfile",
    "style",
    "trace_view",
)

# The MCP server, which needs the `mcp` extra. `mcp serve` loads it by name.
MCP = "mcp_server"

# The modules that import nothing from the package.
LEAVES = ("config", "keychain", "no_follow", "spans")

# What a shared module may import besides the standard library and the package:
# neither click nor the SDK of any other interface, such as MCP.
SHARED_DEPENDENCIES = {"discogs_sdk", "pydantic"}


def _module_name(path: Path) -> str:
    parts = path.relative_to(ROOT).with_suffix("").parts
    return ".".join((PACKAGE, *parts)).removesuffix(".__init__")


def _first_party_imports(path: Path, modules: set[str]) -> set[str]:
    """Every package module `path` imports, at any depth in the file.

    `TYPE_CHECKING` blocks count too: a type-only back-reference is still a
    cycle in the design, even though it never runs."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        # Relative imports would slip past the name matching below.
        assert not (isinstance(node, ast.ImportFrom) and node.level), (
            f"{path.name}:{node.lineno} uses a relative import"
        )
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name in modules)
        elif isinstance(node, ast.ImportFrom) and node.module in modules:
            # `from agent_discogs import trace` imports the submodule `trace`.
            for alias in node.names:
                sub = f"{node.module}.{alias.name}"
                found.add(sub if sub in modules else node.module)
    return found


def _import_graph() -> dict[str, set[str]]:
    paths = {_module_name(p): p for p in ROOT.rglob("*.py")}
    modules = set(paths)
    return {
        name: _first_party_imports(path, modules) - {name}
        for name, path in paths.items()
    }


@pytest.mark.parametrize("name", LEAVES)
def test_a_leaf_module_imports_nothing_from_the_package(name: str) -> None:
    assert _import_graph()[f"{PACKAGE}.{name}"] == set()


def test_rows_imports_nothing_from_the_package_but_refs() -> None:
    assert _import_graph()[f"{PACKAGE}.rows"] <= {f"{PACKAGE}.refs"}


def test_projections_does_not_import_formatting() -> None:
    # The JSON side reads rows through `rows`, never through the text renderer.
    assert f"{PACKAGE}.formatting" not in _import_graph()[f"{PACKAGE}.projections"]


def _is_cli(module: str) -> bool:
    return module.removeprefix(f"{PACKAGE}.").partition(".")[0] in CLI


def _is_mcp(module: str) -> bool:
    return module.removeprefix(f"{PACKAGE}.").partition(".")[0] == MCP


def _shared() -> list[str]:
    return sorted(n for n in _import_graph() if not _is_cli(n) and not _is_mcp(n))


def _dependencies(path: Path) -> set[str]:
    """The top-level packages `path` imports from outside the standard library
    and this package, at any depth in the file, `TYPE_CHECKING` included."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add((node.module or "").partition(".")[0])
    return found - sys.stdlib_module_names - {PACKAGE}


def test_every_cli_module_exists() -> None:
    # A renamed module would leave the list, and become shared, unnoticed.
    modules = {name.split(".")[1] for name in _import_graph() if "." in name}
    assert set(CLI) <= modules


def test_the_package_root_imports_nothing() -> None:
    # Importing any module runs it first, so what it loads, everyone loads.
    root = ast.parse((ROOT / "__init__.py").read_text(encoding="utf-8"))
    found = [n for n in ast.walk(root) if isinstance(n, ast.Import | ast.ImportFrom)]
    assert found == []


def test_shared_modules_do_not_import_the_cli() -> None:
    """Shared modules import only shared ones, so none reaches the CLI through
    another either."""
    graph = _import_graph()
    reached = {name: {m for m in graph[name] if _is_cli(m)} for name in _shared()}
    assert {name: found for name, found in reached.items() if found} == {}


def test_shared_modules_import_no_interface() -> None:
    """They run for any caller, so they never look for a click context, nor for
    another interface's."""
    paths = {_module_name(path): path for path in ROOT.rglob("*.py")}
    extra = {n: _dependencies(paths[n]) - SHARED_DEPENDENCIES for n in _shared()}
    assert {name: found for name, found in extra.items() if found} == {}


def test_the_mcp_server_imports_only_the_sdk_and_shared_modules() -> None:
    graph = _import_graph()
    paths = {_module_name(path): path for path in ROOT.rglob("*.py")}
    server = [name for name in graph if _is_mcp(name)]
    assert len(server) > 1
    for name in server:
        assert not {m for m in graph[name] if _is_cli(m)}, name
        assert _dependencies(paths[name]) <= SHARED_DEPENDENCIES | {"mcp"}, name


def test_only_the_mcp_server_imports_the_mcp_sdk() -> None:
    """Nothing else imports it, or the server, not even the command that starts it:
    without the extra, the rest of the package must load."""
    graph = _import_graph()
    paths = {_module_name(path): path for path in ROOT.rglob("*.py")}
    others = [name for name in graph if not _is_mcp(name)]
    assert not {n for n in others if any(_is_mcp(m) for m in graph[n])}
    assert not {n for n in others if "mcp" in _dependencies(paths[n])}


def _run_without_click(script: str, tmp_path: Path) -> None:
    """Run `script` in a new process that cannot import click or MCP, then check
    that it loaded no module of the CLI."""
    program = f"""
import sys
sys.modules["click"] = sys.modules["mcp"] = None
{script}
loaded = {{m.split(".")[1] for m in sys.modules if m.startswith("{PACKAGE}.")}}
assert not loaded & {set(CLI)!r}, loaded
"""
    env = {"DISCOGS_TOKEN": "t0k3n", "XDG_CACHE_HOME": str(tmp_path)}
    result = subprocess.run(  # noqa: S603  # this file's own scripts
        [sys.executable, "-I", "-c", program],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert (result.returncode, result.stderr) == (0, "")


def test_shared_modules_load_without_click(tmp_path: Path) -> None:
    names = _shared()
    assert f"{PACKAGE}.searches" in names
    _run_without_click("\n".join(f"import {name}" for name in names), tmp_path)


def test_operations_run_without_click(tmp_path: Path) -> None:
    """One operation of each kind, over a mock transport: guides, status, the
    account, a stored token, a lookup and its projection, the cache."""
    script = """
import functools
import httpx2
from discogs_sdk import Discogs
from agent_discogs import (
    account, client, errors, guides, keychain, maintenance, projections, releases,
    stored_token,
)

def respond(request):
    if request.url.path == "/oauth/identity":
        return httpx2.Response(200, json={"id": 1, "username": "vinyl_fan"})
    body = {"id": 1, "title": "Sides", "notes": "By [a3857]"}
    return httpx2.Response(200, json=body)

http = httpx2.Client(transport=httpx2.MockTransport(respond))
client.Discogs = functools.partial(Discogs, http_client=http)
written = []
keychain.available = lambda: True
keychain.write = written.append

assert guides.read_guide("core").startswith("---\\nname: core\\n")
with client.Invocation() as invocation:
    assert maintenance.read_status(invocation).auth_mode == "token"
    assert account.identify(invocation).username == "vinyl_fan"
    found = releases.read_release(invocation, 1)
    shown = projections.project_release(found.release, include=("notes",))
    assert shown["notes"] == "By @a3857"
    failure = errors.classify(invocation, ValueError("no"))
    assert failure.code == "invalid_argument"
    maintenance.clear_cache(invocation)
with client.Invocation() as invocation:
    assert stored_token.store(invocation, "n3w") == "vinyl_fan"
assert written == ["n3w"]
"""
    _run_without_click(script, tmp_path)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows needs ctypes")
def test_the_cli_starts_without_ctypes(tmp_path: Path) -> None:
    """A Python built without libffi has none, and in the package only the Windows
    side of `no_follow` needs it: `backup_files` does without. The other side of
    `no_follow` writes and reads the profile."""
    program = """
import sys
sys.modules["ctypes"] = sys.modules["_ctypes"] = None
from agent_discogs.cli import cli
for line in ("--version", "status", "skills list", "profile init", "profile show"):
    cli(line.split(), standalone_mode=False)
"""
    env = {
        "DISCOGS_TOKEN": "t0k3n",
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
    }
    result = subprocess.run(  # noqa: S603  # this file's own script
        [sys.executable, "-I", "-c", program],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert (result.returncode, result.stderr) == (0, "")
    profile = tmp_path / "config" / "agent-discogs" / "collector.md"
    assert result.stdout.endswith(f"{profile}\n{profile.read_text(encoding='utf-8')}")


def test_the_cli_starts_without_the_mcp_sdk() -> None:
    program = """
import sys
sys.modules["mcp"] = None
from agent_discogs.cli import cli
for line in ("--help", "mcp --help", "mcp serve --help", "skills list"):
    cli(line.split(), standalone_mode=False)
assert not [name for name in sys.modules if name.startswith(("mcp.", "anyio"))]
"""
    result = subprocess.run(  # noqa: S603  # this file's own script
        [sys.executable, "-I", "-c", program],
        capture_output=True,
        text=True,
        check=False,
        env={},
    )
    assert (result.returncode, result.stderr) == (0, "")
    assert "agent-discogs[mcp]" in result.stdout


def test_package_has_no_import_cycle() -> None:
    # Raises graphlib.CycleError naming the cycle.
    TopologicalSorter(_import_graph()).prepare()
