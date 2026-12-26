"""Auth command handlers: name the account in use, and store or remove the
Discogs token in the macOS Keychain.

`whoami` is read-only and for anyone, agents included, on any system: it
looks up the username as `get collection` does (`account`), and never
prompts, changes credentials or prints one.

`login` and `logout` are for a person at a terminal, on macOS only, so they
have no `--json`. `login` reads the token from a hidden prompt, or one line of
stdin when stdin is not a terminal, checks it with one request (`GET
/oauth/identity`, without the cache) and stores it only when Discogs accepts
it. The token is never a command-line argument and never printed. `logout`
removes the stored token; it does not revoke it at Discogs. Refusals are
`ValueError`s raised before any request, reported by `fail()` as
`invalid_argument`. `login` refuses to run under `--cached` first of all: its
check must reach Discogs, and its client has no cache, so the flag could not
keep its promise to send nothing."""

from __future__ import annotations

import re
import sys

import click
from discogs_sdk import AuthenticationError, resolve_auth_mode

from agent_discogs import account, keychain, sanitize
from agent_discogs.client import Invocation
from agent_discogs.error_view import JSON_ERROR_HELP, fail
from agent_discogs.formatting import format_whoami
from agent_discogs.json_output import dumps
from agent_discogs.style import off_for_json

_TOKEN = re.compile(r"[!-~]+")  # printable ASCII, no space


def _require_keychain(command: str) -> None:
    if not keychain.available():
        raise ValueError(
            f"{command} uses the {keychain.NAME}, which this system does not have. "
            "Set the token in the environment instead: export DISCOGS_TOKEN=<token> "
            "(discogs.com/settings/developers)."
        )


def _refuse_cached() -> None:
    if click.get_current_context().find_root().params.get("cached"):
        raise ValueError(
            "auth login must check the token with Discogs, so it cannot run "
            "under --cached. Run it without --cached."
        )


def _interactive() -> bool:
    """Whether a person can answer a prompt; tests patch it."""
    return sys.stdin.isatty()


def _read_token() -> str:
    """The token the user entered, checked for shape only. The message of a
    refusal never quotes it."""
    if _interactive():
        click.echo(
            "Generate a token at https://www.discogs.com/settings/developers, "
            "then paste it here.",
            err=True,
        )
        entered: str = click.prompt(
            "Discogs token (input hidden)", hide_input=True, err=True
        )
    else:
        entered = sys.stdin.readline()
    token = entered.strip()
    if not token:
        raise ValueError(
            "No token on stdin: pipe one in, or run agent-discogs auth login "
            "at a terminal to be asked for it."
        )
    if not _TOKEN.fullmatch(token):
        raise ValueError(
            "That is not a Discogs token: it holds a space, a control "
            "character or a non-ASCII character. Nothing was stored."
        )
    return token


def _username(invocation: Invocation, token: str) -> str:
    """The user Discogs says the token belongs to (one request, uncached)."""
    with invocation.token_client(token) as discogs:
        try:
            return discogs.user.identity().username
        except AuthenticationError:
            raise ValueError(
                "Discogs rejected this token, so nothing was stored. Check it, "
                "or generate a new one at discogs.com/settings/developers."
            ) from None


def _environment_note(ending: str) -> None:
    """Say when the shell's `DISCOGS_*` variables select credentials, which
    win over the stored token."""
    mode = resolve_auth_mode()
    if mode != "none":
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
    cache for up to six hours: put --fresh before the command to ask Discogs
    again."""
    try:
        account.require_user(invocation, "auth whoami")
        username = account.username(invocation)
        found = invocation.credentials()
        stored = found.stored_token is not None
        output = (
            dumps(
                {
                    "username": username,
                    "auth_mode": found.mode,
                    "source": "keychain" if stored else "environment",
                }
            )
            if json_output
            else format_whoami(username, found.mode, stored=stored)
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
    it refuses to run under --cached."""
    try:
        _refuse_cached()
        _require_keychain("auth login")
        token = _read_token()
        username = _username(invocation, token)
        keychain.write(token)
    except click.Abort:
        raise
    # classify() maps every exception to a coded error: a refusal is
    # invalid_argument, a failed request its own code, and a Keychain that
    # refuses the token keychain_error. Nothing is stored in any of them.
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
        _require_keychain("auth logout")
        removed = keychain.delete()
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, json_output=False)
    if removed:
        print(f"Token removed from the {keychain.NAME}.")
    else:
        print(f"No token is stored in the {keychain.NAME}.")
    _environment_note("still authenticate requests.")
