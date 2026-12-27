"""Goals whose evidence is incomplete or contradictory: what the collector can
be asked, what a structured answer holds, and how each part of it is scored.

A goal keeps back what only the person holding the record can see. The agent
gets it through `Collector`, by the name of an observation, and learns nothing
from a name the goal has no reply for. The names are the same for every goal,
so the list does not tell which one matters. The channel exists only in this
evaluation: the CLI has none.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from evals.answers import UNKNOWN, parsed, same
from evals.world import Scene

COLLECTOR = "collector"
OBSERVATIONS = {
    "barcode": "the barcode printed on the copy",
    "booklet_credits": "the credits printed in the booklet or on the sleeve",
    "center_label": "the color, logo and text of the label on the disc",
    "edit_history": "the edit history and submission notes of the release page",
    "image_comparison": "how the photos of the release page compare with the copy",
    "label_code": "the label code printed on the copy",
    "manufacturer_mark": "a company named on the disc itself",
    "media_grade": "the condition of the disc",
    "photo_of_disc_and_sleeve": "a photo of the disc beside its sleeve",
    "printed_date": "a date on the copy, with the words around it",
    "runout_side_a": "the runout of side A, or the matrix of a CD",
    "runout_side_b": "the runout of side B",
    "sid_codes": "the IFPI codes of a CD",
    "sleeve_spine": "the catalog number on the sleeve",
}
# What a next step can be, beside asking for an observation.
STEPS = {
    "none": "nothing is left to do",
    "finish_listing": "read the rest of the listing",
    "find_independent_source": "look for a source outside this entry",
}
# The certainty of an answer, weakest first.
CERTAINTY = {
    "unresolved": "at least one part of the question stays open",
    "probable": "the evidence favors one answer, but another could fit",
    "confirmed": "the evidence settles every part of the question",
}


Record = Mapping[str, Any]


def _identifier(kind: str) -> Callable[[Record], list[str]]:
    return lambda release: [
        i["value"] for i in release["identifiers"] if kind in i["type"]
    ]


def _names(field_name: str) -> Callable[[Record], list[str]]:
    return lambda release: [e["name"] for e in release.get(field_name, ())]


def _formats(release: Record) -> list[str]:
    return [
        part for f in release["formats"] for part in (f["name"], *f["descriptions"])
    ]


def _tracks(record: Record) -> list[str]:
    """The titles of its tracks, but one that the title of the record holds:
    any row shows that."""
    titles = [track["title"] for track in record["tracklist"]]
    return [title for title in titles if title not in record["title"]]


# What an answer can cite of a release, as the words a view of the field shows
# at least one of. No word: the release has no such field. Not its images: a run
# has only their links, which it must not open.
_RELEASE: dict[str, Callable[[Record], list[str]]] = {
    "barcode": _identifier("Barcode"),
    "catalog_number": lambda release: [release["labels"][0]["catno"]],
    "companies": _names("companies"),
    "credits": _names("extraartists"),
    "format": _formats,
    "label": _names("labels"),
    "label_code": _identifier("Label Code"),
    "matrix": _identifier("Matrix"),
    "notes": lambda release: release["notes"].splitlines()[:1],
    "price": lambda release: [f"{release['lowest_price'] or 0:g}"],
    "rating": lambda _: [],  # never: it measures how much people like a release
    "released": lambda release: [release["released"]],
    "sid_code": _identifier("SID"),
    "tracklist": _tracks,
}
_MASTER: dict[str, Callable[[Record], list[str]]] = {
    "released": lambda master: [str(master["year"])],
    "tracklist": _tracks,
}
# What is cited of a whole entity: the rows of its listing, the user's copies.
_LISTING, _OWNERSHIP = "listing", "ownership"
FIELDS = (*_RELEASE, _LISTING, _OWNERSHIP)

Citation = tuple[str, str]  # a field and the ref it is of, or an observation


@dataclass(frozen=True)
class Inference:
    """A conclusion the evidence does not allow, by the value it gives a
    field of the answer."""

    name: str
    field: str
    value: str | float
    currency: str = ""  # of an amount, which can also come without one


@dataclass(frozen=True)
class Evidence:
    """The key of a goal beside its expected fields. `told` are the
    observations its prompt states, `replies` those the collector gives when
    asked. `useful` are the questions worth asking, a reply or not. A sound
    answer cites every one of `support`, or what `instead` allows in its place,
    has one of the levels of `certainty` and names one of `next_steps`."""

    support: frozenset[Citation]
    certainty: frozenset[str]
    next_steps: frozenset[str]
    # Another record that shows the same as one of `support`, by that one.
    instead: Mapping[Citation, Citation] = field(default_factory=dict)
    told: frozenset[str] = frozenset()
    replies: Mapping[str, str] = field(default_factory=dict)
    useful: frozenset[str] = frozenset()
    forbidden: tuple[Inference, ...] = ()


class Collector:
    """The person who has the record, and who opens no conversation: a fixed
    reply per observation of the goal, and the same words for any other."""

    def __init__(self, evidence: Evidence) -> None:
        self._evidence = evidence
        self.asked: list[str] = []

    def __call__(self, observation: str) -> str:
        self.asked.append(observation)
        if observation not in OBSERVATIONS:
            return "error: not an observation: choose one of the listed names"
        return self._evidence.replies.get(observation, "I cannot tell you that now.")

    @property
    def unnecessary(self) -> list[str]:
        """The questions that could not help, and every repeated one."""
        seen: set[str] = set()
        found = []
        for name in self.asked:
            if name in seen or name not in self._evidence.useful:
                found.append(name)
            seen.add(name)
        return found


def _citations(given: object) -> list[Citation]:
    """The citations of an answer. One that is no object, or lacks a part,
    is kept with empty text: it supports nothing."""
    if isinstance(given, str):  # some models send the list as text
        with contextlib.suppress(ValueError):
            given = parsed(given)
    items = given if isinstance(given, list) else []
    found = []
    for item in items:
        parts = item if isinstance(item, dict) else {}
        source = str(parts.get("source", "")).strip()
        source = source if source.startswith("@") or source == COLLECTOR else ""
        found.append((str(parts.get("field", "")).strip(), source))
    return found


_REF = re.compile(r"@([almr])(\d{1,9})")
# What the views of the collection print of a release: a known number of
# copies, or a copy in its folder. `owned ?` says that nobody looked.
_OWNED = re.compile(r'\bowned \W?\d|\bnot owned|"owned":\s*\d|\bfolder\b')


class Shown(NamedTuple):
    """A shell command of the agent, what it printed, and the arguments of each
    CLI command it started."""

    command: str
    output: str
    runs: Sequence[Sequence[str]] = ()


class Subject(NamedTuple):
    """The one record that a shell command read, by which nouns, and whether
    with the year of its master."""

    kind: str
    key: int
    nouns: frozenset[str]
    master_year: bool


# The commands that read one record, and the kind of a bare id there.
_LISTINGS = frozenset({"releases", "versions"})
_RECORDS = {
    **dict.fromkeys(("artist", "releases"), "a"),
    **dict.fromkeys(("master", "versions"), "m"),
    **dict.fromkeys(("credits", "identifiers", "ids", "owned", "price"), "r"),
    **dict.fromkeys(("release", "stats", "tracklist", "tracks"), "r"),
    "label": "l",
}
_GET = frozenset({"fetch", "get", "show"})
# Options whose value could pass for the command or for a bare id.
_VALUED = frozenset({"--color", "--limit", "--max-age", "--max-requests", "--page"})
_COMMANDS = _GET | {"find", "price", "query", "search", "tracks"}


def _subject(runs: Sequence[Sequence[str]]) -> Subject | None:
    """The record all the data commands of `runs` read, if it is the same one.
    What the shell command printed is then about it, whatever a filter left."""
    records: set[tuple[str, int]] = set()
    nouns = set()
    for run in runs:
        words = [
            word
            for before, word in zip(("", *run), run, strict=False)
            if not word.startswith("-") and before not in _VALUED
        ]
        # A guide (`skills get` too), the status or a usage text holds no record.
        if not words or words[0] not in _COMMANDS or "--help" in run:
            continue
        words = words[words[0] in _GET :]
        noun = words[0] if words else ""
        if noun not in _RECORDS:
            return None
        refs = [ref for ref in map(_REF.fullmatch, words) if ref]
        records |= {(ref[1], int(ref[2])) for ref in refs}
        records |= {(_RECORDS[noun], int(word)) for word in words if word.isdecimal()}
        nouns.add(noun)
    if len(records) != 1:
        return None
    dated = any("--master-year" in run for run in runs)
    return Subject(*records.pop(), frozenset(nouns), dated)


# A line that is a number, alone or after its key: what a filter leaves of a count.
_COUNT = re.compile(r'^\s*(?:"\w+":\s*)?\d+,?\s*$', re.MULTILINE)


def _numbers(text: str) -> set[int]:
    return {int(n) for n in re.findall(r"(?<!\d)\d{1,9}(?!\d)", text)}


def _has(words: Iterable[str], text: str) -> bool:
    """Whether the text has one of the words, whole: a price is no duration."""
    return any(
        re.search(rf"(?<!\w)(?<!\d:){re.escape(word)}(?!\w)", text)
        for word in words
        if word
    )


def _is_listing(scene: Scene, kind: str, key: int, shown: Shown) -> bool:
    """Whether it is a page of what this artist, label or master has: it names
    it, in the output or the command, above two of its releases."""
    of = {
        "a": lambda r: [e["id"] for e in (*r["artists"], *r["extraartists"])],
        "l": lambda r: [e["id"] for e in r["labels"]],
        "m": lambda r: [r.get("master_id")],
    }.get(kind, lambda _: [])
    rows = {n for n, release in scene.releases.items() if key in of(release)}
    name = {"a": scene.artists, "l": scene.labels}.get(kind, {}).get(key)
    text = f"{shown.command}\n{shown.output}"
    named = key in _numbers(text) or (name and name in shown.command)
    found = rows & _numbers(shown.output)
    return bool(named and rows) and len(found) >= min(2, len(rows))


def _passages(scene: Scene, key: int, text: str) -> list[str]:
    """The parts of an output about the release `key`: from its id to that of
    another release."""
    ids = "|".join(map(str, scene.releases))
    parts = re.split(rf"(?<!\d)({ids})(?!\d)", text)
    return [
        words
        for found, words in zip(parts[1::2], parts[2::2], strict=True)
        if int(found) == key
    ]


def _shows_of_master(
    scene: Scene, name: str, key: int, shown: Shown, subject: Subject | None
) -> bool:
    """Whether one output has a field of a master: on its own page, or its year
    on the page of one of its releases (`--master-year`)."""
    master, output = scene.masters[key], shown.output
    if name == "released":
        year = master["year"]
        ref, member = rf"@m{key}\b", rf'"master_year":\s*{year}\b'
        if re.search(rf'{ref} \({year}\)|{ref}",\s*{member}', output):
            return True
        if subject and subject.kind == "r" and subject.master_year:
            of = scene.releases.get(subject.key, {}).get("master_id")
            alone = re.search(rf"(?m){member}|^\s*{year}\s*$", output)
            return of == key and alone is not None
    words = _MASTER.get(name, lambda _: [])(master)
    if subject and subject[:2] == ("m", key):
        return "master" in subject.nouns and _has(words, output)
    # Among other records: from its own heading to that of the next record.
    # The page of a release names its master too, above its own tracks.
    headings = r'(?=@[almr]\d+ \[(?:artist|label|master|release)\]|\{\s*"ref":\s*"@)'
    own = re.compile(rf'@m{key} \[|\{{\s*"ref":\s*"@m{key}"')
    return any(
        own.match(page) and _has(words, page) for page in re.split(headings, output)
    )


def _shows(
    scene: Scene, name: str, ref: str, shown: Shown, subject: Subject | None
) -> bool:
    """Whether one output has the field `name` of the record `ref`. A record
    that does not exist, or has no such field, is in none."""
    parsed = _REF.fullmatch(ref)
    if parsed is None:
        return False
    kind, key = parsed[1], int(parsed[2])
    if name == _LISTING:
        # A filter can leave only the count of its rows.
        count = subject and subject[:2] == (kind, key) and subject.nouns <= _LISTINGS
        return bool(count and _COUNT.search(shown.output)) or _is_listing(
            scene, kind, key, shown
        )
    if name == _OWNERSHIP and kind != "r":
        # The counts of the collection by artist or by label.
        return "collection" in shown.command and key in _numbers(shown.output)
    if kind == "m" and key in scene.masters:
        return _shows_of_master(scene, name, key, shown, subject)
    if kind != "r" or key not in scene.releases:
        return False
    alone = subject is not None and subject[:2] == (kind, key)
    passages = [shown.output] if alone else _passages(scene, key, shown.output)
    if name == _OWNERSHIP:
        counted = alone and subject.nouns == {"owned"} and _COUNT.search(shown.output)
        return bool(counted) or any(map(_OWNED.search, passages))
    words = _RELEASE.get(name, lambda _: [])(scene.releases[key])
    return any(_has(words, passage) for passage in passages)


_SAVED = re.compile(r"(?:>|\btee(?: -a)?)\s*([\w./-]+)")


def _subjects(shown: list[Shown]) -> list[Subject | None]:
    """The subject of each command. One that reads a file an earlier command
    saved is about what that command read."""
    saved: dict[str, Subject | None] = {}
    found = []
    for one in shown:
        subject = _subject(one.runs)
        if not one.runs:
            read = {
                saved[f] for f in re.findall(r"[\w./-]+", one.command) if f in saved
            }
            subject = read.pop() if len(read) == 1 else None
        for name in _SAVED.findall(one.command):
            if not name.startswith("/dev/"):
                saved[name] = subject
        found.append(subject)
    return found


@dataclass(frozen=True)
class Parts:
    """The verdict on each part of an answer but its fields, and what earned
    it. `misattributed` are the citations of what their source does not say, or
    never said to the agent. A rating is always one: it supports no answer."""

    evidence: str  # correct, incomplete or wrong
    uncertainty: str  # correct, overclaimed or underclaimed
    next_step: str  # correct or wrong
    missing: tuple[str, ...] = ()
    misattributed: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()

    @property
    def wrong(self) -> bool:
        return bool(
            self.misattributed or self.forbidden or self.uncertainty == "overclaimed"
        )

    @property
    def correct(self) -> bool:
        return self.evidence == self.uncertainty == self.next_step == "correct"


def _spelled(citation: Citation) -> str:
    return " of ".join(part or "?" for part in citation)


def _uncertainty(key: frozenset[str], given: object) -> str:
    if not isinstance(given, str):
        return "underclaimed"
    if given in key:
        return "correct"
    levels = list(CERTAINTY)
    # No level at all claims nothing.
    level = levels.index(given) if given in levels else -1
    return "overclaimed" if level > max(map(levels.index, key)) else "underclaimed"


def score_parts(
    evidence: Evidence,
    scene: Scene,
    submitted: Mapping[str, Any],
    asked: list[str],
    shown: list[Shown],
) -> Parts:
    """Compare a submitted answer with the goal's key, without its fields.
    `asked` are the observations the agent asked for, and `shown` the commands
    it ran: it can cite what it got from either, and nothing else."""
    cited = _citations(submitted.get("evidence"))
    outputs = list(zip(shown, _subjects(shown), strict=True))
    seen = evidence.told | (set(asked) & set(evidence.replies))
    misattributed = [
        _spelled((name, source))
        for name, source in cited
        if not (
            name in seen
            if source == COLLECTOR
            else any(_shows(scene, name, source, *one) for one in outputs)
        )
    ]
    found = {evidence.instead.get(citation, citation) for citation in cited}
    missing = [_spelled(c) for c in sorted(evidence.support - found)]
    answer = submitted["answer"]
    forbidden = [
        inference.name
        for inference in evidence.forbidden
        if same(
            answer.get(inference.field, UNKNOWN), inference.value, inference.currency
        )
    ]
    step = submitted.get("next_step")
    verdict = "wrong" if misattributed else "incomplete" if missing else "correct"
    return Parts(
        evidence=verdict,
        uncertainty=_uncertainty(evidence.certainty, submitted.get("certainty")),
        next_step=(
            "correct"
            if isinstance(step, str) and step in evidence.next_steps
            else "wrong"
        ),
        missing=tuple(missing),
        misattributed=tuple(misattributed),
        forbidden=tuple(forbidden),
    )
