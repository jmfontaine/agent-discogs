"""Profile command handlers: where the collector's own profile is, a template to
start it from, and its text.

`collector_profile` does the work, without credentials, the Keychain, the cache
or a request. The commands print plain text only: the path, or the Markdown
with each line neutralized (`sanitize.line()`). No profile is an answer, not an
error: `show` exits 0 with nothing on stdout and says so on stderr, so an agent
can tell it from an empty file (nothing on either) and from a file that cannot
be read (exit 1). `_refusal()` words each `ProfileError`, which `fail()` reports
as `invalid_argument`; it names the file and never quotes it."""

from __future__ import annotations

import sys

import click

from agent_discogs import collector_profile, sanitize
from agent_discogs.client import Invocation
from agent_discogs.collector_profile import ProfileError
from agent_discogs.error_view import fail

# A tab stop of Markdown: `sanitize.line()` alone would make a tab one space,
# and a nested list item a sibling.
_TAB = 4


def _refusal(error: ProfileError) -> ValueError:
    """What the CLI says about `error`, with how to recover."""
    path, detail = error.path, error.detail
    match error.problem:
        case "exists":
            message = (
                f"{path} already exists, and profile init never overwrites it. "
                "Edit it, or move it away to start from the template."
            )
        case "incomplete":
            message = (
                f"Could not finish writing {path}: {detail}. The file may be "
                "incomplete: check it and move it away, then run agent-discogs "
                "profile init again."
            )
        case "link":
            message = (
                f"{path} is a symbolic link, which agent-discogs does not follow "
                "there. Put the file itself in its place."
            )
        case "no_location":
            message = (
                "The collector profile has no location: there is no home "
                "directory, and XDG_CONFIG_HOME is not an absolute path. Set it "
                "to one (export XDG_CONFIG_HOME=/path/to/config)."
            )
        case "not_regular":
            message = (
                f"{path} is not a regular file. Move it away, then run "
                "agent-discogs profile init."
            )
        case "not_utf8":
            message = (
                f"Cannot read {path}: {detail} is not valid UTF-8. Save the file "
                "as UTF-8 and retry."
            )
        case "unreadable":
            message = (
                f"Cannot read {path}: {detail}. Check the permissions of the file "
                "and of the directories that lead to it, then retry."
            )
        case "unwritable":
            message = (
                f"Cannot create {path}: {detail}. Check the directories that lead "
                "to it, their permissions and the free space, or set "
                "XDG_CONFIG_HOME to another absolute path."
            )
    return ValueError(message)


def _shown(text: str) -> str:
    """The Markdown as terminal text: its lines and indentation stay."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(sanitize.line(line.expandtabs(_TAB)) for line in lines)


@click.group()
def profile() -> None:
    """Find, start or print your collector profile, an optional local file.

    It is one Markdown file in your own words: formats, pressings, condition,
    budget, what to suggest. An agent reads it with 'profile show', and the
    file itself for an edit you approve. What it reads can become part of what
    it sends to its model, so keep credentials out. No other command reads it,
    and none edits it once it exists. All three work offline and without
    credentials, and the file is the same for every Discogs account."""


@profile.command("path")
@click.pass_obj
def profile_path(invocation: Invocation) -> None:
    """Print where the profile is, or would be. Creates nothing.

    $XDG_CONFIG_HOME/agent-discogs/collector.md when XDG_CONFIG_HOME is an
    absolute path, otherwise ~/.config/agent-discogs/collector.md."""
    try:
        found = collector_profile.location()
    except ProfileError as e:
        fail(invocation, _refusal(e), json_output=False)
    print(found)


@profile.command("init")
@click.pass_obj
def init_profile(invocation: Invocation) -> None:
    """Create the profile from a template of optional sections, print its path.

    It never overwrites a file, even an empty one. The template asks
    questions and states no preference: edit it in any text editor."""
    try:
        created = collector_profile.create()
    except ProfileError as e:
        fail(invocation, _refusal(e), json_output=False)
    print(created)


@profile.command("show")
@click.pass_obj
def show_profile(invocation: Invocation) -> None:
    """Print the profile, as written but for control characters.

    Without one, prints nothing on stdout and 'No collector profile.' on
    stderr, and exits 0. A file that cannot be read exits 1."""
    try:
        text = collector_profile.read()
    except ProfileError as e:
        fail(invocation, _refusal(e), json_output=False)
    if text is None:
        print("No collector profile.", file=sys.stderr)
        return
    shown = _shown(text)
    print(shown, end="" if shown.endswith("\n") or not shown else "\n")
