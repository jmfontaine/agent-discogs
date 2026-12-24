"""Reads the text of a shell command, as far as `policy` needs it.

It tells apart what bash runs and what it only passes on: quotes, comments,
here-documents, substitutions and redirections. It runs and expands nothing,
and is no full shell: loops, functions and conditions are read once, in order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Stands for a `$` that quotes keep from being expanded.
LITERAL = "\ue000"

_BLANK = re.compile(r"(?:[ \t\r]|\\\n)+")
_COMMENT = re.compile(r"#[^\n]*")
_REDIRECT = re.compile(r"\d*(<<<|<<-|<<|<>|<&|<(?!\()|>>|>\||>&|>(?!\())|(&>>|&>)")
_OPERATOR = re.compile(r"&&|\|\||\|&|;;&?|;&|[;|&()\n]|[<>]\(")
_QUOTED_OR_PAREN = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|[()]""", re.DOTALL)
_ESCAPED = re.compile(r"\\([$`\\\n])")
_ARRAY = re.compile(r"\w+\+?=")
_WORD_ENDS = " \t\r\n;|&()<>"


@dataclass
class Simple:
    """One simple command. `writes` holds each file its output goes to, and
    whether it is appended to. `stdin` is the text of a here-document or
    here-string, `reads` the file its input comes from. `expanded` holds the
    texts besides its words that bash expands, `nested` the commands it
    substitutes. `end` is the operator after it, `piped` says whether it reads
    the command before it."""

    words: list[str] = field(default_factory=list)
    writes: list[tuple[str, bool]] = field(default_factory=list)
    stdin: str | None = None
    reads: str | None = None
    expanded: list[str] = field(default_factory=list)
    nested: list[str] = field(default_factory=list)
    end: str = "\n"
    piped: bool = False


@dataclass
class _Document:
    """A here-document whose text starts after the current line."""

    command: Simple
    delimiter: str
    tabs: bool
    expands: bool


def parse(text: str) -> list[Simple]:
    """The simple commands of `text`, in order."""
    return _Reader(text).commands


def _closing(text: str, start: int) -> int:
    """The index of the `)` that closes the one opened before `start`."""
    depth = 1
    for match in _QUOTED_OR_PAREN.finditer(text, start):
        depth += {"(": 1, ")": -1}.get(match[0], 0)
        if depth == 0:
            return match.start()
    return len(text)


def _substitutions(text: str) -> list[str]:
    """The commands bash substitutes in the text of a here-document."""
    found = []
    position = 0
    while match := re.compile(r"\\.|\$\(|`", re.DOTALL).search(text, position):
        position = match.end()
        if match[0] == "$(":
            end = _closing(text, position)
        elif match[0] == "`":
            end = text.find("`", position)
            end = len(text) if end < 0 else end
        else:
            continue
        found.append(text[position:end])
        position = end + 1
    return found


class _Reader:
    def __init__(self, text: str) -> None:
        self._text = text
        self._at = 0
        self._command = Simple()
        self._documents: list[_Document] = []
        self.commands: list[Simple] = []
        while self._at < len(text):
            self._token()
        self._finish("\n")

    def _match(self, pattern: re.Pattern[str]) -> re.Match[str] | None:
        match = pattern.match(self._text, self._at)
        if match:
            self._at = match.end()
        return match

    def _token(self) -> None:
        if self._match(_BLANK) or self._match(_COMMENT):
            return
        if match := self._match(_REDIRECT):
            self._redirect(match[1] or match[2])
        elif match := self._match(_OPERATOR):
            self._finish(match[0][-1] if match[0] in ("<(", ">(") else match[0])
            if match[0] == "\n":
                self._read_documents()
        else:
            self._command.words.append(self._word())

    def _finish(self, operator: str) -> None:
        self._command.end = operator
        self.commands.append(self._command)
        self._command = Simple(piped=operator in ("|", "|&"))

    def _redirect(self, operator: str) -> None:
        self._match(_BLANK)
        start = self._at
        target = self._word()
        if operator in ("<<", "<<-"):
            quoted = any(mark in self._text[start : self._at] for mark in "'\"\\")
            tabs = operator == "<<-"
            document = _Document(self._command, target, tabs, expands=not quoted)
            self._documents.append(document)
            return
        self._command.expanded.append(target)
        if operator == "<<<":
            self._command.stdin = target.replace(LITERAL, "$")
        elif operator == "<":
            self._command.reads = target
        elif operator == "<&":
            return
        elif operator != ">&" or not re.fullmatch(r"\d+-?|-", target):
            self._command.writes.append((target, operator in (">>", "&>>")))

    def _read_documents(self) -> None:
        for document in self._documents:
            lines = []
            while self._at < len(self._text):
                end = self._text.find("\n", self._at)
                end = len(self._text) if end < 0 else end
                line = self._text[self._at : end]
                self._at = end + 1
                if document.tabs:
                    line = line.lstrip("\t")
                if line == document.delimiter:
                    break
                lines.append(line)
            command = document.command
            command.stdin = "\n".join(lines)
            if document.expands:
                raw = command.stdin
                command.nested += _substitutions(raw)
                # A backslash keeps these from being expanded, then goes.
                command.expanded.append(_ESCAPED.sub(LITERAL, raw))
                command.stdin = _ESCAPED.sub(lambda m: m[1].strip("\n"), raw)
        self._documents.clear()

    def _word(self) -> str:
        text = self._text
        parts: list[str] = []
        while self._at < len(text) and text[self._at] not in _WORD_ENDS:
            char = text[self._at]
            if char == "'" or text.startswith("$'", self._at):
                self._at += 1 + (char == "$")
                parts.append(self._until("'").replace("$", LITERAL))
            elif char == '"':
                self._at += 1
                parts.append(self._double_quoted())
            else:
                parts.append(self._unquoted())
        if text.startswith("(", self._at) and _ARRAY.fullmatch("".join(parts)):
            end = _closing(text, self._at + 1)  # an array's values run nothing
            self._command.nested += _substitutions(text[self._at : end])
            self._at = end + 1
        return "".join(parts)

    def _until(self, mark: str) -> str:
        end = self._text.find(mark, self._at)
        end = len(self._text) if end < 0 else end
        found = self._text[self._at : end]
        self._at = end + 1
        return found

    def _double_quoted(self) -> str:
        parts = []
        while self._at < len(self._text) and self._text[self._at] != '"':
            parts.append(self._unquoted(inside='$`"\\\n'))
        self._at += 1
        return "".join(parts)

    def _unquoted(self, inside: str | None = None) -> str:
        """One character, or one expansion. `inside` are the characters a
        backslash escapes between double quotes."""
        text = self._text
        char = text[self._at]
        self._at += 1
        if char == "\\":
            escaped = text[self._at : self._at + 1]
            if inside is not None and escaped not in inside:
                return char
            self._at += 1
            return escaped.replace("$", LITERAL).replace("\n", "")
        if char == "`":
            self._command.nested.append(self._until("`"))
            return "$()"
        if char == "$" and text.startswith("(", self._at):
            end = _closing(text, self._at + 1)
            self._command.nested.append(text[self._at + 1 : end])
            self._at = end + 1
            return "$()"
        if char == "$" and text.startswith("{", self._at):
            return "$" + self._until("}") + "}"
        return char
