"""The package's import graph: shared configuration sits in a leaf module and
no module imports another that imports it back, even from inside a function."""

from __future__ import annotations

import ast
from graphlib import TopologicalSorter
from pathlib import Path

import agent_discogs

PACKAGE = "agent_discogs"
ROOT = Path(agent_discogs.__file__).parent

# The modules any caller may use, the CLI or not.
SHARED = (
    "account",
    "batch",
    "client",
    "collection",
    "collection_reads",
    "discography",
    "entities",
    "errors",
    "inventory",
    "marketplace",
    "pagination",
    "refs",
    "releases",
    "searches",
    "trace",
    "wantlist",
)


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


def test_config_imports_nothing_from_the_package() -> None:
    assert _import_graph()[f"{PACKAGE}.config"] == set()


def test_rows_imports_nothing_from_the_package_but_refs() -> None:
    assert _import_graph()[f"{PACKAGE}.rows"] <= {f"{PACKAGE}.refs"}


def test_projections_does_not_import_formatting() -> None:
    # The JSON side reads rows through `rows`, never through the text renderer.
    assert f"{PACKAGE}.formatting" not in _import_graph()[f"{PACKAGE}.projections"]


def test_shared_modules_do_not_import_the_cli() -> None:
    graph = _import_graph()
    cli = {name for name in graph if name.startswith(f"{PACKAGE}.commands")}
    cli |= {f"{PACKAGE}.{name}" for name in ("error_view", "style", "trace_view")}
    cli.add(PACKAGE)
    for name in SHARED:
        assert not graph[f"{PACKAGE}.{name}"] & cli, name


def test_shared_modules_do_not_import_click() -> None:
    """They run for any caller, so they never look for a click context."""
    for name in SHARED:
        tree = ast.parse((ROOT / f"{name}.py").read_text(encoding="utf-8"))
        imported = {
            (alias.name if isinstance(node, ast.Import) else node.module or "")
            for node in ast.walk(tree)
            if isinstance(node, ast.Import | ast.ImportFrom)
            for alias in node.names
        }
        assert "click" not in {found.partition(".")[0] for found in imported}, name


def test_package_has_no_import_cycle() -> None:
    # Raises graphlib.CycleError naming the cycle.
    TopologicalSorter(_import_graph()).prepare()
