#!/usr/bin/env python
"""Fail unless a pull request changes the project version and nothing else.

Usage::

    python scripts/check_version_only.py <merge-commit> <pull-request-head>

Exit status 0 lets a pull request skip the full CI and the agent review, so
only what this script has checked passes. Anything else exits 1 with the
reason on stderr, what it could not read or did not expect included.

<merge-commit> is the one GitHub makes of a pull request, `refs/pull/<n>/merge`.
Its first parent is the base and its second must be <pull-request-head>, so the
merge of an earlier head is refused. The whole difference between the base and
the merge counts, never the last commit alone:

- `pyproject.toml` and `uv.lock` change, no other file does, and in each only
  the line of the project's own version;
- both files name the same version, before and after;
- `just release-prepare` or `just release-next` makes that change of version. A
  development version becomes a release whose tag is not on `origin`, or a
  release whose tag is on `origin` becomes the first development version of the
  next patch, minor or major.

Run the copy of this script on the base, as `ci.yml` and `just version-only`
do, so that the old one judges a pull request that edits it. CI still takes
`ci.yml` from the pull request, which can therefore change what is selected;
`just version-only`, run from `main`, refuses such a pull request.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from typing import Any

PROJECT = "agent-discogs"
MANIFEST = "pyproject.toml"
LOCKFILE = "uv.lock"
# What `git diff-tree` says of a regular file whose content alone changed.
MODIFIED = re.compile(r":100644 100644 [0-9a-f]+ [0-9a-f]+ M")
# ASCII digits only, and no leading zero: what `uv version` writes.
NUMBER = "(0|[1-9][0-9]*)"
RELEASE = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}")
DEVELOPMENT = re.compile(rf"{RELEASE.pattern}\.dev{NUMBER}")


class NotVersionOnlyError(Exception):
    """Why the pull request does not qualify."""


def git(*args: str) -> bytes:
    result = subprocess.run(  # noqa: S603  # argv is fixed; revisions are arguments
        ["git", *args],  # noqa: S607  # git from PATH
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise NotVersionOnlyError(f"git {args[0]} failed: {result.stderr!r}")
    return result.stdout


def base_of(merge: str, head: str) -> str:
    """The base that `merge` merges `head` into."""
    parents = git("rev-list", "--no-walk", "--parents", merge, "--").decode().split()
    if len(parents) != 3 or parents[2] != head:  # noqa: PLR2004  # itself and two parents
        raise NotVersionOnlyError(f"{merge} is not the merge of {head} into its base")
    return parents[1]


def check_files(base: str, merge: str) -> None:
    changes = git("diff-tree", "-r", "-z", "--no-renames", base, merge)
    fields = changes.decode(errors="replace").split("\0")[:-1]
    files = dict(zip(fields[1::2], fields[::2], strict=True))
    if others := sorted(files.keys() - {MANIFEST, LOCKFILE}):
        raise NotVersionOnlyError(
            f"it changes a file other than {MANIFEST} and {LOCKFILE}: {others[0]!r}"
        )
    if len(files) != 2:  # noqa: PLR2004  # the manifest and the lockfile
        raise NotVersionOnlyError(f"it does not change both {MANIFEST} and {LOCKFILE}")
    for name, change in files.items():
        if not MODIFIED.fullmatch(change):
            raise NotVersionOnlyError(f"it does more to {name} than edit it")


def versioned(name: str, document: dict[str, Any]) -> dict[str, Any]:
    """The table of a parsed file that holds the project's version."""
    if name == MANIFEST:
        return document["project"]
    [package] = [p for p in document["package"] if p["name"] == PROJECT]
    return package


def change_of_version(name: str, base: str, merge: str) -> tuple[str, str]:
    """The version a file names in `base` and in `merge`, when that is all that
    differs: in its text, so that a comment counts, and in what the text means,
    so that the version is the project's own."""
    before, after = (git("cat-file", "blob", f"{rev}:{name}") for rev in (base, merge))
    try:
        document, expected = (tomllib.loads(b.decode()) for b in (after, before))
        old = versioned(name, expected)["version"]
        new = versioned(name, document)["version"]
        versioned(name, expected)["version"] = new
    except (ValueError, KeyError, TypeError) as e:
        raise NotVersionOnlyError(f"{name} could not be read: {e!r}") from e
    lines = before.split(b"\n"), after.split(b"\n")
    changed = [pair for pair in zip(*lines, strict=False) if pair[0] != pair[1]]
    line = tuple(f'version = "{version}"'.encode() for version in (old, new))
    if len(lines[0]) != len(lines[1]) or changed != [line] or document != expected:
        raise NotVersionOnlyError(
            f"it changes more in {name} than the project's version"
        )
    return old, new


def tagged(version: str) -> bool:
    """Whether `origin` has the tag of a release."""
    tag = f"refs/tags/v{version}"
    result = subprocess.run(  # noqa: S603  # argv is fixed; the tag is one argument
        ["git", "ls-remote", "--exit-code", "--tags", "origin", tag],  # noqa: S607  # git from PATH
        capture_output=True,
        check=False,
    )
    # 0: found, 2: not found, anything else: the query failed.
    if result.returncode not in {0, 2}:
        raise NotVersionOnlyError(
            f"could not check origin for tag v{version}: {result.stderr!r}"
        )
    return result.returncode == 0


def check_transition(old: str, new: str) -> None:
    if DEVELOPMENT.fullmatch(old) and RELEASE.fullmatch(new):
        if tagged(new):
            raise NotVersionOnlyError(f"tag v{new} is already on origin")
        return
    if released := RELEASE.fullmatch(old):
        major, minor, patch = map(int, released.groups())
        if new in {
            f"{major}.{minor}.{patch + 1}.dev0",
            f"{major}.{minor + 1}.0.dev0",
            f"{major + 1}.0.0.dev0",
        }:
            if not tagged(old):
                raise NotVersionOnlyError(f"tag v{old} is not on origin")
            return
    raise NotVersionOnlyError(
        f"{old!r} to {new!r} is neither a release nor the start of the next version"
    )


def check(args: list[str]) -> str:
    if len(args) != 2:  # noqa: PLR2004
        raise NotVersionOnlyError(
            "usage: check_version_only.py <merge-commit> <pull-request-head>"
        )
    merge, head = args
    base = base_of(merge, head)
    check_files(base, merge)
    manifest = change_of_version(MANIFEST, base, merge)
    if change_of_version(LOCKFILE, base, merge) != manifest:
        raise NotVersionOnlyError(
            f"{MANIFEST} and {LOCKFILE} do not name the same version"
        )
    old, new = manifest
    check_transition(old, new)
    return f"only the project version changes, from {old} to {new}"


def main() -> None:
    try:
        print(check(sys.argv[1:]))
    except (NotVersionOnlyError, OSError) as e:
        print(f"check_version_only: {e}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
