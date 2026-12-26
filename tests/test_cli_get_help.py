"""Tests for `get <noun> --help`, the help of one noun."""

from __future__ import annotations

import re
import shlex
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click
import pytest
from click.testing import CliRunner

from agent_discogs import cli
from agent_discogs.commands.get import (
    GET_NOUNS,
    NOUN_ALIASES,
    NOUN_HELP,
    NOUN_OPTIONS,
)
from agent_discogs.commands.get import get as get_command
from agent_discogs.commands.get_help import NounOption
from tests.conftest import (
    _Catalogue,
    _Collection,
    _FakeAPI,
    json_error,
    text_error,
)

NOUNS = [noun for noun in GET_NOUNS if noun not in NOUN_ALIASES]
STREAMING = {"--jsonl", "--progress", "--resume"}
ONE_DOCUMENT = {"collection", "inventory", "lists", "wantlist"}


def help_of(*argv: str) -> str:
    """What `agent-discogs <argv>` prints, which must be a help page."""
    result = CliRunner().invoke(cli, list(argv), prog_name="agent-discogs")
    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    return result.stdout


def options_in(text: str) -> dict[str, str]:
    """The long flag of each option a help page lists, with its description,
    the lines joined."""
    entries = re.split(r"^  (?=-)", text.split("ptions:\n", 1)[1], flags=re.MULTILINE)
    found = {}
    for entry in entries:
        if flag := re.match(r"(?:-\w, )?(--[\w-]+)", entry):
            found[flag[1]] = " ".join(entry[flag.end() :].split())
    return found


def flag_of(option: click.Option) -> str:
    return next(name for name in option.opts if name.startswith("--"))


GET_OPTIONS = [p for p in get_command.params if isinstance(p, click.Option)]
TAKES = {
    noun: {flag_of(o) for o in GET_OPTIONS if o.name in NOUN_OPTIONS[noun]}
    for noun in NOUNS
}


def _refuse(*_args: object, **_kwargs: object) -> None:
    pytest.fail("built a client or looked for credentials")


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Fails a test that builds a client or looks for credentials, and gives
    the cache directory, which nothing may create."""
    monkeypatch.setattr("agent_discogs.client._build", _refuse)
    monkeypatch.setattr("agent_discogs.client.Invocation.credentials", _refuse)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    return tmp_path / "cache"


@pytest.mark.usefixtures("offline")
class TestOneNoun:
    @pytest.mark.parametrize("noun", NOUNS)
    def test_lists_the_options_the_noun_takes_and_no_other(
        self, offline: Path, noun: str
    ) -> None:
        listed = set(options_in(help_of("get", noun, "--help")))
        output = {"--json", "--full", "--help"}
        if noun not in ONE_DOCUMENT:
            output |= STREAMING
        assert listed == TAKES[noun] | output
        assert not offline.exists()

    @pytest.mark.parametrize("noun", sorted(ONE_DOCUMENT))
    def test_never_mentions_streaming_where_it_is_refused(self, noun: str) -> None:
        text = help_of("get", noun, "--help")
        for flag in STREAMING:
            assert flag not in text

    @pytest.mark.parametrize("noun", NOUNS)
    def test_says_what_the_noun_takes_and_shows_an_example(self, noun: str) -> None:
        text = help_of("get", noun, "--help")
        usage = f"Usage: agent-discogs get {noun} [OPTIONS] {NOUN_HELP[noun].metavar}"
        assert text.startswith(f"{usage.rstrip()}\n")
        assert f"\nExamples:\n  agent-discogs get {noun}" in text

    @pytest.mark.parametrize("noun", NOUNS)
    def test_describes_no_option_for_another_noun(self, noun: str) -> None:
        others = "|".join(n for n in NOUNS if n != noun)
        for flag, text in options_in(help_of("get", noun, "--help")).items():
            assert text, flag
            assert not re.search(rf"(?<![-\w])({others})(, \w+)*: ", text), (flag, text)

    def test_an_artist_and_a_label_differ_without_a_ref(self) -> None:
        text = help_of("get", "releases", "--help")
        options = options_in(text)
        assert "Artist only: --role, --sort and --desc." in text
        assert "Label only: --year." in text
        for flag in ("--role", "--sort"):
            assert "with an artist ref" in options[flag].lower()
        assert "with a label ref" in options["--year"].lower()

    @pytest.mark.parametrize(
        "argv",
        [
            ("get", "--help", "versions"),
            ("get", "versions", "@m3719", "--country", "US", "--help"),
            ("get", "--limit", "5", "versions", "--help"),
            ("--cached", "get", "versions", "--help"),
        ],
    )
    def test_the_noun_counts_wherever_it_stands(self, argv: tuple[str, ...]) -> None:
        assert help_of(*argv) == help_of("get", "versions", "--help")

    def test_aliases(self) -> None:
        plain = help_of("get", "identifiers", "--help")
        assert help_of("get", "ids", "--help") == plain
        assert help_of("show", "identifiers", "--help") == plain


class TestEveryNoun:
    @pytest.mark.parametrize("word", ["bogus", "@m3719", "Versions"])
    def test_an_unknown_noun_gets_the_broad_help(self, word: str) -> None:
        assert help_of("get", word, "--help") == help_of("get", "--help")

    def test_the_broad_help_has_every_option_and_names_the_focused_one(self) -> None:
        text = help_of("get", "--help")
        assert set(options_in(text)) == {flag_of(o) for o in GET_OPTIONS} | {"--help"}
        assert "agent-discogs get versions --help" in text

    def test_a_shared_option_is_described_for_each_noun_that_takes_it(self) -> None:
        nouns = defaultdict(set)
        for noun, names in NOUN_OPTIONS.items():
            for name in names:
                nouns[name].add(noun)
        shared = [o for o in GET_OPTIONS if isinstance(o, NounOption)]
        for option in shared:
            if option.name != "full":
                assert set(option.by_noun) == nouns[option.name], option.name
        # What a single noun takes starts with that noun; the rest means the
        # same thing for every noun.
        named = {o.name: (o.help or "").partition(": ")[0] for o in GET_OPTIONS}
        for option in set(GET_OPTIONS) - set(shared):
            if len(nouns[option.name]) == 1:
                assert {named[option.name]} == nouns[option.name], option.name

    def test_a_usage_error_still_is_one(self) -> None:
        for argv in (["get", "versions"], ["get", "versions", "--bogus", "--help"]):
            result = CliRunner().invoke(cli, argv)
            assert result.exit_code == 2
            assert result.stdout == ""


# What only the rows and records of `_discogs()` print: no header, note or
# continuation has it.
_FOUND = re.compile(
    r"Row\d+e1|Record \d|Want \d|Offer \d|Pressed twice"
    r"|2001: \d|\"value\":\"?2001|100\.25"
)


def _discogs() -> Callable[[str, dict[str, str]], object]:
    """A small Discogs in which every allowed command of `RULES` finds rows:
    the listings of `_Catalogue`, the account of `_Collection`, and 300 wants
    and a seller's 300 listings of the same releases, each with copies for
    sale."""
    catalogue, account = _Catalogue(), _Collection()

    def want(i: int) -> dict[str, Any]:
        info = {"id": 1000 + i, "title": f"Want {i}", "artists": [{"name": "Artist"}]}
        return {"id": 1000 + i, "basic_information": info}

    def listing(i: int) -> dict[str, Any]:
        return {
            "id": 70_000 + i,
            "condition": "Mint (M)",
            "sleeve_condition": "Mint (M)",
            "price": {"value": 5.0, "currency": "EUR"},
            "ships_from": "US",
            "release": {"id": 1000 + i, "artist": "Artist", "title": f"Offer {i}"},
        }

    def respond(path: str, params: dict[str, str]) -> object:
        key = path.rpartition("/")[2]
        row = {"wants": want, "inventory": listing}.get(key)
        if row:
            page, per = int(params["page"]), int(params["per_page"])
            pagination = {"page": page, "pages": -(-300 // per), "items": 300}
            rows = [row(i) for i in range((page - 1) * per, min(page * per, 300))]
            name = "wants" if key == "wants" else "listings"
            return {"pagination": pagination, name: rows}
        if path == "/releases/1":
            return {"id": 1, "title": "Entity", "notes": "Pressed twice"}
        if path.startswith("/marketplace/stats/"):
            return {"num_for_sale": 3, "lowest_price": {"value": 5, "currency": "EUR"}}
        if path.startswith(("/oauth/", "/users/me")):
            return account(path, params)
        return catalogue(path, params)

    return respond


# For each rule, by its first words: commands it refuses, and ones it allows
# that differ only in what the rule is about.
RULES: dict[str, dict[str, tuple[list[str], list[str]]]] = {
    "release": {
        "--include needs": (
            [
                "@r1 --include notes",
                "@r1 --json --include notes -v",
                "@r1 --json --include notes --full",
            ],
            ["@r1 --json --include notes", "@r1 --jsonl --include notes"],
        ),
    },
    "releases": {
        "Artist only": (
            [
                "@l1 --role Main",
                "@l1 --sort year",
                "@l1 --sort year --desc",
                "@a1 @l1 --role Main",
            ],
            ["@a1 --role Main", "@a1 --sort year", "@a1 --sort year --desc"],
        ),
        "Label only": (["@a1 --year 1999"], ["@l1 --year 1999", "@a1 --sort year"]),
        "--role and --year": (
            [
                "@a1 --role Main --page 2",
                "@l1 --year 1999 --page 2",
                "@a1 --after 2:5",
                "@a1 @a2 --role Main --after 2:5",
            ],
            [
                "@a1 --role Main --after 2:5",
                "@l1 --year 1999 --after 2:5",
                "@a1 --page 2",
            ],
        ),
    },
    "versions": {
        "--release-type official": (
            [
                "@m1 --release-type official --page 2",
                "@m1 --release-type unofficial --format LP --page 2",
                "@m1 --release-type unofficial --after 2:5",
                "@m1 --after 2:5",
            ],
            [
                "@m1 --release-type official --after 2:5",
                "@m1 --release-type unofficial --format LP --after 2:5",
                "@m1 --release-type unofficial --page 2",
            ],
        ),
        "--currency needs": (["@m1 --currency EUR"], ["@m1 --currency EUR --market"]),
    },
    "collection": {
        "The filters are": (
            [
                "--genre Electronic --page 2",
                "--after 2:5",
                "--folder Uncategorized --after 2:5",
            ],
            [
                "--genre Electronic --after 2:5",
                "--page 2",
                "--folder Uncategorized --page 2",
            ],
        ),
        "The views are": (
            [
                "--count-by year --distinct release",
                "--duplicates master --random",
                "--count-by year --limit 20",
                "--distinct release --page 2",
                "--duplicates master --sort title --desc",
                "--random --genre Electronic --after 2:5",
            ],
            [
                "--count-by year --genre Electronic",
                "--distinct release --folder Uncategorized",
                "--duplicates master --format Vinyl",
                "--random --folder Uncategorized",
            ],
        ),
        "--value goes": (
            ["--value --limit 5", "--value --folder Uncategorized"],
            ["--value", "--value --json", "--value --json --full"],
        ),
        "--top needs": (
            [
                "--top 5",
                "--count-by year --fields",
                "--count-by year --json --full",
            ],
            ["--count-by year --top 5", "--count-by year --json"],
        ),
        "--fields does not": (
            ["--fields --json --full"],
            ["--fields --json", "--json --full"],
        ),
        "--max-requests needs": (
            ["--max-requests 5", "--folder Uncategorized --max-requests 5"],
            [
                "--genre Electronic --max-requests 5",
                "--count-by year --max-requests 5",
                "--distinct release --max-requests 5",
                "--duplicates master --max-requests 5",
            ],
        ),
    },
    "wantlist": {
        "--max-price, --currency": (
            [
                "--max-price 20 --currency EUR",
                "--currency EUR",
                "--max-requests 5",
                "--for-sale --max-price 20",
            ],
            ["--for-sale --max-price 20 --currency EUR --max-requests 5"],
        ),
        "--for-sale scans": (
            [
                "--for-sale --page 2",
                "--after 2:5",
                "--for-sale --max-requests 2",
            ],
            ["--for-sale --after 2:5", "--page 2", "--for-sale --max-requests 3"],
        ),
    },
    "inventory": {
        "One USERNAME": (["one two"], ["one"]),
        "The filters are": (
            ["one --condition VG+ --page 2", "one --after 2:5"],
            [
                *("one --condition VG+ --after 2:5", "one --sleeve VG --after 2:5"),
                *("one --ships-from US --after 2:5", "one --in-wantlist --after 2:5"),
                *("one --max-price 5 --currency EUR --after 2:5", "one --page 2"),
            ],
        ),
        "--max-price and": (
            ["one --max-price 5", "one --currency EUR"],
            ["one --max-price 5 --currency EUR"],
        ),
        "--max-requests needs": (
            ["one --max-requests 5"],
            ["one --condition VG+ --max-requests 5", "one --owned --max-requests 5"],
        ),
        "There is no": (["one --wanted"], ["one --in-wantlist"]),
    },
}
CASES = [
    (noun, rule, *commands)
    for noun, rules in RULES.items()
    for rule, commands in rules.items()
]


def test_every_rule_has_its_commands() -> None:
    assert {noun for noun, about in NOUN_HELP.items() if about.rules} == set(RULES)
    for noun, rules in RULES.items():
        for text, rule in zip(NOUN_HELP[noun].rules, rules, strict=True):
            assert text.startswith(rule)


@pytest.mark.parametrize(
    ("noun", "rule", "refused", "allowed"), CASES, ids=[f"{c[0]} {c[1]}" for c in CASES]
)
def test_the_cli_enforces_each_rule(
    monkeypatch: pytest.MonkeyPatch,
    noun: str,
    rule: str,
    refused: list[str],
    allowed: list[str],
) -> None:
    monkeypatch.setenv("DISCOGS_TOKEN", "test-token")
    for command in refused:
        argv = ["get", noun, *shlex.split(command)]
        with monkeypatch.context() as patch:
            # Every check runs before the command asks for its client.
            patch.setattr("agent_discogs.commands.get._connect", _refuse)
            result = CliRunner().invoke(cli, argv)
        if "--json" in argv:
            assert json_error(result)["code"] == "invalid_argument", command
        else:
            assert text_error(result).startswith("✗ "), command
    for command in allowed:
        api = _FakeAPI(monkeypatch, _discogs())
        result = CliRunner().invoke(cli, ["get", noun, *shlex.split(command)])
        assert result.exit_code == 0, (rule, command, result.output)
        assert api.sends, command
        assert _FOUND.search(result.stdout), (command, result.stdout)
