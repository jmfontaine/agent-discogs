"""The guide trees a trial compares.

A tree is what teaches an agent the CLI: the discovery stub and the bundled
skills. A run gets one, copied into its own directory, and `program` serves it
in place of the installed package's: every way to a guide (the stub, the
preloaded guide, `skills get` with or without `--full` or `--ref`, `skills
path`) leads there. The CLI is the same for each tree and has no option or
variable for this.
"""

from __future__ import annotations

import hashlib
import io
import re
import subprocess
import tarfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

REPOSITORY = Path(__file__).parent.parent
_SKILLS = Path("src/agent_discogs/skills")
_STUB = Path("skills/agent-discogs/SKILL.md")
# The line numbers `grep -n`, `cat -n` and `nl` add.
_NUMBERED = re.compile(r"^ *\d+[:\t]", re.MULTILINE)
_LINE = 40  # characters: a shorter line can be in anything


class GuidesError(RuntimeError):
    """A tree that cannot be read, or that teaches another set of skills."""


@dataclass(frozen=True)
class Guides:
    """The guides below `root`, laid out as in this repository. `source` is
    where they come from, for the report."""

    root: Path
    source: str

    @property
    def skills(self) -> Path:
        return self.root / _SKILLS

    @property
    def stub(self) -> Path:
        return self.root / _STUB

    def names(self) -> set[str]:
        return {path.parent.name for path in self.skills.glob("*/SKILL.md")}

    def files(self) -> dict[str, Path]:
        """Each guide by the name a report gives it: `stub`, `core`,
        `core/many-refs`."""
        found = {"stub": self.stub}
        for path in sorted(self.skills.rglob("*.md")):
            skill, *rest = path.relative_to(self.skills).with_suffix("").parts
            found["/".join([skill, *rest[1:]])] = path
        return found

    def sha256(self) -> str:
        return digest(self.root, [self.stub, *self.skills.rglob("*.md")])


CHECKOUT = Guides(REPOSITORY, "working tree")


def described(stub: Path) -> tuple[str, str]:
    """The name and the description a harness reads in the stub's header."""
    text = stub.read_text(encoding="utf-8")
    name = re.search(r"^name: (.+)$", text, re.MULTILINE)
    folded = re.search(r"^description: >\n((?:  .*\n)+)", text, re.MULTILINE)
    found = [" ".join(match[1].split()) if match else "" for match in (name, folded)]
    if not all(found):
        raise GuidesError(f"{stub.name} has no name or no folded description")
    return found[0], found[1]


def digest(root: Path, paths: Iterable[Path]) -> str:
    found = hashlib.sha256()
    for path in sorted(paths):
        found.update(str(path.relative_to(root)).encode())
        found.update(path.read_bytes())
    return found.hexdigest()


def pin(source: str, directory: Path) -> Guides:
    """The guides of `source`, copied below `directory`: a directory laid out
    as this repository, or a Git revision of it. They must teach the skills of
    this checkout, or its CLI is not the one they describe."""
    given = Path(source)
    if (given / _SKILLS).is_dir():
        guides = _copied(Guides(given, f"directory {given.resolve().name}"), directory)
    else:
        guides = _archived(source, directory)
    if not guides.stub.is_file() or guides.names() != CHECKOUT.names():
        found = ", ".join(sorted(guides.names())) or "none"
        raise GuidesError(f"{source}: not the skills of this checkout's CLI: {found}")
    described(guides.stub)
    return guides


def _copied(given: Guides, directory: Path) -> Guides:
    for path in (p for p in given.files().values() if p.is_file()):
        target = directory / path.relative_to(given.root)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
    return Guides(directory, given.source)


def _archived(revision: str, directory: Path) -> Guides:
    commit = _git("rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")
    name = commit.decode().strip()
    archive = _git("archive", name, "--", str(_SKILLS), str(_STUB))
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        files.extractall(directory, filter="data")
    return Guides(directory, f"commit {name}")


def _git(*arguments: str) -> bytes:
    # Git, on arguments built here, no shell.
    result = subprocess.run(  # noqa: S603
        ["git", *arguments],  # noqa: S607
        cwd=REPOSITORY,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        message = result.stderr.decode(errors="replace").strip()
        raise GuidesError(f"git {' '.join(arguments[:-1])}: {message or 'not found'}")
    return result.stdout


class Reader:
    """Says which guides are in what a command printed, however it read them:
    those with a whole long line there that no other guide has."""

    def __init__(self, guides: Guides) -> None:
        owners: dict[str, set[str]] = {}
        for name, path in guides.files().items():
            for line in path.read_text(encoding="utf-8").splitlines():
                if len(line) >= _LINE:
                    owners.setdefault(line, set()).add(name)
        self._owner = {line: min(o) for line, o in owners.items() if len(o) == 1}

    def read(self, printed: bytes) -> set[str]:
        text = _NUMBERED.sub("", printed.decode(errors="replace"))
        lines = text.splitlines()
        return {self._owner[line] for line in lines if line in self._owner}
