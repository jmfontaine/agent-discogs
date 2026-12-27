#!/usr/bin/env python
"""Check that an environment holds the lowest versions agent-discogs allows.

Usage::

    python scripts/check_dependency_floors.py [<extra>...]

Run with the interpreter of the environment CI resolves with
``--resolution lowest-direct``. For each runtime dependency in
``pyproject.toml``, those of each extra named included, whose marker applies,
it prints the installed version next to the declared minimum (the ``>=``
bound) and fails unless the two are equal,
so the test run that follows really exercises every floor. A dependency with
no ``>=`` bound fails too: the lowest resolution would then pick whatever
ancient release the index still has. ``packaging`` comes with pytest, which
that environment installs.
"""

from __future__ import annotations

import sys
import tomllib
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


def floor(requirement: Requirement) -> Version | None:
    """The `>=` bound of `requirement`, or `None` when it declares none."""
    bounds = [Version(s.version) for s in requirement.specifier if s.operator == ">="]
    return max(bounds, default=None)


def main(extras: list[str]) -> int:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    optional = project["optional-dependencies"]
    entries = [*project["dependencies"], *(e for x in extras for e in optional[x])]
    print(f"Python {sys.version.split()[0]}")
    problems: list[str] = []
    for entry in entries:
        requirement = Requirement(entry)
        if requirement.marker is not None and not requirement.marker.evaluate():
            continue
        name = requirement.name
        minimum = floor(requirement)
        try:
            installed = version(name)
        except PackageNotFoundError:
            problems.append(f"{name} is not installed")
            continue
        print(f"{name} {installed} (declared {requirement.specifier})")
        if minimum is None:
            problems.append(f"{name} declares no minimum (>=) version")
        elif Version(installed) != minimum:
            problems.append(f"{name} {installed} is not its declared minimum {minimum}")
    for problem in problems:
        print(f"check_dependency_floors: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
