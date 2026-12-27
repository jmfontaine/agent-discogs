"""The command that continues a list, printed after its `Next page:` or
`Continue scan:` label: a `PageResult` and the caller's own arguments, turned
into one shell line."""

from __future__ import annotations

import shlex

import click

from agent_discogs import sanitize
from agent_discogs.pagination import DEFAULT_LIMIT, PageResult


def next_page_cmd(
    argv: list[str],
    result: PageResult,
    *,
    limit: int,
    positionals: tuple[str, ...] = (),
    arguments: str = "an argument",
    **flags: object,
) -> str | None:
    """The text after a list's `Next page:`/`Continue scan:` label: the
    shell-safe command that continues `result`, or None at the end.

    It continues by cursor (`--after`) after a client-side filtered page and
    by `--page N+1` otherwise, keeps a non-default `--limit`, and repeats this
    invocation's global `--cached`/`--fresh`/`--max-age` before the subcommand, so the
    next page is read under the same cache policy. `positionals` (user text,
    such as a search query) follow an explicit `--`, so a query starting with
    `-` is never parsed as an option.

    Flags whose value is None/""/False are omitted; `True` renders as a bare
    switch; underscores become dashes. Every token is quoted by `shlex.join`,
    so titles with quotes and labels like `R & S Records` paste back unchanged.

    A token that `sanitize.line()` would change (a tab, a line break, another
    control or bidi character) cannot be pasted back from the text view, so
    the command is not printed: a note names the first such token, by its
    flag or by `arguments` (what the words of `argv` and `positionals` that
    the caller typed are, such as "the search query"), its first such
    character, and the `--page`/`--after` to add to the command that ran.
    """
    if not result.has_next:
        return None
    flags.update(
        limit=limit if limit != DEFAULT_LIMIT else None,
        after=result.next_cursor,
        page=None if result.filtered else result.page + 1,
    )
    words = [(word, arguments) for word in argv]  # each with what it is
    for flag, value in flags.items():
        if value in (None, "", False):
            continue
        option = f"--{flag.replace('_', '-')}"
        words.append((option, option))
        if value is not True:
            words.append((str(value), option))
    if positionals:
        words += [("--", "--"), *((word, arguments) for word in positionals)]
    for word, name in words:
        lost = next((char for char in word if sanitize.line(char) != char), None)
        if lost is not None:
            resume = (
                f"--after {result.next_cursor}"
                if result.filtered
                else f"--page {result.page + 1}"
            )
            return (
                f"not printed, because {name} holds U+{ord(lost):04X}, which a "
                f"pasted command would not keep. Run the same command with {resume}."
            )
    return shlex.join(["agent-discogs", *_global_flags(), *(w for w, _ in words)])


def _global_flags() -> list[str]:
    """The global flags this invocation runs under that the next page needs
    too: the cache flags (`--cached`, `--fresh`, `--max-age`) and `--wait`.

    Every caller builds a footer inside a click command, so there is always a
    current context.
    """
    params = click.get_current_context().find_root().params
    flags = [f"--{name}" for name in ("cached", "fresh", "wait") if params.get(name)]
    max_age = params.get("max_age")
    return flags if max_age is None else [*flags, "--max-age", max_age.text]
