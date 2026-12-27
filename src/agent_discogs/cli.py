"""The command group: aliases, the global flags, the index `--help` prints and
the commands registered on it. `main()` is the entry point of the console script
and of `python -m agent_discogs`."""

from __future__ import annotations

import functools
import re
import sys
from typing import Any, NamedTuple

import click

from agent_discogs import style
from agent_discogs.client import CacheScope, Invocation
from agent_discogs.commands.auth import auth
from agent_discogs.commands.backup import backup
from agent_discogs.commands.cache import cache
from agent_discogs.commands.completion import completion
from agent_discogs.commands.get import (
    REFLESS_NOUNS,
    USERNAME_NOUNS,
    get,
    price,
    tracks,
)
from agent_discogs.commands.mcp import mcp
from agent_discogs.commands.profile import profile
from agent_discogs.commands.search import search
from agent_discogs.commands.skills import skills
from agent_discogs.commands.status import status
from agent_discogs.error_view import format_error
from agent_discogs.errors import classify
from agent_discogs.json_output import dumps
from agent_discogs.trace import Trace
from agent_discogs.trace_view import Report

ALIASES: dict[str, str] = {
    "find": "search",
    "query": "search",
    "fetch": "get",
    "show": "get",
}


_HELP_TEXT = """\
agent-discogs - token-efficient Discogs CLI for AI agents

Usage: agent-discogs [global options] <command> [args] [options]

This is an index. A command's flags: agent-discogs <command> --help, or for one
noun: agent-discogs get <noun> --help. How to use them (output, costs, errors,
recipes): agent-discogs skills get core, the guide for agents, then collection,
marketplace, pressings or tracks (a guide to track research, not the command
below) as the task needs, and review once the user wants a session reviewed.

Commands:
  search [type] <query>       Search the database (aliases: find, query);
                              type: artist, label, master or release
  get <noun> <ref>...         Get details, any number of refs in sequence
                              (aliases: fetch, show)
  tracks <ref>...             Shortcut: get tracklist <ref>...
  price <ref>...              Shortcut: get price <ref>...
  cache clear [--json]        Clear the HTTP cache
  skills [list|get|path]      Print the bundled agent guides
  status                      Show version, auth mode and cache location
  auth whoami [--json]        Show the username behind the credentials in use
                              (read-only)
  auth login|logout           Store or remove a Discogs token in the macOS
                              Keychain (for a person at a terminal)
  profile path|init|show      Locate, start or print the collector profile: an
                              optional local file of the user's preferences
  backup all --output DIR     Save your own collection, wantlist and lists to
                              new local JSON files; or one of: collection,
                              wantlist, lists, list <id>...
  mcp serve                   Serve Discogs to the MCP client that starts it;
                              needs the extra: agent-discogs[mcp]
  completion bash|zsh|fish    Print the Tab-completion script for a shell

Get Nouns:
  Database: artist, credits, identifiers (ids), label, master, price,
  release, releases, stats, tracklist, versions; list (a list's number).
  Your account: owned; collection, lists and wantlist (no ref).
  Marketplace: inventory (a seller's username in place of a ref).

Refs:
  Search results carry typed refs: @a3857 (artist), @r847868 (release), @m3719
  (master), @l647 (label). Pass them to get; tracks and price take release
  refs. A search result with no ref shows 'id N [type]'.

Global options (before the command):
  --cached         Serve only from the cache (a miss: cache_miss);
                   auth login and backup, which must reach Discogs, refuse it
  --fresh          Bypass the cache for this command, after a known change
  --max-age AGE    Reuse only responses cached at most this long ago (30s, 10m,
                   1h), and fetch and cache the rest: 10m suits prices, while
                   catalogue data needs no limit
  --wait           After a 429, or once no request is left this minute, wait up
                   to 60s before the next one; retries nothing, and covers this
                   command only
  --debug          Request trace and timings on stderr
  --budget-json    Last on stderr, the budget as JSON: 'api-budget: {...}'
  --color WHEN     auto (default), always or never
  --version        Show version and exit
  --help           Show this message and exit

Common options (after the command; <command> --help lists them all):
  --json           JSON projection of the text view; --json --full: the record
  --jsonl          get, tracks, price: one JSON line per ref, as each ends
  --resume FILE    With --jsonl: keep the run, for the same command to finish
  --limit N        Results per page, 1-100
  --page N         A server-side page, from 1 (a client-side scan: --after)
  --after CURSOR   Continue a client-side scan, as its list says
  --max-requests N Cap the HTTP sends of the whole command, all refs together;
                   without refs, of a client-side scan

Environment:
  DISCOGS_TOKEN        Personal access token (60 requests/min). Otherwise
                       DISCOGS_CONSUMER_KEY and DISCOGS_CONSUMER_SECRET, plus
                       DISCOGS_ACCESS_TOKEN and DISCOGS_ACCESS_TOKEN_SECRET for
                       OAuth, or a token stored by 'auth login'. 'status'
                       shows the mode in use
  AGENT_DISCOGS_DEBUG  1: same as --debug (no panel for mcp serve)
  NO_COLOR             Non-empty: no color under --color auto
  XDG_CACHE_HOME       Cache under $XDG_CACHE_HOME/agent-discogs when it is an
                       absolute path; otherwise ~/.cache/agent-discogs
  XDG_CONFIG_HOME      Same rule for the collector profile, in ~/.config

Output:
  A paged text list with more rows says how to read on: a 'Next page:' or
  'Continue scan:' command, or a note. A command that calls the API prints a
  budget line on stderr, as 'api: 3 requests · 43/60 left this minute'. A
  failure exits 1: with --json, an {"error":{"code",...}} document on stdout,
  or an error inline on each failed ref or row. A malformed command line
  exits 2.

Examples:
  agent-discogs search "The Downward Spiral"
  agent-discogs search artist "Nine Inch Nails"
  agent-discogs get release @r847868
  agent-discogs get versions @m3719 --country US --format Vinyl
  agent-discogs tracks @r847868
  agent-discogs price @r847868
  agent-discogs get releases @a3857 --role Main --limit 5
  agent-discogs get owned @r847868 @m3719
  agent-discogs get collection --style Techno --max-requests 20
  agent-discogs get wantlist --for-sale --max-requests 60
  agent-discogs --cached get release @r847868 --json
"""


class AliasGroup(click.Group):
    """Click group that supports command aliases."""

    def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
        cmd = super().get_command(ctx, cmd_name)
        if cmd is not None:
            return cmd
        canonical = ALIASES.get(cmd_name)
        if canonical is not None:
            return super().get_command(ctx, canonical)
        return None

    def resolve_command(
        self, ctx: click.Context, args: list[str]
    ) -> tuple[str | None, click.Command | None, list[str]]:
        # Report the canonical name, not the alias typed, so help is consistent.
        _, cmd, rest = super().resolve_command(ctx, args)
        return (cmd.name if cmd else None), cmd, rest

    def format_help(
        self,
        ctx: click.Context,  # noqa: ARG002  # part of click's Command API
        formatter: click.HelpFormatter,
    ) -> None:
        formatter.write(_HELP_TEXT)

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        # `--json`, `--jsonl` or `--progress` typed before the command: say
        # where it goes instead of click's did-you-mean, which offers
        # --version. The parser consumes `args`, so the example is built
        # from a copy.
        typed = list(args)
        try:
            return super().parse_args(ctx, args)
        except click.NoSuchOption as error:
            option = error.option_name
            moved, rest = _split_global(self, ctx, typed)
            # `--full --json get ...` stops at --full; `--full` alone keeps
            # click's message.
            if option not in _COMMAND_OPTIONS or not set(moved) & set(_OUTPUT_FLAGS):
                raise
            msg = _output_first(self, ctx, option, moved, rest)
            raise click.NoSuchOption(option, message=msg, ctx=ctx) from error

    def main(self, *args: Any, **kwargs: Any) -> Any:
        # Text must print whatever the streams' encoding (PYTHONIOENCODING,
        # a non-UTF-8 Windows pipe): a character the encoding cannot hold is
        # written as a backslash escape (\u5b87) instead of failing the block.
        # stdout defaults to errors="strict"; stderr already escapes.
        for stream in (sys.stdout, sys.stderr):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(errors="backslashreplace")
        return super().main(*args, **kwargs)

    def invoke(self, ctx: click.Context) -> Any:
        try:
            return super().invoke(ctx)
        except KeyboardInterrupt:
            sys.exit(130)
        except click.exceptions.Exit:
            raise
        except click.exceptions.Abort:
            raise
        except click.NoSuchOption as error:
            # A global flag typed after the command: say where it goes instead
            # of click's did-you-mean, which lists unrelated flags.
            example = _GLOBAL_OPTIONS.get(error.option_name)
            if example is None or error.ctx is None:
                raise
            # The program name may hold spaces (`python -m agent_discogs`).
            command = error.ctx.command_path.removeprefix(ctx.command_path).lstrip()
            if command.split()[0] == mcp.name:  # refuses it before the command too
                raise
            msg = (
                f"No such option '{error.option_name}'. It is a global option:"
                " put it before the command, as in"
                f" 'agent-discogs {example} {command} ...'."
            )
            raise click.NoSuchOption(
                error.option_name, message=msg, ctx=error.ctx
            ) from error
        except click.exceptions.UsageError:
            raise
        # The reader closed stdout (`| head -1`). click's EPIPE handling exits 1
        # without a message; reporting it would blame the command.
        except BrokenPipeError:
            raise
        # Last-resort boundary: any escaped exception becomes agent-readable text
        # instead of a traceback. The group callback has opened the invocation by
        # then: before that, it raises usage errors only.
        except Exception as e:  # noqa: BLE001
            text = format_error(classify(ctx.obj, e), color=style.enabled(sys.stderr))
            print(text, file=sys.stderr)
            sys.exit(1)


# The options of a command that a caller may type before it, which
# `_output_first()` explains, in the order its message names them. `--full`
# is explained only with one of `_OUTPUT_FLAGS`.
_COMMAND_OPTIONS = ("--json", "--jsonl", "--full", "--progress")
_OUTPUT_FLAGS = ("--json", "--jsonl", "--progress")

# A command that takes every flag of `_COMMAND_OPTIONS`, one ref included.
_EXAMPLE = "agent-discogs get release @r847868"


def _split_global(
    group: click.Group, ctx: click.Context, args: list[str]
) -> tuple[list[str], list[str]]:
    """The command options (`_COMMAND_OPTIONS`) typed among the group's own
    options in `args` (`--help` included), and the rest: the command and
    its arguments, from the first token that is neither."""
    options = {
        name: param
        for param in group.get_params(ctx)
        if isinstance(param, click.Option)
        for name in param.opts
    }
    moved: list[str] = []
    tokens = iter(args)
    for token in tokens:
        if token in _COMMAND_OPTIONS:
            moved.append(token)
            continue
        option = options.get(token.split("=", 1)[0])
        if option is None:
            return moved, [token, *tokens]
        if not option.is_flag and "=" not in token:
            next(tokens, None)  # its value
    return moved, []


def _output_first(
    group: click.Group,
    ctx: click.Context,
    option: str,
    moved: list[str],
    rest: list[str],
) -> str:
    """The message for `--json`, `--jsonl` or `--progress` (and `--full`)
    typed before the command: they are the command's options, with a fixed
    example that takes them, and the command named when it takes one of them
    not (`get collection` takes `--json` but no `--jsonl`). `--json` with
    `--jsonl` or `--progress` gets two examples, one per output format, since
    no command takes both; `--progress` alone is shown with the `--jsonl` it
    needs. An example never repeats the caller's arguments, so it never shows
    a command line that fails another way, nor text from the caller, and the
    command is named as registered, never as typed."""
    flags = [flag for flag in _COMMAND_OPTIONS if flag in moved]
    them = "them" if len(flags) > 1 else "it"
    names = (
        f"{', '.join(flags[:-1])} and {flags[-1]} are options"
        if len(flags) > 1
        else f"{flags[0]} is an option"
    )
    head = f"No such option '{option}'. {names} of the command, not of agent-discogs"
    full = ["--full"] if "--full" in flags else []
    progress = ["--progress"] if "--progress" in flags else []
    formats = []
    if "--json" in flags:
        formats.append(["--json", *full])
    if "--jsonl" in flags or progress:
        formats.append(["--jsonl", *full, *progress])
    example = " or ".join(f"'{_EXAMPLE} {' '.join(shown)}'" for shown in formats)
    if len(formats) > 1:
        what, them = "one output format", "it"
    else:
        what = them
        if progress and "--jsonl" not in flags:
            example += ", with the --jsonl it needs"
    name, args = (rest[0], rest[1:]) if rest else ("", [])
    command = None if name.startswith("-") else group.get_command(ctx, name)
    if command is None:
        return f"{head}: put {what} after a command that takes {them}, as in {example}."
    path = [command.name or name]
    if isinstance(command, click.Group) and args:
        sub = command.get_command(ctx, args[0])
        if sub is not None:
            command, path = sub, [*path, sub.name or args[0]]
    takes = {opt for param in command.params for opt in param.opts}
    # `get` takes --jsonl and --progress, but not for a noun with no refs.
    noun = _noun(args) if path == ["get"] else None
    if noun in (*REFLESS_NOUNS, *USERNAME_NOUNS):
        path = [*path, noun]
        takes -= {"--jsonl", "--progress"}
    lacking = next((flag for flag in flags if flag not in takes), None)
    if lacking is None:
        return f"{head}: put {what} after the command, as in {example}."
    return (
        f"{head}, and 'agent-discogs {' '.join(path)}' takes no {lacking}: put "
        f"{what} after a command that takes {them}, as in {example}."
    )


def _noun(args: list[str]) -> str | None:
    """The noun of `get` in its arguments, past any option and its value, as
    click's own parser reads them; `None` when they do not parse."""
    parser = get.make_parser(click.Context(get))
    try:
        values, _, _ = parser.parse_args(get.normalize(args))
    except click.UsageError:
        return None
    noun = values.get("noun")
    return noun if isinstance(noun, str) else None


# The group's options that click rejects after a subcommand, each spelled as
# the hint shows it before the command (`NoSuchOption` carries no value).
_GLOBAL_OPTIONS = {
    "--debug": "--debug",
    "--budget-json": "--budget-json",
    "--cached": "--cached",
    "--fresh": "--fresh",
    "--max-age": "--max-age 10m",
    "--wait": "--wait",
    "--color": "--color never",
}


class MaxAge(NamedTuple):
    """The value of `--max-age`: as typed, for a printed continuation, and in
    seconds."""

    text: str
    seconds: int


_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600}
# Nine digits are decades in any unit, and more could overflow a float.
_DURATION = re.compile(r"([0-9]{1,9})([smh])")


def _parse_max_age(value: str) -> MaxAge:
    """The value of `--max-age`: a whole number and one unit, `30s`, `10m` or
    `1h`. Nothing else, a bare number included, whose unit would be a guess."""
    found = _DURATION.fullmatch(value)
    if found is None:
        shown = value if len(value) <= 20 else f"{value[:20]}..."  # noqa: PLR2004
        msg = (
            f"{shown!r} is not a duration, which is a whole number and a unit: "
            "30s, 10m or 1h."
        )
        raise click.BadParameter(msg)
    return MaxAge(value, int(found[1]) * _UNIT_SECONDS[found[2]])


def _last_max_age(
    _ctx: click.Context, _param: click.Parameter, values: tuple[MaxAge, ...]
) -> MaxAge | None:
    """The last `--max-age` given, as for any other option. `multiple` has click
    parse each one first: alone, it would drop an earlier value unchecked."""
    return values[-1] if values else None


@click.group(cls=AliasGroup, invoke_without_command=True)
@click.version_option(package_name="agent-discogs", prog_name="agent-discogs")
@click.option(
    "--debug",
    is_flag=True,
    envvar="AGENT_DISCOGS_DEBUG",
    help="Print request trace and timings to stderr.",
)
@click.option(
    "--budget-json",
    is_flag=True,
    help="End stderr with the request budget as one JSON line, prefixed "
    "'api-budget: ' (requests, cache hits and misses, 429s, the allowance "
    "left, the last Retry-After, the age of the oldest cached response used "
    "and how many --max-age refused; null when unknown). None when no request "
    "was made.",
)
@click.option("--cached", is_flag=True, help="Serve only from cache; fail on a miss.")
@click.option("--fresh", is_flag=True, help="Bypass the cache for this command.")
@click.option(
    "--max-age",
    type=_parse_max_age,
    multiple=True,
    callback=_last_max_age,
    metavar="AGE",
    help="Reuse a cached response only when it was stored at most this long ago: "
    "a whole number and s, m or h (30s, 10m, 1h). Older ones, and those of "
    "unknown age, are fetched and cached again; under --cached they are misses. "
    "Leave it out for catalogue data, use about 10m for prices and copies for "
    "sale, and --fresh after a change you know of. Nothing is kept longer than "
    "the usual six hours.",
)
@click.option(
    "--wait",
    is_flag=True,
    help="Once Discogs says no request is left, or answers 429, wait up to a "
    "minute before the next request instead of sending it at once. A failed "
    "request is still not sent again.",
)
@click.option(
    "--color",
    type=click.Choice(style.MODES),
    default="auto",
    help="Color text for a person at a terminal: auto, always, never.",
)
@click.pass_context
def cli(
    ctx: click.Context,
    debug: bool,
    budget_json: bool,
    cached: bool,
    fresh: bool,
    max_age: MaxAge | None,
    wait: bool,
    color: style.Mode,
) -> None:
    """Token-efficient Discogs CLI for AI agents."""
    style.configure(ctx, color)
    if cached and fresh:
        msg = "--cached and --fresh are mutually exclusive."
        raise click.UsageError(msg)
    if fresh and max_age is not None:
        msg = (
            "--fresh and --max-age are mutually exclusive: --fresh reuses no cached "
            "response, whatever its age."
        )
        raise click.UsageError(msg)
    # Close callbacks run last registered first: registered before the report, the
    # invocation closes after the report has printed, so the --debug panel
    # measures the cache before closing checkpoints its WAL away. The budget
    # summary, registered first, prints last, after the footer and the panel.
    # Commands get the invocation with `click.pass_obj`. Opening it builds no
    # client: the subcommand has not validated its flags yet.
    scope: CacheScope | None = "cache_only" if cached else None
    if fresh:
        scope = "no_cache"
    invocation = Invocation(
        cache_scope=scope,
        max_age=None if max_age is None else max_age.seconds,
        paced=wait,
    )
    if budget_json:
        ctx.call_on_close(functools.partial(_print_budget, invocation.trace))
    ctx.obj = ctx.with_resource(invocation)
    # The report describes one command's requests and stdout. `mcp serve` serves many
    # calls, on a stdout only the protocol writes to, so AGENT_DISCOGS_DEBUG adds
    # none there; it refuses --debug itself.
    reported = debug and ctx.invoked_subcommand != mcp.name
    ctx.call_on_close(Report(invocation, debug=reported).finish)
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


def _print_budget(trace: Trace) -> None:
    """`--budget-json`: the command's budget (`Trace.budget()`) as one
    JSON line on stderr, after everything else, or nothing when no request
    was made."""
    summary = trace.budget()
    if summary is not None:
        print(f"api-budget: {dumps(summary)}", file=sys.stderr)


cli.add_command(auth)
cli.add_command(backup)
cli.add_command(cache)
cli.add_command(completion)
cli.add_command(get)
cli.add_command(mcp)
cli.add_command(price)
cli.add_command(profile)
cli.add_command(search)
cli.add_command(skills)
cli.add_command(status)
cli.add_command(tracks)


def main() -> None:
    """Entry point for the CLI."""
    cli()
