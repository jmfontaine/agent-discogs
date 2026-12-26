"""Skills command: print the bundled agent guides (`guides`).

`--full` appends every reference of a guide, `--ref NAME` prints one alone, for
an agent that cannot read the files `skills path` points at. `skills list` pads
the names to the longest; `skills list --json` prints `[{"name", "description",
"version"}]` through `json_output.dump()`, its `--json` uncolored by
`off_for_json` like every other."""

from __future__ import annotations

import dataclasses
import sys
from typing import NoReturn

import click

from agent_discogs import guides
from agent_discogs.json_output import dump
from agent_discogs.style import off_for_json


def _unknown(error: guides.UnknownGuideError) -> NoReturn:
    """Exit 1 with the names there are."""
    what = f"skill '{error.name}'"
    if error.reference is not None:
        what = f"reference '{error.reference}' in {what}"
    print(f"✗ Unknown {what}. Available: {', '.join(error.available)}", file=sys.stderr)
    sys.exit(1)


def _complete_name(
    _ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    return [name for name in guides.guide_names() if name.startswith(incomplete)]


def _complete_ref(
    ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    # The name is in ctx.args after `--ref `, in ctx.params after `--ref=`, as in
    # `get`'s `_complete_sort()`.
    name = ctx.params.get("name") or next(iter(ctx.args), "")
    try:
        refs = guides.reference_names(name)
    except guides.UnknownGuideError:
        return []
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
    found = guides.list_guides()
    if json_output:
        dump([dataclasses.asdict(guide) for guide in found])
        return
    width = max((len(guide.name) for guide in found), default=0)
    for guide in found:
        print(
            f"{guide.name:<{width}} {guide.description} (agent-discogs {guide.version})"
        )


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
    try:
        text = (
            guides.read_guide(name, full=full)
            if ref is None
            else guides.read_reference(name, ref)
        )
    except guides.UnknownGuideError as error:
        _unknown(error)
    print(text, end="")


@skills.command("path")
@click.argument("name", required=False, shell_complete=_complete_name)
def skill_path(name: str | None) -> None:
    """Print the directory holding bundled skills, or one skill."""
    try:
        path = guides.ROOT if name is None else guides.guide_path(name)
    except guides.UnknownGuideError as error:
        _unknown(error)
    print(path)
