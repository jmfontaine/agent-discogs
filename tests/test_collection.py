"""Unit tests of `collection`: the `get collection` filter pattern
(`matcher`), the user's own count on a list row (`user_stat`), and the
`--owned` and wantlist reads, which hold no page they have counted."""

from __future__ import annotations

import gc
import subprocess
import sys
import weakref
from types import SimpleNamespace
from typing import Any

import click
import pytest
from discogs_sdk.models.artist import ArtistRelease
from discogs_sdk.models.master import MasterVersion

from agent_discogs import account, collection
from agent_discogs.collection import matcher, user_stat
from agent_discogs.inventory import read_wantlist
from agent_discogs.pagination import PageResult
from tests.conftest import fake


@pytest.mark.parametrize(
    ("pattern", "matches", "misses"),
    [
        # A plain value is a whole value, any case.
        ("techno", ["Techno", "TECHNO"], ["Tech", "Techno House", " Techno"]),
        # `*` at the start, middle and end, alone, and several.
        ("*bop", ["Hard Bop", "Bebop", "bop"], ["Bop Jazz"]),
        ("miles*", ["Miles Davis", "miles"], ["Davis, Miles"]),
        ("kind*blue", ["Kind of Blue", "KindBlue"], ["Kind of Blue Train"]),
        ("*", ["", "anything"], []),
        ("*live*at*", ["Live at Leeds", "Alive at Five", "LIVEAT"], ["Live in"]),
        ("**", ["", "x"], []),
        # `\*` is a literal asterisk wherever it is.
        ("\\*NSYNC", ["*NSYNC", "*nsync"], ["NSYNC", "XNSYNC"]),
        ("a\\*b", ["a*b"], ["ab", "axb"]),
        ("star\\*", ["Star*"], ["Star", "Stars"]),
        ("\\**", ["*NSYNC", "*"], ["NSYNC"]),
        # `\\` is a literal backslash; a trailing lone `\` is one too.
        ("a\\\\b", ["a\\b"], ["ab", "a\\\\b"]),
        ("back\\", ["back\\"], ["back"]),
        # `\` before an ordinary character is that character.
        ("\\Artist", ["Artist"], ["\\Artist"]),
        # `?` and `[` are literal.
        ("Are You Experienced?", ["are you experienced?"], ["Are You Experienced"]),
        ("[Untitled]", ["[Untitled]"], ["U", "Untitled", "t"]),
        ("?", ["?"], ["a"]),
        # Regular-expression metacharacters are literal.
        ("a.c", ["A.C"], ["abc"]),
        ("1+1", ["1+1"], ["11"]),
        ("(live)", ["(Live)"], ["live"]),
        ("$^|{2}", ["$^|{2}"], [""]),
        # Case folding, not lowercasing.
        ("STRASSE", ["Straße"], ["Strase"]),
        ("straße", ["STRASSE"], []),
        # Not accent-insensitive.
        ("bjork", [], ["Björk"]),
        ("bj*rk", ["Björk"], []),
        # A line break in a value is a character like any other.
        ("a*b", ["a\nb"], []),
        # The first and last pieces may not overlap in a short value.
        ("ab*ba", ["abba", "abxba"], ["aba", "ab", "ba"]),
        # An empty first or last piece, and stars side by side between pieces.
        ("*b*", ["b", "abc", "ab"], ["", "ac"]),
        ("*b", ["b", "ab"], ["ba", ""]),
        ("b*", ["b", "ba"], ["ab", ""]),
        ("a**b", ["ab", "axxb"], ["a", "ba"]),
        # Middle pieces are found in order, each after the one before.
        ("*a*b*c*", ["abc", "xaxbxcx"], ["acb", "cba"]),
    ],
)
def test_matcher(pattern: str, matches: list[str], misses: list[str]) -> None:
    match = matcher(pattern)
    assert [value for value in matches if match(value)] == matches
    assert [value for value in misses if match(value)] == []


_PATHOLOGICAL = """
from agent_discogs.collection import matcher

assert matcher("*a" * 20 + "*b*Z")("a" * 5_000 + "Z") is False
assert matcher("*" * 12 + "b*Z")("a" * 60 + "Z") is False
assert matcher("*a" * 20 + "*")("a" * 5_000) is True
"""


def test_matcher_time_does_not_grow_with_stars() -> None:
    """Many `*`: two misses a backtracking regular expression never
    finishes on (the last piece matches, a middle piece is missing) and a
    match. Run in a child process, which the timeout kills,
    since `re` holds the GIL while it matches and no thread could interrupt
    it; the matching takes microseconds, so the timeout, which also covers
    starting Python and importing the package, leaves a wide margin."""
    subprocess.run(  # noqa: S603  # argv is fixed; nothing user-supplied
        [sys.executable, "-c", _PATHOLOGICAL], check=True, timeout=10
    )


def _stats(user: Any) -> dict[str, Any]:
    return {"community": {"in_collection": 9, "in_wantlist": 3}, "user": user}


def _artist_row(**fields: Any) -> ArtistRelease:
    return ArtistRelease.model_validate(
        {"id": 1, "title": "x", "type": "release", **fields}
    )


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        ({"in_collection": 2, "in_wantlist": 1}, 2),
        ({"in_collection": 0, "in_wantlist": 1}, 0),
        ({"in_wantlist": 1}, None),
        (None, None),
    ],
)
def test_a_modeled_row(user: Any, expected: int | None) -> None:
    """A version row: the SDK models `stats` (`VersionStats`)."""
    row = MasterVersion.model_validate({"id": 1, "title": "x", "stats": _stats(user)})
    assert user_stat(row, "in_collection") == expected


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        ({"in_collection": 2, "in_wantlist": 1}, 2),
        ({"in_collection": "2", "in_wantlist": 1}, None),
        ({"in_collection": True, "in_wantlist": 1}, None),
        ({"in_collection": 1.0, "in_wantlist": 1}, None),
        ({}, None),
        (None, None),
        ("2", None),
    ],
)
def test_a_row_with_plain_stats(user: Any, expected: int | None) -> None:
    """An artist or label row: the model declares no `stats`, so the field is
    the dict Discogs sent."""
    row = _artist_row(stats=_stats(user))
    assert isinstance((row.model_extra or {})["stats"], dict)
    assert user_stat(row, "in_collection") == expected


@pytest.mark.parametrize("stats", [None, "x", []])
def test_a_row_without_usable_stats(stats: Any) -> None:
    assert user_stat(_artist_row(stats=stats), "in_collection") is None


def test_a_row_without_stats() -> None:
    assert user_stat(_artist_row(), "in_collection") is None


class _Row(SimpleNamespace):
    """A collection record or a want (a `fake`), which a weak reference can
    watch: a subclass has the `__weakref__` slot `SimpleNamespace` lacks."""


class _WatchedListing:
    """A listing of `total` rows, `copies` per release, built only when its
    page is fetched. Before building page N it collects garbage and records
    in `alive` how many rows of pages 1 to N-2 still live: a read may hold
    the page it is on (N-1), never one before it."""

    def __init__(self, total: int, *, copies: int) -> None:
        self.total = total
        self.copies = copies
        self.pages: list[list[weakref.ref[_Row]]] = []
        self.alive: list[int] = []

    def __call__(self, *, page: int, per_page: int) -> SimpleNamespace:
        def fetch() -> SimpleNamespace:
            gc.collect()
            earlier = self.pages[:-1]
            self.alive.append(sum(ref() is not None for p in earlier for ref in p))
            start = (page - 1) * per_page
            items = [
                _Row(id=n // self.copies, instance_id=n)
                for n in range(start, min(start + per_page, self.total))
            ]
            self.pages.append([weakref.ref(item) for item in items])
            return fake(
                items=items,
                page=page,
                total_items=self.total,
                total_pages=-(-self.total // per_page),
            )

        return fake(fetch=fetch)


def test_the_owned_read_holds_no_earlier_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--owned` keeps the copies per release, not the records."""
    listing = _WatchedListing(500, copies=2)
    monkeypatch.setattr(account, "user", lambda _client: fake())
    monkeypatch.setattr(collection, "records", lambda _user: listing)
    page = PageResult(items=[fake()], page=1, total_items=1, total_pages=1)
    client: Any = fake()
    with click.Context(click.Command("search")):
        ownership = collection.ownership_of(client, page, max_requests=None)
    assert listing.alive == [0, 0, 0, 0, 0]
    assert ownership is not None
    assert ownership.complete
    assert ownership.records_read == 500
    assert [ownership.owned(r) for r in (0, 249, 250)] == [2, 2, 0]


def test_the_wantlist_read_holds_no_earlier_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--wanted` and `--in-wantlist` keep the wanted release ids, not the
    wants."""
    listing = _WatchedListing(500, copies=1)
    user = fake(wantlist=fake(list=listing))
    monkeypatch.setattr(account, "user", lambda _client: user)
    client: Any = fake()
    wants = read_wantlist(client, max_requests=None)
    assert listing.alive == [0, 0, 0, 0, 0]
    assert wants.stop is None
    assert wants.read == 500
    assert wants.ids == frozenset(range(500))
