"""What `get <noun> --help` shows: one noun's REF, rules, examples and options.

Which options it lists is no list of its own: `get` passes the ones its table
(`NOUN_OPTIONS`) gives the noun. What an option does for a noun is said where
it is declared, and a noun's `NounHelp` sits next to the checks its rules
describe, in the module of the noun."""

from __future__ import annotations

import copy
import textwrap
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import click


@dataclass(frozen=True)
class NounHelp:
    """The part of a noun's help that is no option: what it prints, what it
    takes, what cannot be combined and commands that work. `metavar` is empty
    for a noun without a ref. A test runs each example, and for each rule a
    command it rejects and one it allows."""

    summary: str
    takes: str
    examples: tuple[str, ...]
    rules: tuple[str, ...] = ()
    metavar: str = "REF..."


class NounOption(click.Option):
    """An option several nouns take and that does something else for each.

    `by_noun` describes it per noun, or per several nouns that share a
    description, and `shared` goes before each. The broad `get --help` joins
    them all, each after its nouns, unless `help` words it as a whole; a noun
    missing from `by_noun` then has that one too. The option of a single noun
    needs no such class: its help starts with `<noun>: `."""

    def __init__(
        self,
        *args: Any,
        by_noun: Mapping[str | tuple[str, ...], str],
        shared: str = "",
        **attrs: Any,
    ) -> None:
        texts = {
            (nouns,) if isinstance(nouns, str) else nouns: text
            for nouns, text in by_noun.items()
        }
        self.by_noun: dict[str, str] = {
            noun: shared + text for nouns, text in texts.items() for noun in nouns
        }
        joined = "; ".join(f"{', '.join(k)}: {text}" for k, text in texts.items())
        super().__init__(*args, **{"help": shared + joined, **attrs})


def _described(option: click.Option, noun: str) -> click.Option:
    """`option` as the help of `noun` describes it."""
    text = (option.help or "").removeprefix(f"{noun}: ")
    if isinstance(option, NounOption):
        text = option.by_noun.get(noun, text)
    described = copy.copy(option)
    described.help = text[:1].upper() + text[1:]
    return described


def write_noun_help(
    ctx: click.Context,
    formatter: click.HelpFormatter,
    noun: str,
    about: NounHelp,
    sections: Mapping[str, Iterable[click.Option]],
) -> None:
    """Write the help of `noun`, its options under the titles of `sections`."""
    formatter.write_usage(
        f"{ctx.command_path} {noun}", f"[OPTIONS] {about.metavar}".rstrip()
    )
    for text in (about.summary, about.takes):
        formatter.write_paragraph()
        with formatter.indentation():
            formatter.write_text(text)
    if about.rules:
        with formatter.section("Rules"):
            for rule in about.rules:
                indent = " " * formatter.current_indent
                lines = textwrap.fill(
                    rule,
                    formatter.width,
                    initial_indent=f"{indent}- ",
                    subsequent_indent=f"{indent}  ",
                    break_on_hyphens=False,  # a flag stays whole
                )
                formatter.write(f"{lines}\n")
    with formatter.section("Examples"):
        for example in about.examples:
            formatter.write(f"{' ' * formatter.current_indent}{example}\n")
    for title, options in sections.items():
        records = [_described(option, noun).get_help_record(ctx) for option in options]
        with formatter.section(title):
            formatter.write_dl([record for record in records if record])
