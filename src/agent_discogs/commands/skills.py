"""Skills command — serve the bundled agent guide from the installed package.

Every directory of `src/agent_discogs/skills/` holding a `SKILL.md` is a
skill, with optional `references/*.md`: `--full` appends them all, `--ref NAME`
prints one alone, for an agent that cannot read the files `skills path` points
at. A name is only ever looked up among the skill's own references
(`_references()`), never joined to a path. All of it ships in the wheel.
`skills list` pads the names to the longest; `skills list
--json` prints `[{"name", "description", "version"}]` through
`json_output.dump()`, its `--json` uncolored by `off_for_json` like every
other."""

from __future__ import annotations

import sys
from importlib.metadata import version
from importlib.resources import files
from typing import TYPE_CHECKING

import click

from agent_discogs.json_output import dump
from agent_discogs.style import off_for_json

if TYPE_CHECKING:
    from importlib.abc import Traversable

_SKILLS_ROOT = files("agent_discogs") / "skills"


def _skill_dirs() -> dict[str, Traversable]:
    return {
        entry.name: entry
        for entry in sorted(_SKILLS_ROOT.iterdir(), key=lambda e: e.name)
        if entry.is_dir() and (entry / "SKILL.md").is_file()
    }


def _description(skill_md: str) -> str:
    """The `description:` line of the skill's front-matter, or ''."""
    for line in skill_md.splitlines():
        if line.startswith("description:"):
            return line.removeprefix("description:").strip()
    return ""


def _references(skill_dir: Traversable) -> dict[str, Traversable]:
    """The skill's `references/*.md`, by name without the extension."""
    refs = skill_dir / "references"
    if not refs.is_dir():
        return {}
    return {
        ref.name.removesuffix(".md"): ref
        for ref in sorted(refs.iterdir(), key=lambda e: e.name)
        if ref.name.endswith(".md")
    }


def _render(skill_dir: Traversable, *, full: bool) -> str:
    text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    if not full:
        return text
    parts = [text]
    parts.extend(
        f"\n\n---\n\n<!-- references/{ref.name} -->\n\n"
        + ref.read_text(encoding="utf-8")
        for ref in _references(skill_dir).values()
    )
    return "".join(parts)


def _pick(entries: dict[str, Traversable], name: str, what: str) -> Traversable:
    """The entry called `name`, or exit 1 with the names there are."""
    if name not in entries:
        print(f"✗ Unknown {what}. Available: {', '.join(entries)}", file=sys.stderr)
        sys.exit(1)
    return entries[name]


def _lookup(name: str) -> Traversable:
    return _pick(_skill_dirs(), name, f"skill '{name}'")


def _complete_name(
    _ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    return [name for name in _skill_dirs() if name.startswith(incomplete)]


def _complete_ref(
    ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    # The name is in ctx.args after `--ref `, in ctx.params after `--ref=`, as in
    # `get`'s `_complete_sort()`.
    name = ctx.params.get("name") or next(iter(ctx.args), "")
    skill_dir = _skill_dirs().get(name)
    refs = _references(skill_dir) if skill_dir else {}
    return [ref for ref in refs if ref.startswith(incomplete)]


@click.group(invoke_without_command=True)
@click.pass_context
def skills(ctx: click.Context) -> None:
    """List or print bundled agent skills (usage guides matching this version)."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(list_skills)


@skills.command("list")
@click.option(
    "--json", "json_output", is_flag=True, callback=off_for_json, help="Output as JSON."
)
def list_skills(json_output: bool) -> None:
    """List available skills, tagged with the installed version they describe."""
    installed = version("agent-discogs")
    dirs = _skill_dirs()
    descriptions = {
        name: _description((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
        for name, skill_dir in dirs.items()
    }
    if json_output:
        dump(
            [
                {"name": name, "description": desc, "version": installed}
                for name, desc in descriptions.items()
            ]
        )
        return
    width = max(map(len, dirs), default=0)
    for name, desc in descriptions.items():
        print(f"{name:<{width}} {desc} (agent-discogs {installed})")


@skills.command("get")
@click.argument("name", shell_complete=_complete_name)
@click.option(
    "--full", is_flag=True, default=False, help="Append the skill's references/*.md"
)
@click.option(
    "--ref",
    metavar="NAME",
    shell_complete=_complete_ref,
    help="Print only this reference of the skill: its file's name, without .md. "
    "Not with --full",
)
def get_skill(name: str, full: bool, ref: str | None) -> None:
    """Print a skill's guide, or one of its references.

    \b
    agent-discogs skills get core                   the guide
    agent-discogs skills get core --ref many-refs   one reference
    agent-discogs skills get core --full            the guide and all of them

    A name the skill does not have exits 1 and lists the ones it has.
    """
    if ref is not None and full:
        msg = "--full already prints every reference; drop it or --ref."
        raise click.UsageError(msg)
    skill_dir = _lookup(name)
    if ref is None:
        print(_render(skill_dir, full=full), end="")
        return
    what = f"reference '{ref}' in skill '{name}'"
    print(_pick(_references(skill_dir), ref, what).read_text(encoding="utf-8"), end="")


@skills.command("path")
@click.argument("name", required=False, shell_complete=_complete_name)
def skill_path(name: str | None) -> None:
    """Print the directory holding bundled skills, or one skill."""
    print(_SKILLS_ROOT if name is None else _lookup(name))
