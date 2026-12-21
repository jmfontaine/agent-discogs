"""`scripts/check_release.py`, the publish workflow's last check before an
upload: run as the workflow runs it, against a wheel built here and a git
repository whose `origin/main` holds one commit and leaves out another."""

from __future__ import annotations

import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_release.py"

# A throwaway repository: none of the developer's git configuration (signing,
# hooks, templates) or GIT_* variables (GIT_DIR would point every command at
# another repository) apply, and the identity is fixed.
_GIT_ENV = {
    **{
        name: value for name, value in os.environ.items() if not name.startswith("GIT_")
    },
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(  # noqa: S603  # argv is fixed; nothing user-supplied
        ["git", *args],  # noqa: S607  # git from PATH, as the script runs it
        cwd=repo,
        env=_GIT_ENV,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> dict[str, str]:
    """A repository whose `origin/main` holds `main` but not `outside`, which
    branches off it, as a tag pushed on another branch would. A tag named
    `origin/main` points at `outside`: git resolves a bare `origin/main` to it,
    so only the remote-tracking branch's full name finds the real main."""
    _git(tmp_path, "init", "--quiet")
    tree = _git(tmp_path, "write-tree")
    main = _git(tmp_path, "commit-tree", tree, "-m", "on main")
    outside = _git(tmp_path, "commit-tree", tree, "-p", main, "-m", "outside main")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", main)
    _git(tmp_path, "update-ref", "refs/tags/origin/main", outside)
    return {"main": main, "outside": outside, "unknown": "0" * 40}


def _run(
    path: Path, version: str, tag: str, commit: str
) -> subprocess.CompletedProcess[str]:
    dist = path / "dist"
    dist.mkdir()
    with zipfile.ZipFile(
        dist / f"agent_discogs-{version}-py3-none-any.whl", "w"
    ) as wheel:
        wheel.writestr(
            f"agent_discogs-{version}.dist-info/METADATA",
            f"Metadata-Version: 2.4\nName: agent-discogs\nVersion: {version}\n",
        )
    return subprocess.run(  # noqa: S603  # argv is fixed; nothing user-supplied
        [sys.executable, str(SCRIPT), str(dist), tag, commit],
        cwd=path,
        env=_GIT_ENV,
        capture_output=True,
        text=True,
        check=False,
    )


def test_accepts_a_release_tagged_on_main(tmp_path: Path, repo: dict[str, str]) -> None:
    result = _run(tmp_path, "0.7.0", "v0.7.0", repo["main"])
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


@pytest.mark.parametrize(
    ("version", "tag", "commit", "message"),
    [
        (
            "0.7.0.dev0",
            "v0.7.0.dev0",
            "main",
            "built version 0.7.0.dev0 is not a release version (X.Y.Z)",
        ),
        ("0.7.0", "v9.9.9", "main", "tag v9.9.9 does not name the built version 0.7.0"),
        ("0.7.0", "0.7.0", "main", "tag 0.7.0 does not name the built version 0.7.0"),
        ("0.7.0", "v0.7.0", "outside", "is not on origin/main"),
        ("0.7.0", "v0.7.0", "unknown", "could not check whether"),
    ],
    ids=["dev-version", "other-version", "no-v", "outside-main", "unknown-commit"],
)
def test_refuses_and_names_the_failed_check(
    tmp_path: Path,
    repo: dict[str, str],
    version: str,
    tag: str,
    commit: str,
    message: str,
) -> None:
    result = _run(tmp_path, version, tag, repo[commit])
    assert result.returncode == 1
    assert message in result.stderr
    assert result.stdout == ""


def test_reports_every_failed_check(tmp_path: Path, repo: dict[str, str]) -> None:
    result = _run(tmp_path, "1.0.0rc1", "v2.0.0", repo["outside"])
    assert result.returncode == 1
    assert len(result.stderr.splitlines()) == 3
