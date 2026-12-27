"""Neutralize untrusted text before a text view prints it.

Discogs text is user-generated: titles, notes and error bodies can carry
escape sequences, CR/LF, bidi overrides and line separators. Printed raw, they
can rewrite the terminal, reorder what it shows, or start a line that looks
like CLI framing (`Next page:`, `✗`). They can also carry characters that draw
nothing (zero-width and tag characters): a message the person at the terminal
cannot see and the agent reading stdout can. Text views pass every line
through `line()`. JSON keeps values exact and escapes such characters
losslessly instead (`json_text()`).
"""

from __future__ import annotations

import re

# C0 controls, DEL, C1 controls, bidi controls, the line/paragraph
# separators, and invisible characters: U+200B, U+2060-U+206F (word joiner,
# invisible operators, isolates, deprecated format controls), U+FEFF and the
# tag characters U+E0000-U+E007F. U+200C and U+200D stay: emoji sequences and
# ordinary words in several scripts need them. Line breaks are removed before
# this applies; it catches the rest.
_CONTROLS = re.compile(
    "[\x00-\x1f\x7f-\x9f\u061c\u200b\u200e\u200f\u202a-\u202e\u2028\u2029"
    "\u2060-\u206f\ufeff\U000e0000-\U000e007f]"
)
# The text of a transport error that quotes the value of a header.
_HEADER_VALUE = re.compile(r"(header value) .*")
# Written as \uXXXX in any JSON, UTF-8 or not: C1 controls, bidi controls, and
# the line/paragraph separators. Literal, they can reorder or break what a
# terminal or log viewer shows. So are the characters that draw nothing
# (U+200B-U+200D, U+2060-U+206F, U+FEFF, the tag characters U+E0000-U+E007F),
# which can hide text from a person while an agent reads it; the text views
# keep U+200C and U+200D, which words and emoji need, but JSON loses nothing by
# escaping them. Lone surrogates (from undecodable argv bytes or a `\udXXX`
# escape in an API body) cannot be encoded as UTF-8 at all. json.dumps emits
# non-ASCII characters only inside string literals, so escaping them
# afterwards is still valid JSON and changes no value.
_JSON_CONTROLS = re.compile(
    "[\u0080-\u009f\u061c\u200b-\u200f\u202a-\u202e\u2028\u2029\u2060-\u206f"
    "\ud800-\udfff\ufeff\U000e0000-\U000e007f]"
)
_ONE_BYTE = 0x100
_BMP_END = 0x10000


def _escape(match: re.Match[str]) -> str:
    # Python's own spellings: `\uNNNN` has four digits, so a code point above
    # U+FFFF (a tag character) takes `\U` and eight.
    code = ord(match.group())
    if code < _ONE_BYTE:
        return f"\\x{code:02x}"
    if code < _BMP_END:
        return f"\\u{code:04x}"
    return f"\\U{code:08x}"


def _escape_json(match: re.Match[str]) -> str:
    # JSON has no `\U`: a code point above U+FFFF is a surrogate pair, which a
    # parser combines back into it. `_escape()` writes `\U000e0041` instead.
    code = ord(match.group())
    if code < _BMP_END:
        return f"\\u{code:04x}"
    code -= _BMP_END
    return f"\\u{0xD800 + (code >> 10):04x}\\u{0xDC00 + (code & 0x3FF):04x}"


def line(text: str) -> str:
    """One display line: line breaks (every one `str.splitlines()` knows) and
    tabs become spaces; any other control or bidi character, U+200B,
    U+2060-U+206F, U+FEFF and the tag characters U+E0000-U+E007F become a
    visible escape such as `\\x1b`, `\\u202e`, `\\u200b` or `\\U000e0041`."""
    return _CONTROLS.sub(_escape, " ".join(text.splitlines()).replace("\t", " "))


def json_text(text: str) -> str:
    """Serialized JSON with every such character written as an escape, which a
    parser turns back: no value changes, and the text can be shown, and encoded
    as UTF-8 whatever it holds."""
    return _JSON_CONTROLS.sub(_escape_json, text)


def summary(text: str, limit: int = 200) -> str:
    """Untrusted text as a single line of at most `limit` characters, for
    error messages: whitespace runs collapse, the rest is `line()`."""
    text = line(" ".join(text.split()))
    return text if len(text) <= limit else text[: limit - 1] + "…"


def hide_header(text: str) -> str:
    """`text` without the header value a transport error quotes when it
    cannot send it, which is the one with the credentials: a token that ends
    in a line break, say."""
    return _HEADER_VALUE.sub(r"\1 (hidden)", text)
