"""`scripts/check_version_only.py`, what decides whether a pull request gets the
short CI and no agent review: run as CI runs it, on the merge commit of a pull
request built in a temporary repository, from this project's own manifest and
lockfile."""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.conftest import GIT_ENV, run_git

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_version_only.py"


class PullRequest:
    """A branch off `main`, in a clone whose origin has the tags `just release`
    would have pushed."""

    def __init__(self, path: Path, version: str, *tags: str) -> None:
        self.path = path / "clone"
        self.origin = path / "origin"
        self.path.mkdir()
        run_git(path, "init", "--quiet", "--bare", str(self.origin))
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("remote", "add", "origin", str(self.origin))
        for name in ("pyproject.toml", "uv.lock"):
            text = (ROOT / name).read_text(encoding="utf-8")
            (self.path / name).write_text(text, encoding="utf-8")
        self.set_version(version)
        self.commit()
        for tag in tags:
            self.git("push", "--quiet", "origin", f"HEAD:refs/tags/{tag}")
        self.git("switch", "--quiet", "--create", "change")

    def git(self, *args: str) -> str:
        return run_git(self.path, *args)

    def edit(self, name: str, pattern: str, new: str) -> None:
        """Replace the first match of a file, which must change it."""
        path = self.path / name
        text = path.read_text(encoding="utf-8")
        edited = re.sub(pattern, new, text, count=1, flags=re.MULTILINE)
        assert edited != text
        path.write_text(edited, encoding="utf-8")

    def set_version(
        self, version: str, *names: str, lock_version: str | None = None
    ) -> None:
        """What `uv version` changes: the line after the project's name."""
        for name in names or ("pyproject.toml", "uv.lock"):
            path = self.path / name
            value = lock_version or version if name == "uv.lock" else version
            text, count = re.subn(
                r'(?<=^name = "agent-discogs"\nversion = ")[^"]*',
                value,
                path.read_text(encoding="utf-8"),
                flags=re.MULTILINE,
            )
            assert count == 1
            path.write_text(text, encoding="utf-8")

    def commit(self) -> None:
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "--message", "change")

    def check(self) -> subprocess.CompletedProcess[str]:
        """The script's result for the merge commit GitHub makes of `change`."""
        head = self.git("rev-parse", "change")
        tree = self.git("merge-tree", "--write-tree", "main", "change")
        merge = self.git(
            "commit-tree", tree, "-p", "main", "-p", "change", "-m", "merge"
        )
        return self.run(merge, head)

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603  # argv is fixed; nothing user-supplied
            [sys.executable, str(SCRIPT), *args],
            cwd=self.path,
            env=GIT_ENV,
            capture_output=True,
            text=True,
            check=False,
        )


def _refused(result: subprocess.CompletedProcess[str], reason: str) -> None:
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("check_version_only: ")
    assert reason in result.stderr
    assert len(result.stderr.splitlines()) == 1


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # The pull requests that released 0.12.0 and opened 0.13.0.
        ("0.12.0.dev0", "0.12.0"),
        ("0.12.0", "0.13.0.dev0"),
        # `just release-prepare X.Y.Z`, a patch release among them.
        ("0.13.0.dev0", "0.12.1"),
        ("0.13.0.dev3", "1.0.0"),
        # `just release-next patch` and `major`.
        ("0.12.0", "0.12.1.dev0"),
        ("0.12.9", "1.0.0.dev0"),
    ],
)
def test_accepts_what_the_version_recipes_change(
    tmp_path: Path, old: str, new: str
) -> None:
    # `just release` pushes the tag of a release before the next version opens.
    change = PullRequest(tmp_path, old, "v0.11.0", f"v{old}")
    change.set_version(new)
    change.commit()
    result = change.check()
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"only the project version changes, from {old} to {new}\n"
    assert result.stderr == ""


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("0.12.0.dev0", "0.12.0.dev1", "neither a release nor the start"),
        ("0.12.0", "0.12.1", "neither a release nor the start"),
        ("0.12.0", "0.14.0.dev0", "neither a release nor the start"),
        ("0.12.0", "0.12.2.dev0", "neither a release nor the start"),
        ("0.12.0", "0.13.0.dev1", "neither a release nor the start"),
        ("0.12.0", "0.12.0.dev0", "neither a release nor the start"),
        ("0.12.0.dev0", "0.12.0rc1", "neither a release nor the start"),
        ("0.12.0.dev0", "0.012.0", "neither a release nor the start"),
        ("0.12.0.dev0", "nonsense", "neither a release nor the start"),
        # Released already, and never released.
        ("0.12.0.dev0", "0.11.0", "v0.11.0 is already on origin"),
        ("0.10.0", "0.11.0.dev0", "v0.10.0 is not on origin"),
    ],
)
def test_refuses_a_transition_no_recipe_makes(
    tmp_path: Path, old: str, new: str, reason: str
) -> None:
    change = PullRequest(tmp_path, old, "v0.11.0", "v0.12.0")
    change.set_version(new)
    change.commit()
    _refused(change.check(), reason)


def _add_file(name: str) -> Callable[[PullRequest], None]:
    def _add(change: PullRequest) -> None:
        path = change.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("anything\n", encoding="utf-8")

    return _add


def _edit(name: str, pattern: str, new: str) -> Callable[[PullRequest], None]:
    return lambda change: change.edit(name, pattern, new)


@pytest.mark.parametrize(
    ("extra", "reason"),
    # The files are the project's own, so no pattern here depends on a dependency's
    # version, the words of a comment or what follows the version in the lockfile.
    [
        (_edit("pyproject.toml", '"click[^"]*"', '"click>=0"'), "pyproject.toml"),
        (
            _edit("pyproject.toml", r"^dependencies = \[", r'\g<0>"attrs", '),
            "pyproject.toml",
        ),
        (_edit("pyproject.toml", '"uv-build[^"]*"', '"uv-build>=0"'), "pyproject.toml"),
        (
            _edit("pyproject.toml", '"agent_discogs[^"]*:main"', '"evil:main"'),
            "pyproject",
        ),
        # Not part of the parsed document: in a line of its own, and in one there is.
        (_edit("pyproject.toml", r"\Z", "# A comment.\n"), "pyproject.toml"),
        (
            _edit("pyproject.toml", '^name = "agent-discogs"$', r"\g<0> # A comment."),
            "pyproject.toml",
        ),
        (_edit("uv.lock", "sha256:[0-9a-f]+", "sha256:0"), "uv.lock"),
        # Whatever line follows the project's version.
        (
            _edit("uv.lock", r'(^name = "agent-discogs"\nversion = .*\n).*\n', r"\1"),
            "uv.lock",
        ),
        (_add_file("scripts/check_version_only.py"), "a file other than"),
        (_add_file(".github/workflows/ci.yml"), "a file other than"),
        (_add_file("src/agent_discogs/new\nfile.py"), "a file other than"),
        (lambda change: (change.path / "uv.lock").chmod(0o755), "uv.lock"),
        (lambda change: (change.path / "uv.lock").unlink(), "uv.lock"),
    ],
    ids=[
        "dependency-range",
        "new-dependency",
        "build-setting",
        "entry-point",
        "comment-line",
        "comment-in-a-line",
        "lockfile-hash",
        "lockfile-line-removed",
        "script",
        "workflow",
        "third-file",
        "file-mode",
        "file-removed",
    ],
)
def test_refuses_anything_beside_the_version(
    tmp_path: Path, extra: Callable[[PullRequest], None], reason: str
) -> None:
    change = PullRequest(tmp_path, "0.12.0.dev0")
    change.set_version("0.12.0")
    extra(change)
    change.commit()
    _refused(change.check(), reason)


@pytest.mark.parametrize("name", ["pyproject.toml", "uv.lock"])
def test_refuses_a_change_to_one_file_alone(tmp_path: Path, name: str) -> None:
    change = PullRequest(tmp_path, "0.12.0.dev0")
    change.set_version("0.12.0", name)
    change.commit()
    _refused(change.check(), "does not change both")


def test_refuses_versions_that_differ(tmp_path: Path) -> None:
    change = PullRequest(tmp_path, "0.12.0.dev0")
    change.set_version("0.12.0", lock_version="0.12.1")
    change.commit()
    _refused(change.check(), "do not name the same version")


def test_refuses_the_version_of_another_package(tmp_path: Path) -> None:
    """The one line that changes has the right text, in the wrong package."""
    change = PullRequest(tmp_path, "0.12.0.dev0")
    other = '[[package]]\nname = "other"\nversion = "0.12.0.dev0"\n\n'
    change.git("switch", "--quiet", "main")
    change.edit("uv.lock", r"^\[\[package\]\]\n", rf"{other}\g<0>")
    change.commit()
    change.git("switch", "--quiet", "--force-create", "change")
    change.set_version("0.12.0", "pyproject.toml")
    change.edit("uv.lock", r'^version = "0\.12\.0\.dev0"', 'version = "0.12.0"')
    change.commit()
    _refused(change.check(), "uv.lock")


def test_refuses_an_unreadable_file(tmp_path: Path) -> None:
    change = PullRequest(tmp_path, "0.12.0.dev0")
    change.set_version("0.12.0")
    (change.path / "uv.lock").write_bytes(b"\xff not TOML")
    change.commit()
    _refused(change.check(), "uv.lock")


def test_a_pull_request_that_changes_nothing_is_refused(tmp_path: Path) -> None:
    change = PullRequest(tmp_path, "0.12.0.dev0")
    change.commit()
    _refused(change.check(), "does not change both")


def test_each_new_head_is_judged_again(tmp_path: Path) -> None:
    """The whole change counts, not the last commit, in both directions."""
    change = PullRequest(tmp_path, "0.12.0.dev0")
    change.set_version("0.12.0")
    change.commit()
    assert change.check().returncode == 0

    _add_file("README.md")(change)
    change.commit()
    _refused(change.check(), "a file other than")

    (change.path / "README.md").unlink()
    change.commit()
    assert change.check().returncode == 0

    _add_file("README.md")(change)
    change.commit()
    change.set_version("0.12.1")
    change.commit()
    _refused(change.check(), "a file other than")


def test_what_main_gained_since_does_not_count(tmp_path: Path) -> None:
    change = PullRequest(tmp_path, "0.12.0.dev0")
    change.set_version("0.12.0")
    change.commit()
    change.git("switch", "--quiet", "main")
    _add_file("README.md")(change)
    change.commit()
    assert change.check().returncode == 0


class TestUnavailable:
    """What cannot be read is refused, never assumed."""

    @pytest.fixture
    def change(self, tmp_path: Path) -> PullRequest:
        change = PullRequest(tmp_path, "0.12.0.dev0")
        change.set_version("0.12.0")
        change.commit()
        return change

    def test_an_unknown_commit(self, change: PullRequest) -> None:
        _refused(change.run("0" * 40, "0" * 40), "git rev-list failed")

    def test_a_commit_that_is_no_merge(self, change: PullRequest) -> None:
        head = change.git("rev-parse", "change")
        _refused(change.run(head, head), "is not the merge of")

    def test_the_merge_of_an_earlier_head(self, change: PullRequest) -> None:
        old = change.git("rev-parse", "change")
        change.git("switch", "--quiet", "--detach", "main")
        change.git("merge", "--quiet", "--no-ff", "--message", "merge", "change")
        merge = change.git("rev-parse", "HEAD")
        assert change.run(merge, old).returncode == 0
        change.git("switch", "--quiet", "change")
        _add_file("README.md")(change)
        change.commit()
        head = change.git("rev-parse", "change")
        _refused(change.run(merge, head), "is not the merge of")

    def test_the_tags_of_origin(self, change: PullRequest) -> None:
        change.git("remote", "set-url", "origin", str(change.path / "nowhere"))
        _refused(change.check(), "could not check origin for tag v0.12.0")

    def test_no_git(self, change: PullRequest, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(GIT_ENV, "PATH", str(change.path))
        _refused(change.run("HEAD", "HEAD"), "git")

    def test_missing_arguments(self, change: PullRequest) -> None:
        _refused(change.run("HEAD"), "usage: ")
