#!/usr/bin/env python
"""Smoke-check an installed agent-discogs distribution.

Usage::

    python scripts/check_installed_package.py [mcp]

Run with the interpreter of a clean environment where the wheel or sdist was
installed from its published metadata (not from ``uv.lock``). Check that the
package imports from that environment and that pydantic is at least 2.14.

Check that ``agent-discogs --version`` reports the installed version and
``python -m agent_discogs --version`` prints the same output. Then use the
console script to list the bundled guides and read ``core``, ``review`` and
``tracks`` with their references. None of these checks needs the network.

Check that the MCP SDK is there only when the package was installed with its
``mcp`` extra, which the argument says. Without it, ``agent-discogs mcp serve``
must say what to install, on stderr alone; ``check_mcp_server.py`` checks the
server itself.
"""

from __future__ import annotations

import subprocess
import sys
import sysconfig
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path

import pydantic

import agent_discogs

MINIMUM_PYDANTIC = (2, 14)

SKILLS = ("collection", "core", "marketplace", "pressings", "review", "tracks")
# The references `skills get <name> --full` appends, for the skills printed here.
SKILLS_DIR = Path(agent_discogs.__file__).parent / "skills"
REFERENCES = {
    "core": (
        "collector-profile.md",
        "commands.md",
        "discogs-domain.md",
        "errors.md",
        "json-output.md",
        "many-refs.md",
        "recommendations.md",
        "responsible-use.md",
        "search-patterns.md",
        "tasks.md",
    ),
    "review": ("reporting.md",),
    "tracks": ("track-research.md",),
}


def fail(message: str) -> None:
    print(f"check_installed_package: {message}", file=sys.stderr)
    raise SystemExit(1)


def check_import_location() -> None:
    package = Path(agent_discogs.__file__).resolve()
    site_packages = Path(sysconfig.get_paths()["purelib"]).resolve()
    if not package.is_relative_to(site_packages):
        fail(f"agent_discogs was imported from {package}, not from {site_packages}")
    print(f"import path ok: {package}")


def check_pydantic() -> None:
    major, minor = pydantic.VERSION.split(".")[:2]
    installed = int(major), int(minor)
    python = sys.version.split()[0]
    if installed < MINIMUM_PYDANTIC:
        fail(
            f"pydantic {pydantic.VERSION} is below the "
            f"{'.'.join(map(str, MINIMUM_PYDANTIC))} floor required on Python {python}"
        )
    print(f"pydantic ok: {pydantic.VERSION} on Python {python}")


def run(*command: str) -> str:
    result = subprocess.run(  # noqa: S603  # argv is fixed; nothing user-supplied
        command, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        shown = " ".join(command)
        fail(f"`{shown}` exited {result.returncode}:\n{result.stderr}")
    return result.stdout


def console_script() -> str:
    # The console script next to this interpreter: proves the entry point was
    # installed, not just that the package imports.
    script = Path(sys.executable).with_name("agent-discogs")
    if not script.exists():
        fail(f"console script not installed at {script}")
    return str(script)


def run_cli(*args: str) -> str:
    return run(console_script(), *args)


def check_cli() -> None:
    installed = version("agent-discogs")
    out = run_cli("--version")
    if installed not in out:
        fail(f"--version printed {out.strip()!r}, expected {installed}")
    if run(sys.executable, "-m", "agent_discogs", "--version") != out:
        fail("python -m agent_discogs is not the console script's CLI")

    out = run_cli("skills", "list")
    listed = [line.split(" ", 1)[0] for line in out.splitlines()]
    if listed != list(SKILLS):
        fail(f"skills list names {listed}, expected {list(SKILLS)}")

    for name, references in REFERENCES.items():
        brief = run_cli("skills", "get", name)
        if not brief.startswith(f"---\nname: {name}\n"):
            fail(f"skills get {name} did not print SKILL.md front-matter")
        out = run_cli("skills", "get", name, "--full")
        if not out.startswith(brief):
            fail(f"skills get {name} --full does not start with the short guide")
        missing = [ref for ref in references if f"<!-- references/{ref} -->" not in out]
        if missing:
            fail(f"skills get {name} --full is missing {', '.join(missing)}")
        for ref in references:
            alone = run_cli("skills", "get", name, "--ref", ref.removesuffix(".md"))
            shipped = SKILLS_DIR / name / "references" / ref
            if alone != shipped.read_text(encoding="utf-8"):
                fail(f"skills get {name} --ref did not print {ref} as it is shipped")
        print(f"skill ok: {name} with {len(references)} refs")
    print(f"cli ok: agent-discogs {installed}")


def check_mcp_extra(*, expected: bool) -> None:
    installed = find_spec("mcp") is not None
    if installed != expected:
        fail(f"the MCP SDK is {'' if installed else 'not '}installed")
    if "agent-discogs[mcp]" not in run_cli("mcp", "serve", "--help"):
        fail("mcp serve --help does not name the extra")
    if not installed:
        result = subprocess.run(  # noqa: S603  # argv is fixed
            [console_script(), "mcp", "serve"],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        named = "agent-discogs[mcp]" in result.stderr
        if (result.returncode, result.stdout, named) != (1, "", True):
            fail(f"mcp serve without the SDK exited {result.returncode}: {result}")
    print(f"mcp ok: {'with' if installed else 'without'} the extra")


def main(extras: list[str]) -> None:
    check_import_location()
    check_pydantic()
    check_cli()
    check_mcp_extra(expected="mcp" in extras)


if __name__ == "__main__":
    main(sys.argv[1:])
