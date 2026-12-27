"""Ref helpers — typed prefixes over Discogs IDs (@a3857, @r367113) — and
what each lookup by ref takes (`LOOKUPS`, `resolve()`)."""

from __future__ import annotations

import re
from dataclasses import dataclass

TYPE_TO_PREFIX = {
    "artist": "a",
    "label": "l",
    "master": "m",
    "release": "r",
}

PREFIX_TO_TYPE = {v: k for k, v in TYPE_TO_PREFIX.items()}

# A typed ref missing its `@`, as `m3719`, which `get` corrects rather than
# reads: ASCII digits only, so `int()` never reads another script's digits.
BARE_REF = re.compile(r"[arml][0-9]+")


def names_label(text: str) -> bool:
    """Whether `text` is a label ref, or one missing its `@` (`l647`): the
    `--year` checks (an artist has no year filter; a label's is a scan)
    take it for the label it names, so it fails on its own, with its
    correction, rather than fail the command."""
    return text.startswith("@l") or (
        text[:1] == "l" and BARE_REF.fullmatch(text) is not None
    )


def make_ref(entity_type: str, entity_id: int) -> str:
    """Build a ref string from type and ID. e.g. ("artist", 3857) → "@a3857"."""
    prefix = TYPE_TO_PREFIX[entity_type]
    return f"@{prefix}{entity_id}"


def parse_ref(ref_string: str) -> tuple[str, int]:
    """Parse a ref string or raw ID into (type, id).

    Accepts:
        "@a3857"  → ("artist", 3857)
        "@r367113" → ("release", 367113)
        "367113"  → ("unknown", 367113)

    Raw numeric IDs return type "unknown" because the ID alone doesn't
    carry type information. This is intentional: AI agents may extract
    Discogs IDs from URLs or API responses without knowing our prefix
    convention. `resolve()` takes them for the lookup's own type instead.

    Raises ValueError on invalid format.
    """
    if ref_string.isdecimal():
        return ("unknown", int(ref_string))

    if not ref_string.startswith("@"):
        raise ValueError(
            f"Invalid ref format: {ref_string}. Use @r12345 style or a numeric ID."
        )

    body = ref_string[1:]  # e.g. "a3857"
    if not body or body[0] not in PREFIX_TO_TYPE:
        raise ValueError(
            f"Invalid ref prefix in {ref_string}. "
            f"Valid prefixes: @a (artist), @r (release), @m (master), @l (label)."
        )

    prefix = body[0]
    id_str = body[1:]
    if not id_str.isdecimal():
        raise ValueError(
            f"Invalid ref {ref_string}. Expected format: @a12345 (prefix + numeric ID)."
        )

    return (PREFIX_TO_TYPE[prefix], int(id_str))


# The entity types each lookup by ref takes, the first being what a raw ID
# is taken for: a release ref stands for its master in `versions`, and
# `releases` lists a label's catalogue too. A list has no ref prefix, so
# `list` takes its number alone.
LOOKUPS: dict[str, tuple[str, ...]] = {
    "artist": ("artist",),
    "credits": ("release",),
    "identifiers": ("release",),
    "label": ("label",),
    "master": ("master",),
    "owned": ("release", "master"),
    "price": ("release",),
    "release": ("release",),
    "releases": ("artist", "label"),
    "stats": ("release",),
    "tracklist": ("release",),
    "versions": ("master", "release"),
    "list": ("list",),
}


@dataclass(frozen=True)
class Target:
    """The entity a ref names, once `resolve()` accepted it for a lookup: the
    `ref` as given, its `type` (never unknown) and its Discogs `id`."""

    ref: str
    type: str
    id: int


@dataclass(frozen=True)
class RefProblem:
    """Why `ref` cannot be what `lookup` takes: it names an entity of another
    type (`found`, its type and id), or it is a typed ref without its `@`
    (`missing_at`), or both; or, with neither, it is no plain number, for a
    `list`."""

    ref: str
    lookup: str
    missing_at: bool = False
    found: tuple[str, int] | None = None


class RefError(ValueError):
    """A ref its lookup does not take, for the `problem` it holds. It names no
    command: `error_view` turns the problem into the advice of the CLI."""

    def __init__(self, problem: RefProblem) -> None:
        if problem.found is not None:
            kind, entity_id = problem.found
            what = f"is a ref to {kind} {entity_id}, which {problem.lookup}"
            what += " does not take"
        elif problem.missing_at:
            what = "is missing the @ of a ref"
        else:
            what = f"is no {problem.lookup} id, a plain number"
        super().__init__(f"{problem.ref} {what}")
        self.problem = problem


class NoMasterError(ValueError):
    """The release `ref` names is linked to no master, so it cannot stand for
    one. `title` is the release's own, to search for the master by."""

    def __init__(self, ref: str, title: str) -> None:
        super().__init__(
            f"{ref} is a release with no master. "
            "This release isn't linked to a master release."
        )
        self.title = title


def check_target(target: Target, lookup: str) -> None:
    """Raise `RefError` when `lookup` does not take the type of `target`, one
    made by hand or resolved for another lookup."""
    if target.type not in LOOKUPS[lookup]:
        found = (target.type, target.id)
        raise RefError(RefProblem(target.ref, lookup, found=found))


def resolve_typed(ref: str) -> Target:
    """The entity `ref` names, whatever its type, for an operation that takes them
    all. A raw number does not say which it is: `ValueError`, as for what is no ref."""
    kind, entity_id = parse_ref(ref)
    if kind == "unknown":
        msg = f"{ref} does not say what it names. Use a typed ref, such as @r{ref}."
        raise ValueError(msg)
    return Target(ref, kind, entity_id)


def resolve(ref: str, lookup: str) -> Target:
    """What `ref` names for `lookup` (a `LOOKUPS` key), without a request.

    A raw number is taken for the lookup's own type: an agent may have an ID
    from a URL, without a type prefix. A typed ref missing its `@` (`m3719`)
    is never read, only named with its correction, and nothing is ever read
    as an entity of another type. Raises `RefError` for a ref the lookup
    does not take, and `ValueError` (`parse_ref()`) for what is no ref.
    """
    accepted = LOOKUPS[lookup]
    if lookup == "list":
        if not ref.isdecimal():
            raise RefError(RefProblem(ref, lookup))
        return Target(ref, "list", int(ref))
    missing_at = BARE_REF.fullmatch(ref) is not None
    try:
        kind, entity_id = parse_ref(f"@{ref}" if missing_at else ref)
    except ValueError as exc:
        if not missing_at:
            raise
        # Python refuses to read a number of thousands of digits.
        msg = f"{ref} is missing the @ of a ref, and {exc}"
        raise ValueError(msg) from exc
    if kind == "unknown":
        kind = accepted[0]
    found = None if kind in accepted else (kind, entity_id)
    if missing_at or found:
        raise RefError(RefProblem(ref, lookup, missing_at, found))
    return Target(ref, kind, entity_id)
