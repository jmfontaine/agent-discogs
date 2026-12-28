"""`get_guide`: the guides, for an agent that calls tools and has no shell.

`guides/` is laid out as the CLI's guides are, and read by the same reader
(`agent_discogs.guides`), which looks a name up and joins none to a path. Its files
hold what is particular to this server. The advice that does not depend on the
interface is not copied there. A line such as

    <!-- shared: pressings/pressings-guide#Matching a Copy to an Edition -->

stands for that section of that reference of the CLI (`<guide>`, `<guide>/<reference>`,
or either with `#<heading>`), its subsections included. `wording.txt` says how its
commands and flags are written here. `tests/test_mcp_guidance.py` fails on a spelling
of the CLI that is left, and on wording that nothing uses any more."""

from __future__ import annotations

import functools
import re
from importlib.resources import files
from typing import TYPE_CHECKING, Self

from pydantic import Field, model_validator

from agent_discogs import guides
from agent_discogs.mcp_server.contract import Document

if TYPE_CHECKING:
    from importlib.abc import Traversable

NAME = "get_guide"
TITLE = "Read a research guide"
DESCRIPTION = (
    "Read the guides that come with this server: how to research a question with these "
    "tools, what an answer proves, and what to warn the user about. Without arguments "
    "it lists the guides and their references, each with what it is for. With `guide` "
    "it gives that guide, and with `reference` too, that reference alone: load one "
    "when the question needs it, and reuse it. It reads files of the installed "
    "version only: it needs no credentials and sends nothing."
)

ROOT: Traversable = files("agent_discogs") / "mcp_server" / "guides"

_FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n+", re.DOTALL)
_SHARED = re.compile(
    r"^<!-- shared: ([\w-]+)(?:/([\w-]+))?(?:#(.+))? -->$", re.MULTILINE
)
_HEADING = re.compile(r"(#+) (.+)")
# Of the CLI's recipes: here each tool states its cost, and each answer has its own.
_COSTS = re.compile(r"^(?:Cost|Would need): .*(?:\n+|\Z)", re.MULTILINE)
_LOAD = re.compile(r"`agent-discogs skills get ([\w-]+)(?: --ref ([\w-]+))?`")
_LINK = re.compile(r"\[([^\]]+)\]\((?!https?:)(?:[^)#]*?([\w-]+)\.md)?(?:#[^)]*)?\)")


class Arguments(Document):
    guide: str | None = Field(
        None,
        description="The name of a guide, such as `core`. Left out: the list of the "
        "guides and their references.",
    )
    reference: str | None = Field(
        None,
        description="The name of a reference of that guide, as the list gives it, to "
        "read in place of the guide. Needs `guide`.",
    )

    @model_validator(mode="after")
    def _needs_its_guide(self) -> Self:
        if self.reference is not None and self.guide is None:
            msg = "reference: it is one of a guide's, so it needs `guide` too"
            raise ValueError(msg)
        return self


def read(arguments: Arguments) -> str:
    """What `arguments` ask for, as Markdown. A name that is not in the list raises
    `UnknownGuideError`."""
    if arguments.guide is None:
        return _index()
    name, reference = arguments.guide, arguments.reference
    if reference is not None:
        return _compose(guides.read_reference(name, reference, ROOT))
    text = _compose(guides.read_guide(name, root=ROOT))
    listed = _references(name)
    if not listed:
        return text
    return "\n".join([text, "## References of This Guide", "", *listed, ""])


def _index() -> str:
    """Every guide and reference, with what it is for."""
    found = guides.list_guides(ROOT)
    lines = [
        (
            f"The guides of agent-discogs {found[0].version}. {_call('core')} reads a "
            "guide."
        ),
        "",
    ]
    for guide in found:
        lines.append(f"- `{guide.name}`: {guide.description}")
        lines += [f"  {line}" for line in _references(guide.name)]
    return "\n".join([*lines, ""])


def _references(name: str) -> list[str]:
    return [
        f"- {_call(name, reference)}: "
        + guides.description(guides.read_reference(name, reference, ROOT))
        for reference in guides.reference_names(name, ROOT)
    ]


def _call(guide: str, reference: str | None = None) -> str:
    """The call that reads a guide, written as every example in them is."""
    named = f', "reference": "{reference}"' if reference else ""
    return f'`{NAME} {{"guide": "{guide}"{named}}}`'


def _compose(text: str) -> str:
    """A file of `guides/` as the agent reads it: without its front matter, and with
    what it shares with the CLI in place."""
    return _SHARED.sub(
        lambda found: shared(found[1], found[2], found[3]), _FRONT_MATTER.sub("", text)
    )


def shared(name: str, reference: str | None, heading: str | None) -> str:
    """Advice of the CLI's guides, worded for this server."""
    text = (
        guides.read_guide(name)
        if reference is None
        else guides.read_reference(name, reference)
    )
    if heading is not None:
        text = _section(text, heading)
    spelling, wording = _wording()
    text = spelling.sub(lambda found: wording[found[0]], _COSTS.sub("", text))
    text = _LOAD.sub(lambda found: _call(found[1], found[2]), text)
    # A link inside a guide leads nowhere from an answer: its reference has a name.
    return _LINK.sub(
        lambda found: found[1] + (f" (reference `{found[2]}`)" if found[2] else ""),
        text,
    ).strip("\n")


def _section(text: str, heading: str) -> str:
    """The section under `heading`, up to the next one of its level or above. A `#` in
    a block of code starts no heading."""
    kept: list[str] = []
    level = 0
    fenced = False
    for line in text.splitlines():
        fenced ^= line.startswith("```")
        found = None if fenced else _HEADING.fullmatch(line)
        if found is not None:
            depth = len(found[1])
            if level and depth <= level:
                break
            if found[2] == heading:
                level = depth
        if level:
            kept.append(line)
    if not kept:
        msg = f"no section {heading!r} to share"
        raise LookupError(msg)
    return "\n".join(kept)


@functools.cache
def _wording() -> tuple[re.Pattern[str], dict[str, str]]:
    """`wording.txt`: each spelling of the CLI and the one used here, and a pattern
    that finds them, the longest first."""
    text = (ROOT / "wording.txt").read_text(encoding="utf-8")
    pairs: dict[str, str] = {}
    for entry in re.findall(r"(?:^-.*\n)+(?:^\+.*\n)+", text, re.MULTILINE):
        lines = entry.splitlines()
        old, new = (
            "\n".join(line[2:] for line in lines if line[0] == sign) for sign in "-+"
        )
        pairs[old] = new
    longest = sorted(pairs, key=len, reverse=True)
    return re.compile("|".join(map(re.escape, longest))), pairs
