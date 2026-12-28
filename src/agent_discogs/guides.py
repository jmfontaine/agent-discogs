"""The agent guides bundled with the package, read from the installed files.

Every directory of `ROOT` holding a `SKILL.md` is a guide, with optional
`references/*.md`. A name is only ever looked up among the guides, or among a
guide's own references, never joined to a path. All of it ships in the wheel,
and describes the version it ships with. Nothing here needs credentials.

`ROOT` holds the guides of the CLI. A caller with guides of its own, laid out the
same way, passes their `root`: the MCP server does."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import version
from importlib.resources import files
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from importlib.abc import Traversable

# The evaluation (`evals/program.py`) points this at the guides of a run.
ROOT: Traversable = files("agent_discogs") / "skills"


class UnknownGuideError(ValueError):
    """No guide is called `name` or, when `reference` is not None, the guide has
    no such reference. `available` holds the names there are."""

    def __init__(
        self, name: str, available: tuple[str, ...], reference: str | None = None
    ) -> None:
        what = f"guide {name!r}"
        if reference is not None:
            what = f"reference {reference!r} in {what}"
        super().__init__(f"unknown {what}: use {', '.join(available)}")
        self.name = name
        self.reference = reference
        self.available = available


@dataclass(frozen=True)
class Guide:
    """One guide: its name, the description in its front matter ('' without
    one), and the installed version it describes."""

    name: str
    description: str
    version: str


def _directories(root: Traversable | None) -> dict[str, Traversable]:
    return {
        entry.name: entry
        for entry in sorted((root or ROOT).iterdir(), key=lambda e: e.name)
        if entry.is_dir() and (entry / "SKILL.md").is_file()
    }


def _references(directory: Traversable) -> dict[str, Traversable]:
    """The guide's `references/*.md`, by name without the extension."""
    refs = directory / "references"
    if not refs.is_dir():
        return {}
    return {
        ref.name.removesuffix(".md"): ref
        for ref in sorted(refs.iterdir(), key=lambda e: e.name)
        if ref.name.endswith(".md")
    }


def _pick(
    entries: Mapping[str, Traversable], name: str, reference: str | None = None
) -> Traversable:
    """The guide called `name`, or its `reference`, among `entries`."""
    found = entries.get(name if reference is None else reference)
    if found is None:
        raise UnknownGuideError(name, tuple(entries), reference)
    return found


def description(text: str) -> str:
    """The `description:` line of a guide's front matter, or ''."""
    for line in text.splitlines():
        if line.startswith("description:"):
            return line.removeprefix("description:").strip()
    return ""


def list_guides(root: Traversable | None = None) -> list[Guide]:
    """Every guide, by name."""
    installed = version("agent-discogs")
    return [
        Guide(name, description(_read(directory / "SKILL.md")), installed)
        for name, directory in _directories(root).items()
    ]


def guide_names() -> list[str]:
    return list(_directories(None))


def reference_names(name: str, root: Traversable | None = None) -> list[str]:
    """The references of the guide `name`, in the order `full` appends them."""
    return list(_references(guide_path(name, root)))


def guide_path(name: str, root: Traversable | None = None) -> Traversable:
    """The directory of the guide `name`."""
    return _pick(_directories(root), name)


def read_guide(
    name: str, *, full: bool = False, root: Traversable | None = None
) -> str:
    """The guide `name`; `full` appends every reference, each after a comment
    that names its file."""
    directory = guide_path(name, root)
    parts = [_read(directory / "SKILL.md")]
    if full:
        parts.extend(
            f"\n\n---\n\n<!-- references/{ref.name} -->\n\n{_read(ref)}"
            for ref in _references(directory).values()
        )
    return "".join(parts)


def read_reference(name: str, reference: str, root: Traversable | None = None) -> str:
    """One reference of the guide `name`, by its file's name without `.md`."""
    return _read(_pick(_references(guide_path(name, root)), name, reference))


def _read(file: Traversable) -> str:
    return file.read_text(encoding="utf-8")
