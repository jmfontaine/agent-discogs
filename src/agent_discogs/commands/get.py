"""Get command handler: option parsing, flag checks and dispatch by noun.

The handlers of the single-entity nouns live here; `get collection`, `get
wantlist`, `get inventory`, and `get releases` with `get versions` each have
their own module, with the flag checks only they use."""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import signal
import sys
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click
from click.core import ParameterSource
from discogs_sdk import (
    CacheMissError,
    CurrencyCode,
    NotFoundError,
    RequestBudgetExhaustedError,
)

from agent_discogs import account, sanitize, style
from agent_discogs.account import UserFeature, require_user
from agent_discogs.client import Invocation
from agent_discogs.collection import (
    COPY_KINDS,
    COUNT_KEYS,
    copies,
    master_copies,
)
from agent_discogs.commands.continuation import next_page_cmd
from agent_discogs.commands.get_collection import (
    COLLECTION_FILTER_FLAGS,
    COLLECTION_HELP,
    collection_error,
    get_collection,
    get_collection_counts,
    get_collection_groups,
    get_collection_random,
    get_collection_value,
)
from agent_discogs.commands.get_common import (
    CURRENCIES,
    fresh,
    option_flag,
    parse_currency,
    price_error,
)
from agent_discogs.commands.get_help import (
    NounHelp,
    NounOption,
    write_noun_help,
)
from agent_discogs.commands.get_inventory import (
    INVENTORY_HELP,
    get_inventory,
    inventory_cap_error,
    inventory_error,
)
from agent_discogs.commands.get_releases import (
    RELEASES_HELP,
    VERSIONS_HELP,
    artist_year_error,
    get_releases,
    get_versions,
    releases_error,
    versions_error,
    versions_scan,
)
from agent_discogs.commands.get_wantlist import (
    WANTLIST_HELP,
    get_wantlist,
    wantlist_error,
)
from agent_discogs.config import RELEASE_TYPES
from agent_discogs.error_view import (
    JSON_ERROR_HELP,
    describe,
    error_document,
    fail,
    format_error,
)
from agent_discogs.errors import Entity, classify
from agent_discogs.formatting import (
    format_artist,
    format_budget_stop,
    format_credits,
    format_identifiers,
    format_label,
    format_list,
    format_lists,
    format_master,
    format_owned,
    format_owned_master,
    format_price_guide,
    format_release,
    format_stats,
    format_tracklist,
)
from agent_discogs.inventory import GRADES, grade
from agent_discogs.json_output import Mode, dump, dump_line, full_dump
from agent_discogs.pagination import (
    DEFAULT_LIMIT,
    ScanStop,
    fetch_page,
    max_requests_error,
    paging_error,
    parse_cursor,
)
from agent_discogs.projections import (
    RELEASE_GROUPS,
    drop_empty,
    project_artist,
    project_credits,
    project_identifiers,
    project_label,
    project_list,
    project_list_summary,
    project_master,
    project_price,
    project_release,
    project_stats,
    project_tracklist,
)
from agent_discogs.refs import BARE_REF, make_ref, names_label, parse_ref
from agent_discogs.rows import iter_tracks, known_year
from agent_discogs.runfile import Run, RunFileError, open_run
from agent_discogs.wantlist import market_of

# Which entity type each noun expects
NOUN_EXPECTED_TYPE = {
    "artist": "artist",
    "credits": "release",
    "identifiers": "release",
    "label": "label",
    "master": "master",
    "owned": "release",
    "price": "release",
    "release": "release",
    "releases": "artist",
    "stats": "release",
    "tracklist": "release",
    "versions": "master",
}

NOUN_ALIASES = {"ids": "identifiers"}

# Nouns that take another entity type besides the one they expect, named in
# the error for any other: `get owned @m...` checks any pressing of a master.
NOUN_ALSO_ACCEPTS = {"owned": "master"}

# Nouns whose ref is a bare Discogs id of something with no ref prefix.
ID_NOUNS = ("list",)

# Nouns that take a Discogs username in place of a ref.
USERNAME_NOUNS = ("inventory",)

# Nouns about the user behind the credentials, which take no ref.
REFLESS_NOUNS = ("collection", "lists", "wantlist")

# Nouns that print one document, so they take none of the streaming flags.
ONE_DOCUMENT_NOUNS = (*USERNAME_NOUNS, *REFLESS_NOUNS)
_STREAMING = frozenset({"jsonl", "progress", "resume"})

GET_NOUNS = [
    *NOUN_EXPECTED_TYPE,
    *ID_NOUNS,
    *USERNAME_NOUNS,
    *REFLESS_NOUNS,
    *NOUN_ALIASES,
]


def _complete_currency(
    _ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    """Tab offers the currency codes, uppercase, matching what was typed in
    any case."""
    return [c for c in CURRENCIES if c.startswith(incomplete.upper())]


def _complete_grade(
    _ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    """Tab offers the grades' short codes, best first, matching what was
    typed in any case."""
    return [c for c in GRADES.values() if c.startswith(incomplete.upper())]


def _resolve_ref(ref_string: str, noun: str) -> tuple[str, int]:
    """Parse a ref or raw ID, validating type against noun expectation.

    Returns (entity_type, entity_id).
    Raises ValueError with helpful message on mismatch.

    When a raw numeric ID is given, parse_ref returns type "unknown".
    We skip type validation in that case and trust the noun to determine
    the entity type (e.g. "get release 367113" treats 367113 as a release).
    This accommodates AI agents that pass raw Discogs IDs without our
    typed-prefix convention.
    """
    if noun in ID_NOUNS:
        if not ref_string.isdecimal():
            raise ValueError(
                f"get {noun} takes a {noun} id, a plain number such as 123 "
                f"({ref_string!r} given): {noun}s have no ref prefix."
            )
        return noun, int(ref_string)

    if BARE_REF.fullmatch(ref_string):
        # A typed ref without its `@` (m3719): suggest the ref, never read
        # the number as the noun's own id.
        typed = f"@{ref_string}"
        try:
            _resolve_ref(typed, noun)
        except ValueError as exc:
            msg = f"{ref_string} is missing the @ of a ref, and {exc}"
            raise ValueError(msg) from exc
        raise ValueError(
            f"{ref_string} is missing the @ of a ref: use {typed} with 'get {noun}'."
        )

    entity_type, entity_id = parse_ref(ref_string)

    expected = NOUN_EXPECTED_TYPE.get(noun)
    if entity_type == "unknown" or expected is None:
        return entity_type, entity_id

    also = NOUN_ALSO_ACCEPTS.get(noun)
    if entity_type not in (expected, also):
        # Smart resolution: versions with a release ref
        if noun == "versions" and entity_type == "release":
            return entity_type, entity_id
        # A label has a catalogue too: `get releases @l647`.
        if noun == "releases" and entity_type == "label":
            return entity_type, entity_id

        def _a(word: str) -> str:
            return f"an {word}" if word[0] in "aeiou" else f"a {word}"

        accepted = _a(expected) + ("" if also is None else f" or {_a(also)}")
        kinds = expected + ("" if also is None else f" or {also}")
        if entity_type == "master" and expected == "release":
            # Never the master's number as a release id: its releases.
            advice = (
                f"List its releases with 'agent-discogs get versions "
                f"{make_ref('master', entity_id)}' and pass one release ref."
            )
        else:
            advice = f"Use {_a(kinds)} ref or ID with 'get {noun}'."
        raise ValueError(f"{ref_string} is {_a(entity_type)}, not {accepted}. {advice}")

    return entity_type, entity_id


def _get_artist(invocation: Invocation, entity_id: int, mode: Mode) -> Any:
    artist = invocation.client().artists.get(entity_id)
    if mode.json:
        return mode.entity(artist, project_artist)
    return format_artist(artist)


def _get_credits(invocation: Invocation, entity_id: int, mode: Mode) -> Any:
    release = invocation.client().releases.get(entity_id)
    if mode.full:
        return {
            "credits": [full_dump(c) for c in release.extra_artists or []],
            "track_credits": [
                {
                    "position": track.position,
                    "title": track.title,
                    "extra_artists": [full_dump(c) for c in track.extra_artists],
                }
                for track in iter_tracks(release.tracklist)
                if track.extra_artists
            ],
        }
    if mode.json:
        return drop_empty(
            {"ref": make_ref("release", entity_id), "credits": project_credits(release)}
        )
    return format_credits(release)


def _get_identifiers(invocation: Invocation, entity_id: int, mode: Mode) -> Any:
    release = invocation.client().releases.get(entity_id)
    if mode.full:
        return {"identifiers": [full_dump(i) for i in release.identifiers or []]}
    if mode.json:
        return drop_empty(
            {
                "ref": make_ref("release", entity_id),
                "identifiers": project_identifiers(release),
            }
        )
    return format_identifiers(release)


def _get_label(invocation: Invocation, entity_id: int, mode: Mode) -> Any:
    label = invocation.client().labels.get(entity_id)
    if mode.json:
        return mode.entity(label, project_label)
    return format_label(label)


def _get_master(invocation: Invocation, entity_id: int, mode: Mode) -> Any:
    master = invocation.client().masters.get(entity_id)
    if mode.json:
        return mode.entity(master, project_master)
    return format_master(master)


def _get_owned(
    invocation: Invocation, entity_type: str, entity_id: int, mode: Mode
) -> Any:
    """The user's copies of one release, with their folder names, or of any
    release of a master. `--full` gives the collection instances, which name
    their folders by id, so it never asks for the folder list."""
    if entity_type == "master":
        return _get_owned_master(invocation, entity_id, mode)
    found = copies(invocation, entity_id, folders=not mode.full)
    if mode.full:
        return {"instances": [full_dump(i) for i in found.instances]}
    if mode.json:
        return drop_empty(
            {
                "ref": make_ref("release", entity_id),
                "owned": found.count,
                "folders": found.folders,
            }
        )
    return format_owned(entity_id, found)


def _get_owned_master(invocation: Invocation, master_id: int, mode: Mode) -> Any:
    """The user's copies of any release of a master, from one read of the
    whole collection; every document carries the read's `collection` object,
    and `owned` stays `null` when the part read holds no copy."""
    found = master_copies(invocation, master_id, folders=not mode.full)
    collection = found.ownership.document()
    if mode.full:
        return {
            "instances": [full_dump(r) for r in found.records],
            "collection": collection,
        }
    if mode.json:
        document: dict[str, Any] = {
            "ref": make_ref("master", master_id),
            "owned": found.owned,
        }
        if found.releases:
            document["releases"] = [
                drop_empty(
                    {
                        "ref": make_ref("release", release_id),
                        "owned": count,
                        "folders": folders,
                    }
                )
                for release_id, count, folders in found.releases
            ]
        document["collection"] = collection
        return document
    return format_owned_master(master_id, found)


def _get_list(invocation: Invocation, entity_id: int, mode: Mode) -> Any:
    """One list, every item in one response."""
    found = invocation.client().lists.get(entity_id)
    if mode.json:
        return mode.entity(found, project_list)
    return format_list(found)


def _get_lists(
    invocation: Invocation, *, page: int | None, limit: int, mode: Mode
) -> Any:
    """The user's own lists, private ones included, server-side pages."""
    # The username, before the listing, as for the wantlist.
    user = account.user(invocation)
    result = fetch_page(user.lists.list, page=page or 1, per_page=limit)
    if mode.json:
        return mode.page(result, project_list_summary)
    return format_lists(
        result.items,
        account.username(invocation),
        result.page,
        result.total_items,
        next_page_cmd(["get", "lists"], result, limit=limit),
    )


def _get_price(invocation: Invocation, entity_id: int, mode: Mode) -> Any:
    release = invocation.client().releases.get(entity_id)
    price_suggestions = release.price_suggestions.get()
    marketplace_stats = release.marketplace_stats.get()
    if mode.full:
        return {
            **full_dump(price_suggestions),
            "marketplace_stats": full_dump(marketplace_stats),
        }
    if mode.json:
        return project_price(release, price_suggestions, marketplace_stats)
    return format_price_guide(release, price_suggestions, marketplace_stats)


def _get_release(
    invocation: Invocation,
    entity_id: int,
    *,
    verbose: bool,
    include: tuple[str, ...],
    compact: bool,
    master_year: bool,
    mode: Mode,
) -> Any:
    release = invocation.client().releases.get(entity_id)
    # The release is read first: one that fails sends no master request.
    master_id = release.master_id if master_year else None
    year: int | str | None = None
    miss: CacheMissError | NotFoundError | None = None
    if master_id:
        try:
            # A lazy proxy: reading a field sends the one request, the one
            # `get master` sends. A miss or a deleted master leaves the release
            # whole; any other failure fails the ref.
            year = known_year(invocation.client().masters.get(master_id).year)
        except (CacheMissError, NotFoundError) as exc:
            miss = exc
    failure = None
    if miss is not None and master_id:
        entity = Entity("master", make_ref("master", master_id))
        failure = classify(invocation, miss, entity)
    error = None if failure is None else error_document(failure)
    if mode.full:
        extra = {"master_year": year, "master_year_error": error}
        return {**full_dump(release), **drop_empty(extra)}
    if mode.json:
        return mode.entity(
            release,
            lambda r: project_release(
                r,
                include=RELEASE_GROUPS if verbose else include,
                compact=compact,
                master_year=year,
                master_year_error=error,
            ),
        )
    return format_release(
        release,
        verbose=verbose,
        compact=compact,
        master_year=year,
        master_error=None if failure is None else describe(failure).message,
    )


def _get_stats(
    invocation: Invocation, entity_id: int, *, currency: CurrencyCode | None, mode: Mode
) -> Any:
    """A release's community numbers, from its record, and its Marketplace
    numbers, from its stats, which name the currency Discogs priced them in
    (`currency`, sent as `curr_abbr`, else the account's). Two requests,
    the release first: one that does not exist sends no stats request, and
    a failure of either fails the ref rather than print half the numbers."""
    release = invocation.client().releases.get(entity_id)
    # Reading a field of a lazy proxy sends its request: the release first.
    _ = release.title
    stats = release.marketplace_stats.get(curr_abbr=currency)
    market = market_of(stats)
    if mode.full:
        return {"release": full_dump(release), "marketplace_stats": full_dump(stats)}
    if mode.json:
        return project_stats(release, market, blocked=bool(stats.blocked_from_sale))
    return format_stats(release, market)


def _get_tracklist(invocation: Invocation, entity_id: int, mode: Mode) -> Any:
    release = invocation.client().releases.get(entity_id)
    if mode.full:
        return {"tracklist": [full_dump(t) for t in release.tracklist or []]}
    if mode.json:
        return project_tracklist(release)
    return format_tracklist(release)


SORT_KEYS: dict[str, tuple[str, ...]] = {
    "releases": ("year", "title", "format"),
    "versions": ("released", "title", "format", "label", "catno", "country"),
    "collection": (
        "label",
        "artist",
        "title",
        "catno",
        "format",
        "rating",
        "added",
        "year",
    ),
    "inventory": ("listed", "price", "item", "artist", "label", "catno"),
}


def _complete_sort(
    ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    """Tab offers the noun's sort keys, or before a noun every key some noun
    takes. A noun without --sort gets none."""
    # After `--sort ` click stops parsing at the option awaiting its value, so
    # the words typed before it, noun first, are left unconverted in ctx.args;
    # after `--sort=` (one word in zsh and fish) they parse, into ctx.params.
    noun = ctx.params.get("noun") or next(iter(ctx.args), None)
    if noun is None:
        keys = list(dict.fromkeys(k for ks in SORT_KEYS.values() for k in ks))
    else:
        keys = list(SORT_KEYS.get(noun, ()))
    return [k for k in keys if k.startswith(incomplete)]


# Which `get` options each noun takes, by click parameter name, besides the
# output flags (--json, --jsonl, --full, --progress, in `_JSON_OPTIONS`).
# Every noun that takes refs takes --max-requests. The per-ref nuances of
# `releases` (--role and --sort need an artist, --year a label) are checked
# in _flag_error.
NOUN_OPTIONS: dict[str, frozenset[str]] = {
    **dict.fromkeys(
        (
            "artist",
            "credits",
            "identifiers",
            "label",
            "list",
            "master",
            "owned",
            "price",
            "tracklist",
        ),
        frozenset({"max_requests"}),
    ),
    "collection": frozenset(
        {
            "after",
            "artist",
            "artist_ref",
            "count_by",
            "desc",
            "distinct",
            "duplicates",
            "fields",
            "folder",
            "format_",
            "genre",
            "label",
            "limit",
            "max_requests",
            "page",
            "random_",
            "release_type",
            "sort",
            "style_",
            "title",
            "top",
            "value",
            "year",
        },
    ),
    "lists": frozenset({"limit", "page"}),
    "inventory": frozenset(
        {
            "after",
            "condition",
            "currency",
            "desc",
            "in_wantlist",
            "limit",
            "max_price",
            "max_requests",
            "owned",
            "page",
            "ships_from",
            "sleeve",
            "sort",
        },
    ),
    "release": frozenset(
        {"compact", "include", "master_year", "max_requests", "verbose"}
    ),
    "releases": frozenset(
        {
            "after",
            "desc",
            "limit",
            "max_requests",
            "owned",
            "page",
            "role",
            "sort",
            "wanted",
            "year",
        },
    ),
    "stats": frozenset({"currency", "max_requests"}),
    "versions": frozenset(
        {
            "after",
            "country",
            "currency",
            "desc",
            "format_",
            "label",
            "limit",
            "market",
            "max_requests",
            "owned",
            "page",
            "release_type",
            "sort",
            "wanted",
            "year",
        },
    ),
    "wantlist": frozenset(
        {
            "after",
            "currency",
            "for_sale",
            "limit",
            "max_price",
            "max_requests",
            "page",
        },
    ),
}

_RELEASE_REF = (
    "REF is a release: its ref (@r847868) or raw ID. A master fails: get versions "
    "lists its releases."
)

# What `get <noun> --help` says besides the options, for every noun. The nouns
# with their own module keep it there, next to their checks.
NOUN_HELP: dict[str, NounHelp] = {
    "artist": NounHelp(
        "An artist: profile, sites, members past and present.",
        "REF is an artist: its ref (@a3857) or raw ID.",
        ("agent-discogs get artist @a3857",),
    ),
    "collection": COLLECTION_HELP,
    "credits": NounHelp(
        "Who worked on a release, and on which tracks, with their roles.",
        _RELEASE_REF,
        ("agent-discogs get credits @r847868",),
    ),
    "identifiers": NounHelp(
        "A release's barcodes, matrix and runout etchings, label codes and rights "
        "societies. ids is the same noun.",
        _RELEASE_REF,
        ("agent-discogs get identifiers @r847868 @r352665",),
    ),
    "inventory": INVENTORY_HELP,
    "label": NounHelp(
        "A label: profile, sites, parent label, sub-labels.",
        "REF is a label: its ref (@l647) or raw ID.",
        ("agent-discogs get label @l647",),
    ),
    "list": NounHelp(
        "The items of one Discogs list, with their comments.",
        "REF is the number get lists prints: a list has no @ ref.",
        ("agent-discogs get list 123",),
    ),
    "lists": NounHelp(
        "Your own Discogs lists, private ones included, with their numbers.",
        "It takes no REF. Needs a user token or OAuth.",
        ("agent-discogs get lists --limit 20",),
        metavar="",
    ),
    "master": NounHelp(
        "An album: artists, year, genres, main release, copies for sale, tracklist.",
        "REF is a master: its ref (@m3719) or raw ID.",
        ("agent-discogs get master @m3719",),
    ),
    "owned": NounHelp(
        "Whether you own a release, or any release of a master, with the number "
        "of copies and their folders.",
        "REF is a release (@r847868) or a master (@m3719); a raw ID is a release. "
        "Needs a user token or OAuth.",
        ("agent-discogs get owned @r847868 @m3719",),
    ),
    "price": NounHelp(
        "Discogs' suggested price per condition, the copies for sale and the "
        "lowest price.",
        f"{_RELEASE_REF} The account needs seller settings; get stats does not.",
        ("agent-discogs get price @r847868",),
    ),
    "release": NounHelp(
        "One pressing: artists, first label (every label with --json), format, "
        "country, date, community and Marketplace counts, tracklist.",
        _RELEASE_REF,
        (
            "agent-discogs get release @r847868 -v",
            "agent-discogs get release @r847868 @r352665 --compact",
        ),
        ("--include needs --json or --jsonl, and goes with neither -v nor --full.",),
    ),
    "releases": RELEASES_HELP,
    "stats": NounHelp(
        "How many people have or want a release, its rating, the copies for sale "
        "and the lowest price.",
        _RELEASE_REF,
        ("agent-discogs get stats @r847868 @r352665 --currency EUR",),
    ),
    "tracklist": NounHelp(
        "Only the tracklist of a release. agent-discogs tracks is the same.",
        _RELEASE_REF,
        ("agent-discogs get tracklist @r847868",),
    ),
    "versions": VERSIONS_HELP,
    "wantlist": WANTLIST_HELP,
}

NOUN_SPECIFIC_OPTIONS: frozenset[str] = frozenset().union(*NOUN_OPTIONS.values())


@dataclass(frozen=True)
class GetOptions:
    """Every option of `get` but the output flags (`_JSON_OPTIONS`), under click's
    parameter names and with click's defaults, plus `explicit`, the
    noun-specific options the user supplied (`_explicit_options()`). `get`
    builds it once from what click hands over; the `tracks` and `price`
    shortcuts give it their one option, `--max-requests`. It
    travels as `options` through `_flag_error()`, `_dispatch()` and
    `_run_one()`, while the noun handlers and validators keep narrow keyword
    signatures. A new flag is its click declaration, a field here (a test
    compares the two, names and defaults), an entry in `NOUN_OPTIONS` (a test
    checks that the table names every field but `explicit` and nothing else),
    and the validator and handler calls that use it. `format_` and `style_`
    avoid the builtin and the `style` module this file imports."""

    after: str | None = None
    artist: str | None = None
    artist_ref: str | None = None
    compact: bool = False
    condition: str | None = None
    count_by: str | None = None
    country: str | None = None
    currency: str | None = None
    desc: bool = False
    distinct: str | None = None
    duplicates: str | None = None
    fields: bool = False
    folder: str | None = None
    for_sale: bool = False
    format_: str | None = None
    genre: str | None = None
    in_wantlist: bool = False
    include: tuple[str, ...] = ()
    label: str | None = None
    limit: int = DEFAULT_LIMIT
    market: bool = False
    master_year: bool = False
    max_price: float | None = None
    max_requests: int | None = None
    owned: bool = False
    page: int | None = None
    random_: int | None = None
    release_type: str = "all"
    role: str | None = None
    ships_from: str | None = None
    sleeve: str | None = None
    sort: str | None = None
    style_: str | None = None
    title: str | None = None
    top: int | None = None
    value: bool = False
    verbose: bool = False
    wanted: bool = False
    year: str | None = None
    explicit: frozenset[str] = frozenset()

    @functools.cached_property
    def collection_filters(self) -> dict[str, str]:
        """The `get collection` filters given, by flag name, in the order the
        header and the continuation repeat them. `--release-type all` is no
        filter."""
        release_type = None if self.release_type == "all" else self.release_type
        return {
            key: value
            for key, value in (
                ("release-type", release_type),
                ("format", self.format_),
                ("genre", self.genre),
                ("style", self.style_),
                ("year", self.year),
                ("label", self.label),
                ("artist", self.artist),
                ("artist-ref", self.artist_ref),
                ("title", self.title),
            )
            if value is not None
        }

    @functools.cached_property
    def currency_code(self) -> CurrencyCode | None:
        """The currency `--currency` names, None without one. Read only after
        `_flag_error()` has rejected an unknown code."""
        return parse_currency(self.currency) if self.currency else None

    @functools.cached_property
    def condition_grade(self) -> str | None:
        """The Discogs name of the `--condition` grade, None without one."""
        return grade(self.condition) if self.condition else None

    @functools.cached_property
    def sleeve_grade(self) -> str | None:
        """The Discogs name of the `--sleeve` grade, None without one."""
        return grade(self.sleeve) if self.sleeve else None


def _explicit_options() -> frozenset[str]:
    """The noun-specific options the user supplied, by parameter name.

    Uses click's parameter source rather than the value, so an explicit value
    equal to the default (`--limit 5`) still counts as supplied.
    """
    ctx = click.get_current_context()
    defaults = (None, ParameterSource.DEFAULT, ParameterSource.DEFAULT_MAP)
    return frozenset(
        name
        for name in NOUN_SPECIFIC_OPTIONS
        if ctx.get_parameter_source(name) not in defaults
    )


def _noun_error(
    noun: str, refs: tuple[str, ...], options: GetOptions, mode: Mode
) -> str | None:
    """What the noun's own validator rejects, checked before the flags every
    listing shares: each lives in the noun's module, next to its handler."""
    if noun == "lists" and refs:
        return (
            "get lists takes no ref: it lists your own lists. "
            "Open one with get list ID."
        )
    if noun == "inventory":
        return inventory_error(
            refs,
            explicit=options.explicit,
            condition=options.condition,
            sleeve=options.sleeve,
            ships_from=options.ships_from,
            max_price=options.max_price,
            currency=options.currency,
        )
    if noun == "versions":
        return versions_error(options.currency, market=options.market)
    if noun == "stats":
        return price_error(None, options.currency)
    if noun == "wantlist":
        return wantlist_error(
            refs,
            for_sale=options.for_sale,
            max_price=options.max_price,
            currency=options.currency,
            max_requests=options.max_requests,
        )
    if noun == "collection":
        return collection_error(
            refs,
            explicit=options.explicit,
            filters=options.collection_filters,
            folder=options.folder,
            max_requests=options.max_requests,
            count_by=options.count_by,
            distinct=options.distinct,
            duplicates=options.duplicates,
            random_=options.random_,
            top=options.top,
            full=mode.full,
        )
    return None


def _include_error(options: GetOptions, mode: Mode) -> str | None:
    if not mode.json:
        return (
            "--include picks parts of the JSON document: it needs --json or "
            "--jsonl. As text, -v prints the notes, credits, identifiers and "
            "companies."
        )
    given = [f for f, on in (("-v", options.verbose), ("--full", mode.full)) if on]
    if given:
        return (
            f"--include does not go with {' or '.join(given)}: -v adds every "
            f"group, and --full prints the complete record. Drop "
            f"{' and '.join(given)}, or drop --include."
        )
    return None


def _flag_error(
    noun: str, refs: tuple[str, ...], options: GetOptions, mode: Mode
) -> str | None:
    """Reject flag combinations that make no sense for this noun.

    Checked before any API call so a bad flag never costs a request or gets
    masked by an auth/network failure. Client-side filtered listings (which
    page by cursor, not by number) are `releases --role` on an artist,
    `releases --year` on a label, `versions --release-type official` (or
    `unofficial` with `--format`), `collection` with a filter, `wantlist
    --for-sale` and `inventory` with any of its filters. `--max-requests`
    caps the whole command on every noun that takes refs, however many it is
    given; on the other nouns it is accepted only where something scans
    (their own checks). It is at least 1 (`pagination.max_requests_error()`).
    """
    noun_error = _noun_error(noun, refs, options, mode)
    if noun_error:
        return noun_error
    explicit, after, max_requests = (
        options.explicit,
        options.after,
        options.max_requests,
    )
    # `l647` counts as the label it names, so it fails alone with its
    # correction rather than fail a `--year` scan flag.
    label_refs = noun == "releases" and any(names_label(r) for r in refs)
    inventory_filters = (
        options.condition,
        options.sleeve,
        options.ships_from,
        options.max_price,
    )
    filtered = (
        (
            noun == "releases"
            and ("role" in explicit or (label_refs and "year" in explicit))
        )
        or (
            noun == "versions"
            and versions_scan(options.release_type, by_format="format_" in explicit)
        )
        or (noun == "wantlist" and options.for_sale)
        or (noun == "collection" and bool(options.collection_filters))
        or (
            noun == "inventory"
            and (options.in_wantlist or any(f is not None for f in inventory_filters))
        )
    )
    if after is not None and not filtered:
        return (
            "--after only continues a client-side filtered listing "
            "(get releases --role, get releases @l... --year, get versions "
            "--release-type official or unofficial with --format, get "
            f"collection with {COLLECTION_FILTER_FLAGS}, "
            "get wantlist --for-sale, or get inventory with --condition, --sleeve, "
            "--ships-from, --max-price or --in-wantlist). This command pages "
            "server-side or is not paginated; use --page where applicable."
        )
    if after is not None and len(refs) > 1:
        return (
            "--after continues one listing, so it takes exactly one ref "
            f"({len(refs)} given)."
        )
    if max_requests is not None and noun == "inventory":
        uncapped = inventory_cap_error(scans=filtered, owned=options.owned)
        if uncapped:
            return uncapped
    if filtered and options.page is not None:
        return (
            "--page is not available while results are filtered client-side "
            "(--role, --year on a label catalogue, --release-type official or "
            "unofficial with --format on versions, a get collection filter "
            "(--folder alone pages), "
            "--for-sale, or a get inventory filter). Use the Next page / "
            "Continue scan command from the previous output."
        )
    if after is not None:
        try:
            parse_cursor(after)
        except ValueError as exc:
            return str(exc)
    accepted = NOUN_OPTIONS[noun]
    rejected = sorted(option_flag(name) for name in explicit - accepted)
    if rejected:
        verb = "does" if len(rejected) == 1 else "do"
        takes = ", ".join(sorted(option_flag(name) for name in accepted))
        return (
            f"{', '.join(rejected)} {verb} not apply to 'get {noun}'. "
            f"'get {noun}' takes {takes}."
        )
    if options.include:
        bad_include = _include_error(options, mode)
        if bad_include:
            return bad_include
    # After the applicability check, so a flag the noun does not take is
    # reported as such rather than as out of range.
    bad_paging = paging_error(options.limit, options.page)
    if bad_paging:
        return bad_paging
    bad_cap = max_requests_error(max_requests)
    if bad_cap:
        return bad_cap
    if noun == "releases":
        artist_year = artist_year_error(refs, explicit=explicit)
        if artist_year:
            return artist_year
    if options.desc and "sort" not in explicit:
        return "--desc needs --sort <key>."
    if "sort" in explicit and options.sort not in SORT_KEYS[noun]:
        keys = ", ".join(SORT_KEYS[noun])
        return f"--sort {options.sort!r} is not valid for 'get {noun}'. Keys: {keys}."
    if noun in ("releases", "versions"):
        return releases_error(
            noun,
            refs,
            explicit=explicit,
            role=options.role,
            year=options.year,
            country=options.country,
            format_=options.format_,
            label=options.label,
        )
    return None


def _mode(
    invocation: Invocation,
    noun: str,
    json_output: bool,
    full: bool,
    jsonl: bool,
    progress: bool,
    resume: Path | None,
) -> Mode:
    """`--json` and `--jsonl` are two output formats; `--full` shapes either,
    `--progress` reports `--jsonl` records and `--resume` keeps them, so each
    needs its format.
    `--jsonl` writes one record per ref of a noun that accepts several, so
    the nouns that print one document (no ref, or a seller's username) take
    neither it nor `--progress`. Say so up front, before any request.
    `--full` alone keeps the message it had before `--jsonl` existed, which
    its callers may match."""
    if (jsonl or progress) and noun in ONE_DOCUMENT_NOUNS:
        takes = "a seller's username" if noun in USERNAME_NOUNS else "no ref"
        message = (
            "--jsonl and --progress need a command that accepts several refs, "
            f"and 'get {noun}' takes {takes}: use --json."
        )
        fail(invocation, ValueError(message), json_output=json_output or jsonl)
    if json_output and jsonl:
        message = "--json and --jsonl are two output formats: pass one."
        fail(invocation, ValueError(message), json_output=True)
    if full and not (json_output or jsonl):
        fail(invocation, ValueError("--full requires --json."), json_output=False)
    if progress and not jsonl:
        fail(
            invocation,
            ValueError("--progress requires --jsonl."),
            json_output=json_output,
        )
    if resume and not jsonl:
        fail(
            invocation,
            ValueError("--resume requires --jsonl."),
            json_output=json_output,
        )
    return Mode(json=json_output or jsonl, full=full, lines=jsonl)


def _run_one(
    invocation: Invocation, noun: str, ref: str, options: GetOptions, mode: Mode
) -> tuple[Any, bool]:
    """One noun for one ref: text, or the JSON document, and whether it
    reports a failure of its own (a `get versions --market` row not cached)."""
    entity_type, entity_id = _resolve_ref(ref, noun)

    if noun == "versions":
        return get_versions(
            invocation,
            entity_type,
            entity_id,
            ref,
            page=options.page,
            limit=options.limit,
            country=options.country,
            format=options.format_,
            label=options.label,
            year=options.year,
            sort=options.sort,
            desc=options.desc,
            release_type=options.release_type,
            after=options.after,
            owned=options.owned,
            wanted=options.wanted,
            market=options.market,
            currency=options.currency_code,
            max_requests=options.max_requests,
            mode=mode,
        )
    if noun == "artist":
        return _get_artist(invocation, entity_id, mode), False
    if noun == "credits":
        return _get_credits(invocation, entity_id, mode), False
    if noun == "identifiers":
        return _get_identifiers(invocation, entity_id, mode), False
    if noun == "master":
        return _get_master(invocation, entity_id, mode), False
    if noun == "label":
        return _get_label(invocation, entity_id, mode), False
    if noun == "list":
        return _get_list(invocation, entity_id, mode), False
    if noun == "owned":
        return _get_owned(invocation, entity_type, entity_id, mode), False
    if noun == "price":
        return _get_price(invocation, entity_id, mode), False
    if noun == "release":
        output = _get_release(
            invocation,
            entity_id,
            verbose=options.verbose,
            include=options.include,
            compact=options.compact,
            master_year=options.master_year,
            mode=mode,
        )
        return output, False
    if noun == "releases":
        output = get_releases(
            invocation,
            entity_type,
            entity_id,
            page=options.page,
            after=options.after,
            limit=options.limit,
            role=options.role,
            year=options.year,
            sort=options.sort,
            desc=options.desc,
            max_requests=options.max_requests,
            owned=options.owned,
            wanted=options.wanted,
            mode=mode,
        )
        return output, False
    if noun == "stats":
        output = _get_stats(
            invocation, entity_id, currency=options.currency_code, mode=mode
        )
        return output, False
    return _get_tracklist(invocation, entity_id, mode), False


def _budget(
    invocation: Invocation, max_requests: int | None
) -> contextlib.AbstractContextManager[object]:
    """The `--max-requests` budget shared by every ref of the command: the
    SDK counts each send against it and refuses the one past it
    (`RequestBudgetExhaustedError`), so no request, a header or a shared
    lookup included, can exceed it. Cache hits cost nothing."""
    if max_requests is None:
        return contextlib.nullcontext()
    return invocation.client().request_budget(max_requests)


def _budget_stop(position: int, ref: str) -> dict[str, Any]:
    """What `--json` says of the input the budget stopped at, beside the
    keys of the document when its listing was read in part."""
    stop = ScanStop("max_requests").document()
    return {"position": position, "ref": ref, **stop}


# The objects in which a ref noun's JSON document reports a read that
# stopped short (`ScanStop.document()`), in the order they are read.
_STOP_KEYS = {
    "releases": ("pagination",),
    "versions": ("pagination", "market_read"),
    "owned": ("collection",),
}


def _stop_reason(noun: str, document: Any) -> str | None:
    """Why the read behind a noun's JSON document stopped short, from the
    objects the CLI itself adds (`_STOP_KEYS`), never from Discogs data.
    Each of those nouns' documents is an object."""
    for key in _STOP_KEYS.get(noun, ()):
        value = document.get(key)
        if isinstance(value, dict) and "stop_reason" in value:
            return value["stop_reason"]
    return None


def _record(
    invocation: Invocation,
    noun: str,
    ref: str,
    position: int,
    options: GetOptions,
    mode: Mode,
) -> tuple[dict[str, Any], bool]:
    """The `--jsonl` record of one ref, and whether it fails the command:
    `result` with the ref's `--json` document; `incomplete` with it when its
    read stopped short (the document's own `stop_reason`, or `cache_miss`
    for a `get versions --market` row not cached, which fails the command
    as with `--json`), and without it when `--max-requests` ran out before
    there was one; `error` with the error object of a `--json` list."""
    record: dict[str, Any] = {"kind": "result", "position": position, "ref": ref}
    try:
        document, missed = _run_one(invocation, noun, ref, options, mode)
    except RequestBudgetExhaustedError:
        record.update(_budget_stop(position, ref), kind="incomplete")
        return record, False
    except Exception as e:  # noqa: BLE001
        record.update(
            kind="error",
            error=error_document(classify(invocation, e, Entity(noun, ref))),
        )
        return record, True
    stop = _stop_reason(noun, document) or ("cache_miss" if missed else None)
    if stop is not None:
        record.update(kind="incomplete", stop_reason=stop)
    if invocation.trace.refused:
        record.update(_budget_stop(position, ref), kind="incomplete")
    record["result"] = document
    return record, missed


def _report(record: dict[str, Any], total: int) -> None:
    """The `--progress` line of a record, on stderr: its position, its ref
    as one display line, its kind and, for an error or a stop, why."""
    why = record["error"]["code"] if "error" in record else record.get("stop_reason")
    print(
        f"progress {record['position']}/{total} {sanitize.line(record['ref'])}: "
        + record["kind"]
        + (f" ({why})" if why else ""),
        file=sys.stderr,
        flush=True,
    )


@contextlib.contextmanager
def _interrupt_deferred() -> Generator[None]:
    """Hold Ctrl-C (SIGINT) off until the block ends, so a `--jsonl` record
    is written whole and counted as done, or not at all. A Ctrl-C during the
    block is noted by a handler of its own, and handed to the handler it
    replaced as the block ends (the default one raises KeyboardInterrupt).
    A Python signal handler runs on every platform, where a signal mask
    would not (Windows)."""
    caught: list[bool] = []
    previous = signal.signal(signal.SIGINT, lambda *_: caught.append(True))
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)
        if caught and callable(previous):
            previous(signal.SIGINT, None)
        elif caught and previous == signal.SIG_DFL:
            signal.raise_signal(signal.SIGINT)


def _write_interrupted(pending: list[tuple[int, str]]) -> None:
    """After a Ctrl-C, an `incomplete` record for each input not done, with
    `stop_reason` `interrupted`."""
    with _interrupt_deferred():
        for position, ref in pending:
            dump_line(
                {
                    "kind": "incomplete",
                    "position": position,
                    "ref": ref,
                    "stop_reason": "interrupted",
                }
            )


def _run_options(options: GetOptions, mode: Mode) -> dict[str, Any]:
    """The options that change what a ref's result holds, by flag, for the
    file of `--resume`: every one not at its default but `--max-requests`,
    `--full`, and the cache flags, under which a ref may fail or be read
    anew."""
    changed = {
        option_flag(f.name): getattr(options, f.name)
        for f in dataclasses.fields(options)
        if f.name not in ("explicit", "max_requests")
        and getattr(options, f.name) != f.default
    }
    if options.currency:
        changed["--currency"] = options.currency_code
    given = click.get_current_context().find_root().params
    flags = {
        "--full": mode.full,
        "--cached": given["cached"],
        "--fresh": given["fresh"],
    }
    return changed | {flag: True for flag, on in flags.items() if on}


def _resumed(run: Run, pending: list[tuple[int, str]], total: int) -> None:
    """On stderr, what a run that already holds records leaves to do."""
    if run.cut_short:
        note = "the last line was cut short, so its input runs again"
        print(f"resume: {note}", file=sys.stderr)
    if not run.done:
        return
    done = f"{len(run.done)} of {total}" if pending else f"all {total}"
    failed = sum(run.done.values())
    then = (
        f"continuing at input {pending[0][0]}, {sanitize.line(pending[0][1])}"
        if pending
        else "nothing left to run"
    )
    print(
        f"resume: {done} inputs done"
        + (f", {failed} of them failed" if failed else "")
        + f"; {then}",
        file=sys.stderr,
        flush=True,
    )


def _stream(
    invocation: Invocation,
    noun: str,
    refs: tuple[str, ...],
    options: GetOptions,
    mode: Mode,
    *,
    progress: bool,
    resume: Path | None,
) -> None:
    """`--jsonl`: a record per ref (`_stream_refs()`). `--resume` leaves out
    the inputs its file has a `result` or an `error` for, at their original
    positions, and keeps each new record there; with none left, no client is
    built. A file it cannot use is a command-level error before any request.
    Exit 1 if any ref of the run failed, as with `--json`, one that failed
    in an earlier command of the run included."""
    pending = list(enumerate(refs, 1))
    if resume is None:
        failed = _stream_refs(
            invocation, noun, pending, len(refs), options, mode, progress=progress
        )
    else:
        try:
            with open_run(resume, noun, refs, _run_options(options, mode)) as run:
                pending = [entry for entry in pending if entry[0] not in run.done]
                _resumed(run, pending, len(refs))
                failed = any(run.done.values())
                if pending and _stream_refs(
                    invocation,
                    noun,
                    pending,
                    len(refs),
                    options,
                    mode,
                    progress=progress,
                    run=run,
                ):
                    failed = True
        except RunFileError as e:
            fail(invocation, e, json_output=True)
    if failed:
        sys.exit(1)


def _stream_refs(
    invocation: Invocation,
    noun: str,
    pending: list[tuple[int, str]],
    total: int,
    options: GetOptions,
    mode: Mode,
    *,
    progress: bool,
    run: Run | None = None,
) -> bool:
    """Each input's record (`_record()`), written and flushed as the ref
    ends, the previous one released before the next lookup, and whether a
    ref failed. The record of the ref at which `--max-requests` ran out is
    the last one. An interruption (Ctrl-C), from the credential check on,
    writes an `incomplete` record with `stop_reason` `interrupted` for each
    input not done, then exits 130 as any interrupted command. A
    command-level error is `fail()`'s envelope, never a record, printed
    outside the interrupt handling, so no record follows it. `run` keeps
    each record before stdout has it, but for the interrupted ones. `total`
    counts the inputs of the whole command."""
    try:
        _connect(invocation, noun, options)
    except KeyboardInterrupt:
        _write_interrupted(pending)
        raise
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, json_output=True)
    failed = False
    done = 0
    try:
        if run is not None:
            with _interrupt_deferred():
                run.begin()
        with _budget(invocation, options.max_requests):
            for position, ref in pending:
                record, ref_failed = _record(
                    invocation, noun, ref, position, options, mode
                )
                with _interrupt_deferred():
                    dump_line(record, None if run is None else run.write)
                    # Nothing follows a budget stop, an interruption included.
                    done = len(pending) if invocation.trace.refused else done + 1
                failed = failed or ref_failed
                if progress:
                    _report(record, total)
                del record
                if invocation.trace.refused:
                    break
    except KeyboardInterrupt:
        _write_interrupted(pending[done:])
        raise
    return failed


# The nouns that read the user's own data.
_USER_NOUNS: dict[str, UserFeature] = {
    "collection": "collection",
    "lists": "lists",
    "owned": "owned_copies",
    "wantlist": "wantlist",
}


def _connect(invocation: Invocation, noun: str, options: GetOptions) -> None:
    """Build the client, once the credentials name a user when the noun or a
    flag reads the user's own data. Either raises; the caller reports it
    (`fail()`), inside its error boundary: the user check may read the
    Keychain, which can fail (`keychain_error`), and `UserRequiredError` is
    `auth_required`."""
    feature = _USER_NOUNS.get(noun)
    if feature is None and options.in_wantlist:
        feature = "wantlist_filter"
    elif feature is None and options.owned:
        feature = "ownership_marks"
    elif feature is None and options.wanted:
        feature = "wanted_marks"
    if feature:
        require_user(invocation, feature)
    invocation.client()


def _dispatch(
    invocation: Invocation,
    noun: str,
    refs: tuple[str, ...],
    options: GetOptions,
    mode: Mode,
    *,
    progress: bool = False,
    resume: Path | None = None,
) -> None:
    """Shared dispatch for get, tracks, and price: one or many refs.

    Several refs run in sequence, each costing what its noun costs, so
    "compare these pressings" is one command; there is no cap on their
    number, and a ref repeated is looked up again (a cache hit when the first
    was cached). A ref that fails, a 429 included, does not stop the later
    ones, which still send their uncached requests. `--max-requests` running
    out does: the ref it stopped at is the last one reported, by position,
    and a stop alone is no failure. Output is one block per
    ref in ref order, blank-line separated, on stdout: a failing ref
    contributes its `✗` error block and the rest still run; JSON becomes a
    list with `{"ref", "error"}` items for failures. Exit 1 if any ref
    failed, or a `get versions --market` row was not cached. With one ref the
    shape is unchanged, including the single-error path (`fail()`: stderr
    text or a JSON envelope). `collection`, `lists` and `wantlist` take no ref and
    `inventory` one username; each prints one document, so none takes
    `--jsonl`, which `_stream()` serves with one record per ref, one ref
    included. A command-level error (a flag, the user, the client) is the
    JSON envelope under `--jsonl` too, never a record.
    """
    flag_error = _flag_error(noun, refs, options, mode)
    if flag_error:
        fail(invocation, ValueError(flag_error), json_output=mode.json)
    if mode.lines:
        _stream(invocation, noun, refs, options, mode, progress=progress, resume=resume)
        return
    try:
        _connect(invocation, noun, options)
    # classify() maps every exception to a coded, recovery-oriented error, so
    # catching broadly is the point.
    except Exception as e:  # noqa: BLE001
        fail(invocation, e, json_output=mode.json)

    if noun in REFLESS_NOUNS:
        filters = options.collection_filters
        try:
            if noun == "collection" and options.value:
                output, failed = get_collection_value(invocation, mode), False
            elif noun == "collection" and options.count_by:
                output = get_collection_counts(
                    invocation,
                    key=options.count_by,
                    top=options.top,
                    filters=filters,
                    folder=options.folder,
                    max_requests=options.max_requests,
                    mode=mode,
                )
                failed = False
            elif noun == "collection" and (
                kind := options.distinct or options.duplicates
            ):
                output = get_collection_groups(
                    invocation,
                    view="distinct" if options.distinct else "duplicates",
                    kind=kind,
                    filters=filters,
                    folder=options.folder,
                    fields=options.fields,
                    max_requests=options.max_requests,
                    mode=mode,
                )
                failed = False
            elif noun == "collection" and options.random_ is not None:
                output = get_collection_random(
                    invocation,
                    count=options.random_,
                    filters=filters,
                    folder=options.folder,
                    fields=options.fields,
                    max_requests=options.max_requests,
                    mode=mode,
                )
                failed = False
            elif noun == "collection":
                output, failed = (
                    get_collection(
                        invocation,
                        page=options.page,
                        limit=options.limit,
                        after=options.after,
                        filters=filters,
                        folder=options.folder,
                        fields=options.fields,
                        sort=options.sort,
                        desc=options.desc,
                        max_requests=options.max_requests,
                        mode=mode,
                    ),
                    False,
                )
            elif noun == "lists":
                output = _get_lists(
                    invocation, page=options.page, limit=options.limit, mode=mode
                )
                failed = False
            else:
                output, failed = get_wantlist(
                    invocation,
                    page=options.page,
                    limit=options.limit,
                    after=options.after,
                    for_sale=options.for_sale,
                    max_price=options.max_price,
                    currency=options.currency_code,
                    max_requests=options.max_requests,
                    mode=mode,
                )
        except Exception as e:  # noqa: BLE001
            fail(invocation, e, Entity(noun), json_output=mode.json)
        if mode.json:
            dump(output)
        else:
            print(output)
        if failed:
            sys.exit(1)
        return

    if noun == "inventory":
        try:
            output = get_inventory(
                invocation,
                refs[0],
                page=options.page,
                limit=options.limit,
                after=options.after,
                sort=options.sort,
                desc=options.desc,
                condition=options.condition_grade,
                sleeve=options.sleeve_grade,
                ships_from=options.ships_from,
                max_price=options.max_price,
                currency=options.currency_code,
                in_wantlist=options.in_wantlist,
                owned=options.owned,
                max_requests=options.max_requests,
                mode=mode,
            )
        except Exception as e:  # noqa: BLE001
            fail(invocation, e, Entity(noun, refs[0]), json_output=mode.json)
        if mode.json:
            dump(output)
        else:
            print(output)
        return

    _print_refs(invocation, noun, refs, options, mode)


def _print_refs(
    invocation: Invocation,
    noun: str,
    refs: tuple[str, ...],
    options: GetOptions,
    mode: Mode,
) -> None:
    """Text or `--json` for the nouns that take refs (see `_dispatch()`): one
    block per ref, in order, all printed once the last one ended."""
    single = len(refs) == 1
    blocks: list[Any] = []  # one per ref, in order: text/document or error
    failed = False
    with _budget(invocation, options.max_requests):
        for position, ref in enumerate(refs, 1):
            output: Any = None
            try:
                output, missed = _run_one(invocation, noun, ref, options, mode)
                failed = failed or missed
            except RequestBudgetExhaustedError:
                pass  # reported below, as the stop of a partial listing is
            except Exception as e:  # noqa: BLE001
                if single:
                    fail(invocation, e, Entity(noun, ref), json_output=mode.json)
                failed = True
                failure = classify(invocation, e, Entity(noun, ref))
                output = (
                    {"ref": ref, "error": error_document(failure)}
                    if mode.json
                    # The block goes to stdout with the others.
                    else format_error(failure, color=style.enabled(sys.stdout))
                )
            stopped = invocation.trace.refused
            if stopped and mode.json:
                partial = output if isinstance(output, dict) else {}
                output = {**partial, **_budget_stop(position, ref)}
            if output is not None:
                blocks.append(output)
            if stopped and not mode.json and options.max_requests is not None:
                blocks.append(
                    format_budget_stop(
                        options.max_requests,
                        position,
                        len(refs),
                        ref,
                        partial=output is not None,
                        fresh=fresh(),
                    )
                )
            if stopped:
                break

    if mode.json:
        dump(blocks[0] if single else blocks)
    else:
        print("\n\n".join(blocks))
    if failed:
        sys.exit(1)


_JSON_OPTIONS = [
    click.option(
        "--json",
        "json_output",
        is_flag=True,
        default=False,
        callback=style.off_for_json,
        help="Output JSON (a compact projection of what the text view shows); "
        + JSON_ERROR_HELP,
    ),
    click.option(
        "--jsonl",
        is_flag=True,
        default=False,
        callback=style.off_for_json,
        help="Output JSON Lines: one record per ref (kind, position, ref, and "
        "its result or error), written as each ref ends; not with --json",
    ),
    click.option(
        "--full",
        is_flag=True,
        default=False,
        cls=NounOption,
        help="With --json or --jsonl: the complete, normalized record instead "
        "of the projection",
        by_noun={
            ONE_DOCUMENT_NOUNS: "With --json: the complete, normalized "
            "record instead of the projection",
        },
    ),
    click.option(
        "--progress",
        is_flag=True,
        default=False,
        help="With --jsonl: one line on stderr after each record but the "
        "interrupted ones; a Ctrl-C can also cut the last one",
    ),
    click.option(
        "--resume",
        type=click.Path(readable=False, path_type=Path),
        metavar="FILE",
        help="With --jsonl: keep the run in FILE, and run only the refs FILE has "
        "no result or error for. Repeat the same command after an interruption "
        "or a --max-requests stop, until stderr says nothing is left to run; raise "
        "the cap when it no longer gets further. A FILE that holds another "
        "command's run or an invalid complete line (a key given twice in an "
        "object, a bare NaN), one another command has open, and anything but "
        "a regular file are refused before any request, unchanged. A new FILE "
        "is readable by its owner only, where the system has file modes",
    ),
]


def _json_options(command: Any) -> Any:
    for option in reversed(_JSON_OPTIONS):
        command = option(command)
    return command


def _max_requests_option(by_noun: dict[str, str]) -> Any:
    """`--max-requests` for `get` and its shortcuts; `by_noun` says where the
    nouns without refs take it, which `get --help` appends."""
    cap = "Send at most N HTTP requests in the whole command"
    several = (
        f"{cap}, all refs together (N from 1; cache hits are free), and name the "
        "first unfinished ref (default: no cap)"
    )
    return click.option(
        "--max-requests",
        type=int,
        metavar="N",
        cls=NounOption,
        help="; ".join([several, *(f"{n}: {where}" for n, where in by_noun.items())]),
        by_noun={
            (*NOUN_EXPECTED_TYPE, *ID_NOUNS): several,
            **{
                noun: f"{cap} (cache hits are free; default: no cap); only {where}"
                for noun, where in by_noun.items()
            },
        },
    )


# Where `ctx.meta` keeps the arguments of `get`, for its `--help`.
_ARGS = f"{__name__}.args"


def _negative_counts(args: list[str], takes_value: frozenset[str]) -> list[str]:
    """`args` with a negative `--random` count (`--random -1`, `--random=-1`)
    given a leading space. The count is optional, so click would read `-1`
    as an option and fail with a usage error; `int()` ignores the space, so
    the count reaches the 1-100 check and fails as `invalid_argument`. The
    value of an option in `takes_value` is passed on untouched, and so is
    everything after a `--` that is no option's value."""
    out: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            return [*out, *args[i:]]
        if arg in takes_value:
            out += args[i : i + 2]
            i += 2
            continue
        if arg == "--random" and _negative("".join(args[i + 1 : i + 2])):
            out += [arg, f" {args[i + 1]}"]
            i += 2
            continue
        name, eq, value = arg.partition("=")
        negative = eq and name == "--random" and _negative(value)
        out.append(f"--random= {value}" if negative else arg)
        i += 1
    return out


def _negative(text: str) -> bool:
    """Whether `text` is a negative integer, as `-1`."""
    return text[:1] == "-" and text[1:].isdigit()


class _GetCommand(click.Command):
    """`get`, whose `--random` count is optional (see `_negative_counts`) and
    whose `--help` after a noun shows that noun alone."""

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        args = self.normalize(args)
        ctx.meta[_ARGS] = tuple(args)
        return super().parse_args(ctx, args)

    def format_help(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        noun = self._noun(ctx)
        if noun is None:
            super().format_help(ctx, formatter)
            return
        options = [p for p in self.get_params(ctx) if isinstance(p, click.Option)]
        output = [o for o in options if o.name not in NOUN_SPECIFIC_OPTIONS]
        if noun in ONE_DOCUMENT_NOUNS:
            output = [o for o in output if o.name not in _STREAMING]
        sections = {
            "Options": [o for o in options if o.name in NOUN_OPTIONS[noun]],
            "Output options": output,
        }
        write_noun_help(ctx, formatter, noun, NOUN_HELP[noun], sections)

    def _noun(self, ctx: click.Context) -> str | None:
        """The noun of the command line `--help` was given on, None without
        one or for a word that is none. Click calls for the help before it
        reads the arguments, so they are parsed again."""
        given, _, _ = self.make_parser(ctx).parse_args(list(ctx.meta.get(_ARGS, ())))
        noun = NOUN_ALIASES.get(given.get("noun"), given.get("noun"))
        return noun if noun in NOUN_HELP else None

    def normalize(self, args: list[str]) -> list[str]:
        """`args` as click's parser must read them: a negative `--random`
        count given a leading space (`_negative_counts()`)."""
        takes_value = frozenset(
            name
            for param in self.params
            if isinstance(param, click.Option)
            and not param.is_flag
            and param.name != "random_"
            for name in param.opts
        )
        return _negative_counts(args, takes_value)


@click.command(cls=_GetCommand)
@click.argument("noun", type=click.Choice(GET_NOUNS))
@click.argument("refs", nargs=-1, metavar="REF...")
@click.option(
    "--artist",
    metavar="PATTERN",
    help="collection: keep records with a credited artist whose name matches "
    "PATTERN: the whole name, any case, * for any run of characters, \\ to "
    "escape (\\* is a literal *)",
)
@click.option(
    "--artist-ref",
    metavar="REF",
    help="collection: keep records whose release credits this artist, by ref "
    "(@a3857) or ID: never a namesake, and not a track credit",
)
@click.option(
    "--after",
    cls=NounOption,
    help="Continuation cursor copied from a previous Next page / Continue scan line",
    shared="continue the scan at this cursor, copied from a previous Next page / "
    "Continue scan line; only ",
    by_noun={
        "releases": "with --role or --year, for one REF",
        "versions": "with a --release-type scan, for one REF",
        "collection": "with a filter (not --folder alone)",
        "wantlist": "with --for-sale",
        "inventory": "with a filter",
    },
)
@click.option(
    "-c",
    "--compact",
    is_flag=True,
    default=False,
    help="release: replace the tracklist with a one-line Tracks: summary",
)
@click.option(
    "--condition",
    metavar="GRADE",
    shell_complete=_complete_grade,
    help="inventory: keep listings whose media grade is GRADE or better "
    f"({'|'.join(GRADES.values())} or the Discogs name, any case)",
)
@click.option("--country", help="versions: filter by country")
@click.option(
    "--count-by",
    type=click.Choice(COUNT_KEYS),
    help="collection: print how many records you own per value of KEY instead "
    "of the listing, largest first (reads the whole collection, 100 records a "
    "request; filters narrow what is counted)",
)
# A plain string, not a click.Choice: an unknown code is then `invalid_argument`
# (`price_error()`), not click's usage error.
@click.option(
    "--currency",
    metavar="CODE",
    shell_complete=_complete_currency,
    cls=NounOption,
    shared=f"{'|'.join(CURRENCIES)}, any case. ",
    by_noun={
        "stats": "The currency of the Marketplace prices (sent as curr_abbr)",
        "versions": "With --market: the currency of the Marketplace prices (sent "
        "as curr_abbr)",
        "wantlist": "With --for-sale: the currency of the Marketplace prices (sent "
        "as curr_abbr)",
        "inventory": "With --max-price: keep listings priced in it (matched "
        "client-side, never sent)",
    },
)
@click.option(
    "--desc",
    is_flag=True,
    default=False,
    help="With --sort: descending order (default ascending)",
)
@click.option(
    "--distinct",
    type=click.Choice(COPY_KINDS),
    help="collection: list each release (pressing), or master (album), once "
    "instead of one row per copy, those owned once included, after the filters "
    "(reads the whole collection, 100 records a request, and prints every group; "
    "by master, a release with none stays on its own row)",
)
@click.option(
    "--duplicates",
    type=click.Choice(COPY_KINDS),
    help="collection: list what you own more than once instead of the listing: "
    "release, the same pressing; master, the same album in any pressing (reads "
    "the whole collection, 100 records a request; filters choose the records "
    "checked)",
)
@click.option(
    "--format",
    "format_",
    cls=NounOption,
    by_noun={
        "versions": "filter by format",
        "collection": "keep records with this format name or description (e.g. "
        'Vinyl, 12"; a pattern, as --artist)',
    },
)
@click.option(
    "--for-sale",
    is_flag=True,
    default=False,
    help="wantlist: keep the wants with copies for sale (one stats request each)",
)
@click.option(
    "--fields",
    is_flag=True,
    default=False,
    help="collection: show each copy's notes and custom fields by name "
    "(Media Condition: VG+), or with --distinct or --duplicates those of the "
    "first matching copy of each row; one more request (not with --json --full)",
)
@click.option(
    "--folder",
    metavar="NAME",
    help="collection: list only this folder, by name as rows print it (any "
    "case; not a pattern); pages server-side unless a filter is given",
)
@click.option(
    "--genre", help="collection: keep records with this genre (a pattern, as --artist)"
)
@click.option(
    "--in-wantlist",
    is_flag=True,
    default=False,
    help="inventory: keep listings of releases on your wantlist, read whole "
    "first (needs a user token or OAuth; --fresh reads it again every run, "
    "so it needs a higher --max-requests)",
)
@_json_options
@click.option(
    "--label",
    cls=NounOption,
    by_noun={
        "versions": "filter by label",
        "collection": "keep records with this label name (a pattern, as --artist)",
    },
)
@click.option(
    "--limit", type=int, default=DEFAULT_LIMIT, help="Results per page (1-100)"
)
@click.option(
    "--max-price",
    type=float,
    cls=NounOption,
    by_noun={
        "wantlist": "with --for-sale: keep wants whose lowest price is at most this, "
        "0 or more, in --currency (needs --currency)",
        "inventory": "keep listings priced at most this, 0 or more, in --currency "
        "(needs --currency)",
    },
)
@click.option(
    "--master-year",
    is_flag=True,
    default=False,
    help="release: show its master's year (1 more request per release with a "
    "master, shared with get master)",
)
@click.option(
    "--include",
    type=click.Choice(list(RELEASE_GROUPS)),
    multiple=True,
    # One order and no repetition, so that --resume sees the same command.
    callback=lambda _ctx, _param, value: tuple(g for g in RELEASE_GROUPS if g in value),
    help="release: with --json or --jsonl, add this group to the document, no "
    "extra request; repeat it for more, or use -v for all of them",
)
@click.option(
    "--market",
    is_flag=True,
    default=False,
    help="versions: add each row's Marketplace numbers, copies for sale and the "
    "lowest price (one stats request per row)",
)
@_max_requests_option(
    {
        "collection": "with a filter (not --folder alone; with --random too), "
        "--count-by, --distinct or --duplicates, N from 1",
        "wantlist": "with --for-sale, N from 3",
        "inventory": "with a filter or --owned, N from 1",
    }
)
@click.option(
    "--owned",
    is_flag=True,
    default=False,
    cls=NounOption,
    shared="Mark each release row with the copies in your own collection (needs "
    "a user token or OAuth). ",
    by_noun={
        ("releases", "versions"): "The rows carry the count: no extra request",
        "inventory": "Reads your collection",
    },
)
@click.option(
    "--page",
    type=int,
    cls=NounOption,
    help="Page number, from 1 (server-side pages only: not with a collection "
    "filter; get collection --folder alone pages)",
    shared="Page number, from 1",
    by_noun={
        "releases": " (not with --role or --year)",
        "versions": " (not with a --release-type scan)",
        "collection": " (not with a filter; --folder alone pages)",
        "lists": "",
        "wantlist": " (not with --for-sale)",
        "inventory": " (not with a filter)",
    },
)
@click.option(
    "--random",
    "random_",
    type=int,
    is_flag=False,
    flag_value=1,
    metavar="[N]",
    help="collection: N records (1-100, default 1) drawn at random instead of "
    "the listing; reads page 1 and the pages of the picks, or with a filter "
    "the whole collection. Without a filter, the draw fails with "
    "collection_changed if a page holds fewer records than page 1's total "
    "implies. Rerun with --fresh.",
)
@click.option(
    "--release-type",
    type=click.Choice(RELEASE_TYPES),
    default="all",
    cls=NounOption,
    by_noun={
        "versions": "default all, unlike search; unofficial is filtered by Discogs "
        "(with --format, a client-side scan), official a client-side scan, "
        "which continues via --after",
        "collection": "keep records whose release is tagged Unofficial Release "
        "(unofficial: bootlegs, counterfeits and pirates alike) or is not "
        "(official), a client-side scan; all (default) is no filter",
    },
)
@click.option(
    "--role",
    help="releases: with an artist REF, keep the rows whose credit role contains "
    "this, any case (e.g., Main, Remix; client-side scan, continues via --after)",
)
@click.option(
    "--ships-from",
    metavar="COUNTRY",
    help="inventory: keep listings shipping from COUNTRY (exact, any case)",
)
@click.option(
    "--sleeve",
    metavar="GRADE",
    shell_complete=_complete_grade,
    help="inventory: keep listings whose sleeve grade is GRADE or better, as "
    "--condition (Generic, Not Graded and No Cover never match)",
)
@click.option(
    "--sort",
    shell_complete=_complete_sort,
    cls=NounOption,
    shared="Server-side order. ",
    by_noun={
        noun: "|".join(keys) + (", with an artist REF" if noun == "releases" else "")
        for noun, keys in SORT_KEYS.items()
    },
)
@click.option(
    "--style",
    "style_",
    help="collection: keep records with this style (a pattern, as --artist)",
)
@click.option(
    "--top",
    type=int,
    metavar="N",
    help="collection: with --count-by, print only the N (1 or more) largest counts",
)
@click.option(
    "--title",
    metavar="PATTERN",
    help="collection: keep records whose release title (without the artist) "
    "matches PATTERN",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    default=False,
    help="release: also print notes, credits, identifiers, and companies; "
    "with --json, the full-size image URLs too",
)
@click.option(
    "--value",
    is_flag=True,
    default=False,
    help="collection: print its value (min, median, max) in your currency "
    "instead of the listing",
)
@click.option(
    "--wanted",
    is_flag=True,
    default=False,
    cls=NounOption,
    by_noun={
        ("releases", "versions"): "mark each release row with whether it is on your "
        "own wantlist, from the want count the row carries (needs a user token or "
        "OAuth)",
    },
)
@click.option(
    "--year",
    cls=NounOption,
    by_noun={
        "versions": "filter by release year",
        "releases": "with a label REF, keep that year (client-side scan, continues "
        "via --after)",
        "collection": "keep records with this release year (a pattern, as --artist)",
    },
)
@click.pass_obj
def get(
    invocation: Invocation,
    noun: str,
    refs: tuple[str, ...],
    json_output: bool,
    jsonl: bool,
    full: bool,
    progress: bool,
    resume: Path | None,
    **options: Any,
) -> None:
    """Get entity details for one or more refs.

    A noun before --help shows that noun alone, with the options it takes and
    an example: agent-discogs get versions --help.

    NOUN is the entity type: artist, credits, identifiers (alias: ids), label,
    list, master, owned, price, release, releases, stats, tracklist, versions;
    inventory, a seller's listings, which takes one Discogs username as REF
    (as discogs.com/user/<username> shows it; search finds no sellers) and
    marks a listing not For Sale, which only its seller sees, with its status;
    or collection, lists and wantlist, your own collection, lists and
    wantlist, which take no REF. collection has one row per copy; its filters
    keep some of them, and --count-by, --distinct, --duplicates and --random
    print another view of those. --value prints the whole collection's value.
    REF is a typed ref (@r123, @a456) or raw Discogs ID; a list is a raw ID
    only. A ref missing its @ (m3719), or a master where a release is needed,
    fails with the fix in the error. release -v adds the notes, credits,
    identifiers and companies, and to --json the full-size image URLs, which
    text never shows; --include picks some of these for --json. Several refs
    run in sequence, with no limit on their number: each costs its own requests
    (1 for most nouns), and a ref that fails, a 429 included, does not stop the
    later ones, which still send their uncached requests. --max-requests bounds
    them all together: it stops at the first ref it cannot finish, names it and
    its position, and exits 0 unless a ref failed. --jsonl writes each ref's
    record as it ends (not for collection, lists, wantlist or inventory); with
    --resume FILE, the same command run again finishes the run, each record at
    its original position. FILE takes one command at a time.
    """
    if not refs and noun not in REFLESS_NOUNS:
        ctx = click.get_current_context()
        param = next(p for p in ctx.command.params if p.name == "refs")
        raise click.MissingParameter(ctx=ctx, param=param)
    noun = NOUN_ALIASES.get(noun, noun)
    mode = _mode(invocation, noun, json_output, full, jsonl, progress, resume)
    _dispatch(
        invocation,
        noun,
        refs,
        GetOptions(**options, explicit=_explicit_options()),
        mode,
        progress=progress,
        resume=resume,
    )


def _shortcut(
    invocation: Invocation,
    noun: str,
    refs: tuple[str, ...],
    json_output: bool,
    jsonl: bool,
    full: bool,
    progress: bool,
    resume: Path | None,
    max_requests: int | None,
) -> None:
    mode = _mode(invocation, noun, json_output, full, jsonl, progress, resume)
    options = GetOptions(max_requests=max_requests, explicit=_explicit_options())
    _dispatch(invocation, noun, refs, options, mode, progress=progress, resume=resume)


@click.command()
@click.argument("refs", nargs=-1, required=True, metavar="REF...")
@_json_options
@_max_requests_option({})
@click.pass_obj
def tracks(
    invocation: Invocation,
    refs: tuple[str, ...],
    json_output: bool,
    jsonl: bool,
    full: bool,
    progress: bool,
    resume: Path | None,
    max_requests: int | None,
) -> None:
    """Shortcut for: get tracklist REF...

    REF is a release ref (@r123) or raw id; a master ref fails with how to
    list its releases. Several refs run in sequence, 1 request each (none
    when cached), with no limit on their number; after a 429 the later refs
    still send theirs. --max-requests bounds them all together and names the
    first ref it cannot finish. --jsonl writes each ref's record as it ends;
    with --resume FILE, the same command run again finishes the run, each
    record at its original position. FILE takes one command at a time."""
    _shortcut(
        invocation,
        "tracklist",
        refs,
        json_output,
        jsonl,
        full,
        progress,
        resume,
        max_requests,
    )


@click.command()
@click.argument("refs", nargs=-1, required=True, metavar="REF...")
@_json_options
@_max_requests_option({})
@click.pass_obj
def price(
    invocation: Invocation,
    refs: tuple[str, ...],
    json_output: bool,
    jsonl: bool,
    full: bool,
    progress: bool,
    resume: Path | None,
    max_requests: int | None,
) -> None:
    """Shortcut for: get price REF...

    REF is a release ref (@r123) or raw id; a master ref fails with how to
    list its releases. Several refs run in sequence, 3 requests each (2 with
    --full, none when cached), with no limit on their number; after a 429
    the later refs still send theirs. --max-requests bounds them all together
    and names the first ref it cannot finish. --jsonl writes each ref's record
    as it ends; with --resume FILE, the same command run again finishes the
    run, each record at its original position. FILE takes one command at a
    time."""
    _shortcut(
        invocation,
        "price",
        refs,
        json_output,
        jsonl,
        full,
        progress,
        resume,
        max_requests,
    )
