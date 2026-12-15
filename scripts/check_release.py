#!/usr/bin/env python
"""Refuse to publish a build that its tag does not name.

Usage::

    uv run --no-project python scripts/check_release.py <dist-directory> <tag> <commit>

The publish workflow starts for every tag that matches ``v*``, however it was
made: by ``just release``, but also through the GitHub web interface, by a
plain ``git tag``, or on a commit outside ``main``. A version uploaded to PyPI
can never be replaced, so the workflow runs this script before the upload and
uploads nothing unless all three checks pass:

- the version in the wheel's metadata is a release version, ``X.Y.Z``;
- the tag is ``v`` followed by that version;
- the commit is on ``origin/main``.

Each failed check prints its own line to stderr. To run the checks without
tagging or publishing, build and fetch first; the dist directory must hold no
wheel but the one being checked::

    uv build
    git fetch origin
    uv run --no-project python scripts/check_release.py dist vX.Y.Z HEAD
"""

from __future__ import annotations

import re
import subprocess
import sys
import zipfile
from email.parser import HeaderParser
from pathlib import Path

MAIN = "origin/main"
# Fully qualified: git resolves a bare `origin/main` to a tag of that name
# before the remote-tracking branch, and the workflow fetches every tag.
MAIN_REF = "refs/remotes/origin/main"
# ASCII digits only: `\d` also matches other scripts' digits.
RELEASE_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def fail(message: str) -> None:
    print(f"check_release: {message}", file=sys.stderr)
    raise SystemExit(1)


def built_version(dist: Path) -> tuple[str, str]:
    """The name of the one wheel in `dist`, and the version its METADATA
    declares, which is what PyPI files the upload under."""
    wheels = sorted(dist.glob("*.whl"))
    if len(wheels) != 1:
        fail(f"expected exactly one wheel in {dist}, found {len(wheels)}")
    with zipfile.ZipFile(wheels[0]) as archive:
        # The top-level `<name>-<version>.dist-info/METADATA` only.
        metadata = [
            name
            for name in archive.namelist()
            if name.count("/") == 1 and name.endswith(".dist-info/METADATA")
        ]
        if len(metadata) != 1:
            fail(f"{wheels[0].name} has {len(metadata)} dist-info METADATA files")
        text = archive.read(metadata[0]).decode("utf-8")
    version = HeaderParser().parsestr(text)["Version"]
    if not version:
        fail(f"{wheels[0].name} METADATA declares no Version")
    return wheels[0].name, version.strip()


def main_error(commit: str) -> str | None:
    """Why `commit` does not count as on main, or None when it does.

    `git merge-base --is-ancestor` exits 0 when it is an ancestor of MAIN (or
    MAIN itself), 1 when it is not, and anything else when git could not tell,
    such as for an unknown commit or a missing MAIN.
    """
    result = subprocess.run(  # noqa: S603  # argv is fixed; the commit is one argument
        ["git", "merge-base", "--is-ancestor", commit, MAIN_REF],  # noqa: S607  # git from PATH
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        return None
    if result.returncode == 1:
        return f"commit {commit} is not on {MAIN}"
    return (
        f"could not check whether commit {commit} is on {MAIN}: "
        f"{result.stderr.strip() or f'git exited {result.returncode}'}"
    )


def main() -> None:
    args = sys.argv[1:]
    if len(args) != 3:  # noqa: PLR2004
        fail("usage: check_release.py <dist-directory> <tag> <commit>")
    dist, tag, commit = Path(args[0]), args[1], args[2]

    wheel, version = built_version(dist)
    errors = []
    if not RELEASE_VERSION.fullmatch(version):
        errors.append(f"built version {version} is not a release version (X.Y.Z)")
    if tag != f"v{version}":
        errors.append(
            f"tag {tag} does not name the built version {version}; expected v{version}"
        )
    if (error := main_error(commit)) is not None:
        errors.append(error)

    if errors:
        for error in errors:
            print(f"check_release: {error}", file=sys.stderr)
        raise SystemExit(1)
    print(f"ok: tag {tag} names {wheel}, and commit {commit} is on {MAIN}")


if __name__ == "__main__":
    main()
