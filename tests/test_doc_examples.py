"""Doc examples must be real: every ref in the docs parses, sits next to prose
that does not contradict it, and (live) resolves to the entity the docs claim.

The docs once cited a master that 404s and a release that was a different
album. Agents copy these examples verbatim, so a stale ID sends them in
circles. KNOWN_REFS holds exactly the cited refs, so none is checked for
nothing. The non-live checks run always; the live check is opt-in
(`just test-live`) and needs DISCOGS_TOKEN.
"""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING

import pytest
from discogs_sdk import Discogs

from agent_discogs.cli import _HELP_TEXT
from agent_discogs.refs import parse_ref
from tests.conftest import DOC_FILES, REPO_ROOT

if TYPE_CHECKING:
    from discogs_sdk import RequestEvent

# AGENTS.md cites refs too, but its commands are not checked as examples.
REF_FILES = (*DOC_FILES, REPO_ROOT / "AGENTS.md")

# Every ref that may appear in docs, and what it must resolve to. Adding a new
# example ID means adding it here, which is the point: examples are deliberate.
# Dropping the last citation of one means removing it here.
KNOWN_REFS: dict[str, tuple[str, str]] = {
    "@r847868": ("release", "The Downward Spiral"),
    "@r352665": ("release", "The Downward Spiral"),
    "@r4672193": ("release", "The Downward Spiral"),
    "@r865067": ("release", "The Downward Spiral"),
    "@r10521246": ("release", "The Downward Spiral"),
    "@r12453760": ("release", "The Downward Spiral"),
    "@m3719": ("master", "The Downward Spiral"),
    "@a3857": ("artist", "Nine Inch Nails"),
    "@l647": ("label", "Nothing Records"),
    "@l27576": ("label", "Specialty Records Corporation"),
    "@a20661": ("artist", "Flood"),
    "@m563536": ("master", "Woodstock 94"),
    "@l281": ("label", "Blue Note"),
    "@r4403": ("release", "Closer To God"),
    "@m52597": ("master", "Closer To God"),
    "@m3755": ("master", "Further Down The Spiral"),
    "@m53966": ("master", "I'm Afraid Of Americans"),
    "@r97226": ("release", "I'm Afraid Of Americans"),
    "@r801435": ("release", "The Crow (Original Motion Picture Soundtrack)"),
    "@r1156598": ("release", "Lizard"),
    "@a10263": ("artist", "David Bowie"),
    "@a1240431": ("artist", "David Robert Jones"),
}

# Entity names the docs mention, by kind. A ref whose ±CONTEXT-line window
# names a *different* entity of its own kind is a contradiction ("Pantera"
# next to a Nine Inch Nails release). Names near a ref of another kind are
# fine: a label name beside a release ref is normal.
_FAMILY = {"release": "title", "master": "title", "artist": "artist", "label": "label"}
VOCABULARY: dict[str, set[str]] = {
    "title": {
        "The Downward Spiral",
        "Pretty Hate Machine",
        "Blue Monday",
        "Plastic Dreams",
        "Closer To God",
        "Down In It",
        "Vulgar Display Of Power",
        "Woodstock 94",
    },
    "artist": {"Nine Inch Nails", "New Order", "Trent Reznor", "Jaydee", "Pantera"},
    "label": {
        "Nothing Records",
        "Interscope Records",
        "Factory",
        "R & S Records",
        "PlayTime Records",
    },
}
CONTEXT = 5

_REF_RE = re.compile(r"@[a-z]?\d+")
# Placeholder refs in prose, e.g. "@r123" in the ref-mismatch example.
_PLACEHOLDER_IDS = {"123"}


def _sources() -> dict[str, list[str]]:
    sources: dict[str, list[str]] = {
        str(p.relative_to(REPO_ROOT)): p.read_text(encoding="utf-8").splitlines()
        for p in REF_FILES
    }
    sources["_HELP_TEXT"] = list(str(_HELP_TEXT).splitlines())
    return sources


def _occurrences() -> list[tuple[str, str, str]]:
    """(location, ref, context) for every ref occurrence in the docs."""
    found = []
    for name, lines in _sources().items():
        for i, line in enumerate(lines):
            for ref in dict.fromkeys(_REF_RE.findall(line)):
                if ref.lstrip("@arml") in _PLACEHOLDER_IDS:  # cspell:disable-line
                    continue
                ctx = "\n".join(lines[max(0, i - CONTEXT) : i + CONTEXT + 1])
                found.append((f"{name}:{i + 1}", ref, ctx))
    return found


OCCURRENCES = _occurrences()


def test_docs_contain_refs() -> None:
    assert OCCURRENCES, "no refs found in docs; REF_FILES is probably wrong"


def test_every_known_ref_is_cited() -> None:
    # An entry no doc cites still costs a live lookup and vouches for nothing.
    cited = {ref for _, ref, _ in OCCURRENCES}
    assert set(KNOWN_REFS) - cited == set(), "in KNOWN_REFS but cited nowhere"


@pytest.mark.parametrize(
    ("location", "ref", "context"),
    OCCURRENCES,
    ids=[f"{o[0]} {o[1]}" for o in OCCURRENCES],
)
def test_doc_ref_is_known_and_prose_agrees(
    location: str, ref: str, context: str
) -> None:
    assert ref in KNOWN_REFS, f"{ref} at {location} is not in KNOWN_REFS"
    entity_type, expected = KNOWN_REFS[ref]
    assert parse_ref(ref)[0] == entity_type, location

    family = _FAMILY[entity_type]
    named = {n for n in VOCABULARY[family] if n in context}
    assert named <= {expected}, (
        f"{ref} at {location} is {expected!r} but the surrounding text names "
        f"{sorted(named - {expected})}"
    )


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("DISCOGS_TOKEN"), reason="needs DISCOGS_TOKEN")
@pytest.mark.parametrize(("ref", "expected"), sorted(KNOWN_REFS.items()))
def test_doc_ref_resolves_to_named_entity(ref: str, expected: tuple[str, str]) -> None:
    # Not an Invocation: its on-disk cache would answer a recent lookup without
    # asking the API, and would read and write the developer's real cache dir.
    events: list[RequestEvent] = []
    entity_type, entity_id = parse_ref(ref)
    with Discogs(token=os.environ["DISCOGS_TOKEN"], on_request=events.append) as client:
        entity = getattr(client, f"{entity_type}s").get(entity_id)
        name = entity.title if entity_type in ("release", "master") else entity.name
    assert [e.source for e in events] == ["network"]
    assert entity_type == expected[0]
    assert name == expected[1], f"{ref} is {name!r}, docs say {expected[1]!r}"
