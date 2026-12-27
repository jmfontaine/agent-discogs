"""Tests for the command the CLI prints to continue a list."""

from __future__ import annotations

import shlex
from typing import Any

import click
import pytest

from agent_discogs import sanitize
from agent_discogs.cli import MaxAge
from agent_discogs.commands.continuation import next_page_cmd
from agent_discogs.pagination import PageResult

_NEXT_PAGE = PageResult(items=[], page=1, total_items=300, total_pages=60)
_NEXT_SCAN = PageResult(
    items=[], page=3, total_items=500, total_pages=5, filtered=True, next_cursor="3:100"
)


def _continue(
    result: PageResult,
    argv: tuple[str, ...] = ("search",),
    params: dict[str, Any] | None = None,
    **kwargs: Any,
) -> str | None:
    """The command built inside `argv`'s command, under the global flags
    `params`."""
    group = click.Context(click.Group("agent-discogs"))
    group.params = params or {}
    with group, click.Context(click.Command(argv[0]), parent=group):
        return next_page_cmd(list(argv), result, limit=5, **kwargs)


def _note(name: str, code: str, resume: str) -> str:
    return (
        f"not printed, because {name} holds U+{code}, which a pasted command "
        f"would not keep. Run the same command with {resume}."
    )


class TestNextPageCmd:
    """The footer command repeats the caller's arguments exactly, or is not
    printed: a character the text view rewrites never reaches it."""

    @pytest.mark.parametrize(
        ("char", "code"),
        [
            ("\t", "0009"),
            ("\n", "000A"),
            ("\u202e", "202E"),
            ("\x1b", "001B"),
            ("\x7f", "007F"),
            ("\u2028", "2028"),
            ("\x9b", "009B"),
            ("\u200b", "200B"),
        ],
    )
    @pytest.mark.parametrize(
        ("result", "resume"),
        [(_NEXT_PAGE, "--page 2"), (_NEXT_SCAN, "--after 3:100")],
        ids=["page", "scan"],
    )
    def test_a_value_the_text_view_rewrites_prints_a_note(
        self, char: str, code: str, result: PageResult, resume: str
    ) -> None:
        assert sanitize.line(f"a{char}b") != f"a{char}b"
        note = _continue(result, ("get", "versions", "@m1"), country=f"a{char}b")
        assert note == _note("--country", code, resume)

    def test_the_first_affected_token_and_character_are_named(self) -> None:
        note = _continue(_NEXT_PAGE, label="a\u202e\tb", country="c\x1bd")
        assert note == _note("--label", "202E", "--page 2")
        note = _continue(_NEXT_PAGE, label="plain", underscore_flag="a\r\nb")
        assert note == _note("--underscore-flag", "000D", "--page 2")

    def test_the_query_and_the_username_are_checked(self) -> None:
        query = ("release", "a\tb")
        note = _continue(_NEXT_SCAN, positionals=query, arguments="the search query")
        assert note == _note("the search query", "0009", "--after 3:100")
        argv = ("get", "inventory", "seller\n")
        note = _continue(_NEXT_PAGE, argv, arguments="the username")
        assert note == _note("the username", "000A", "--page 2")
        note = _continue(
            _NEXT_PAGE,
            ("get", "inventory"),
            positionals=("-seller\u202e",),
            arguments="the username",
        )
        assert note == _note("the username", "202E", "--page 2")

    @pytest.mark.parametrize(
        "value", ["R & S Records", "Björk", "it's", 'Van "Gelder" $HOME', "a\u200db"]
    )
    def test_a_value_the_text_view_keeps_is_quoted_as_before(self, value: str) -> None:
        assert sanitize.line(value) == value
        assert _continue(_NEXT_PAGE, country=value) == shlex.join(
            ["agent-discogs", "search", "--country", value, "--page", "2"]
        )
        assert _continue(_NEXT_SCAN, positionals=("-x", value)) == shlex.join(
            ["agent-discogs", "search", "--after", "3:100", "--", "-x", value]
        )

    def test_no_next_page_prints_nothing(self) -> None:
        last = PageResult(items=[], page=60, total_items=300, total_pages=60)
        assert _continue(last, country="a\tb") is None

    @pytest.mark.parametrize(
        ("params", "flags"),
        [
            ({"cached": True, "fresh": False, "wait": False}, ["--cached"]),
            ({"cached": False, "fresh": True, "wait": True}, ["--fresh", "--wait"]),
            (
                {"cached": True, "wait": True, "max_age": MaxAge("60m", 3600)},
                ["--cached", "--wait", "--max-age", "60m"],
            ),
            # A flag that changes nothing on the next page is not repeated.
            ({"debug": True, "budget_json": True}, []),
        ],
    )
    def test_the_global_flags_come_before_the_command(
        self, params: dict[str, Any], flags: list[str]
    ) -> None:
        assert _continue(_NEXT_SCAN, params=params, country="R & S") == shlex.join(
            [
                *("agent-discogs", *flags, "search"),
                *("--country", "R & S", "--after", "3:100"),
            ]
        )
