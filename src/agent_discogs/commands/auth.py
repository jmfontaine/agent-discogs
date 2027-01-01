"""Auth command handlers: name the account in use, and store or remove the
Discogs token in the macOS Keychain.

`whoami` is read-only and for anyone, agents included, on any system: it
looks up the username as `get collection` does (`account`), and never
prompts, changes credentials or prints one.

`login` and `logout` are for a person at a terminal, on macOS only, so they
have no `--json`. `login` reads the token from a hidden prompt, or one line of
stdin when stdin is not a terminal, and gives it to `stored_token.store()`,
which stores it only when Discogs accepts it. The token is never a command-line
argument and never printed. `logout` removes the stored token; it does not
revoke it at Discogs. `_refusal()` words what `stored_token` refuses, which
`fail()` reports as `invalid_argument`. `login` checks that a token could be
stored before it asks for one."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import click

from agent_discogs import account, keychain, sanitize, stored_token
from agent_discogs.client import Invocation
from agent_discogs.error_view import JSON_ERROR_HELP, fail
from agent_discogs.formatting import format_whoami
from agent_discogs.json_output import dumps
from agent_discogs.stored_token import StoredTokenError
from agent_discogs.style import off_for_json

if TYPE_CHECKING:
    from agent_discogs.stored_token import TokenProblem


def _refusal(problem: TokenProblem, command: str) -> ValueError:
    """What `command` says about `problem`. It never quotes the token."""
    match problem:
        case "cache_only":
            message = (
                f"{command} must check the token with Discogs, so it cannot run "
                "under --cached. Run it without --cached."
            )
        case "no_keychain":
            message = (
                f"{command} uses the {keychain.NAME}, which this system does not "
                "have. Set DISCOGS_TOKEN in your shell instead (in PowerShell, "
                "use $env:DISCOGS_TOKEN). Get a token at "
                "discogs.com/settings/developers."
            )
        case "empty":
            message = (
                f"No token on stdin: pipe one in, or run agent-discogs {command} "
                "at a terminal to be asked for it."
            )
        case "malformed":
            message = (
                "That is not a Discogs token: it holds a space, a control "
                "character or a non-ASCII character. Nothing was stored."
            )
        case "rejected":
            message = (
                "Discogs rejected this token, so nothing was stored. Check it, "
                "or generate a new one at discogs.com/settings/developers."
            )
    return ValueError(message)


def _interactive() -> bool:
    """Whether a person can answer a prompt; tests patch it."""
    return sys.stdin.isatty()


def _read_token() -> str:
    """What the user entered, as they entered it."""
    if not _interactive():
        return sys.stdin.readline()
    click.echo(
        "Generate a token at https://www.discogs.com/settings/developers, "
        "then paste it here.",
        err=True,
    )
    return click.prompt("Discogs token (input hidden)", hide_input=True, err=True)


def _environment_note(ending: str) -> None:
    """Say when the shell's `DISCOGS_*` variables select credentials, which
    win over the stored token."""
    mode = stored_token.overriding_mode()
    if mode is not None:
        print(f"Note: this shell's DISCOGS_* variables ({mode}) {ending}")


@click.group()
def auth() -> None:
    """Show whose account is in use, or manage the stored token.

    whoami only reads, and works on any system. login and logout are for a
    person at a terminal, on macOS."""


@auth.command()
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    callback=off_for_json,
    help=f"Output as JSON: username, auth_mode and source; {JSON_ERROR_HELP}.",
)
@click.pass_obj
def whoami(invocation: Invocation, json_output: bool) -> None:
    """Show the Discogs user behind the credentials in use.

    Names the username, the auth mode, and whether the credentials come from
    the environment or the macOS Keychain. One request, then served from the
    cache for up to six hours. Run agent-discogs --fresh auth whoami to verify
    the terminal account now, even if an old answer is cached. A desktop
    server may use different credentials. For local configuration only,
    run agent-discogs status."""
    try:
        found = account.identify(invocation)
        output = (
            dumps(
                {
                    "username": found.username,
                    "auth_mode": found.auth_mode,
                    "source": "keychain" if found.stored else "environment",
                }
            )
            if json_output
            else format_whoami(found.username, found.auth_mode, stored=found.stored)
        )
    # classify() maps every exception to a coded error: credentials that name
    # no user are auth_required, a failed lookup its own code.
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, json_output=json_output)
    print(output)


@auth.command()
@click.pass_obj
def login(invocation: Invocation) -> None:
    """Ask for a Discogs token and store it in the macOS Keychain.

    For a person at a terminal. It checks the token with Discogs first, so
    it refuses to run under --cached. Errors and debug logs hide the entered
    token even if the server repeats it."""
    try:
        stored_token.check(invocation)
        username = stored_token.store(invocation, _read_token())
    except click.Abort:
        raise
    except StoredTokenError as e:
        fail(invocation, _refusal(e.problem, "auth login"), json_output=False)
    # classify() maps every exception to a coded error: a failed request its own
    # code, and a Keychain that refuses the token keychain_error. Nothing is
    # stored in any of them.
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, json_output=False)
    print(
        sanitize.line(f"Logged in as {username}: token stored in the {keychain.NAME}.")
    )
    _environment_note("are used instead of the stored token; unset them to use it.")


@auth.command()
@click.pass_obj
def logout(invocation: Invocation) -> None:
    """Remove the stored Discogs token from the macOS Keychain.

    For a person at a terminal."""
    try:
        removed = stored_token.remove()
    except StoredTokenError as e:
        fail(invocation, _refusal(e.problem, "auth logout"), json_output=False)
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, json_output=False)
    if removed:
        print(f"Token removed from the {keychain.NAME}.")
    else:
        print(f"No token is stored in the {keychain.NAME}.")
    _environment_note("still authenticate requests.")
