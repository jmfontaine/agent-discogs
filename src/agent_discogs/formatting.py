"""SDK Pydantic models → compact text output.

Every view returns plain text built by `_text(lines)`, which neutralizes each
line, and callers `print()` it: build new views the same way. Rows are read
through `rows`."""

from __future__ import annotations

import sys
from collections.abc import Iterable
from datetime import UTC
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agent_discogs import keychain, markup, sanitize, style
from agent_discogs.collection import (
    CustomField,
    field_values,
    folders_of,
    stat_copies,
    stat_wanted,
)
from agent_discogs.config import CACHE_TTL_LABEL, UNKNOWN_CACHE_DIR
from agent_discogs.inventory import GRADES, release_id, short_grade
from agent_discogs.markup import Part, plain
from agent_discogs.refs import make_ref
from agent_discogs.rows import (
    artist_names,
    artist_title,
    community_counts,
    count,
    credits_by_role,
    field,
    format_string,
    is_release_row,
    known_year,
    listing_title,
    ref_type,
    release_date,
    split_members,
    track_summary,
    urls_short,
)
from agent_discogs.spans import Span

if TYPE_CHECKING:
    from datetime import datetime

    from discogs_sdk import AuthMode
    from discogs_sdk.helpers import ReleaseBoundary

    from agent_discogs.backups import Backup, BackupKind
    from agent_discogs.collection import (
        CollectionRead,
        Copies,
        CopyGroup,
        CopyGroups,
        Counts,
        MasterCopies,
        Ownership,
    )
    from agent_discogs.inventory import Wants
    from agent_discogs.pagination import ScanStop
    from agent_discogs.wantlist import Market, MarketRead

# A view line is plain text, or a list of parts (`markup.Part`): text (which
# may hold Discogs values), `Span`s of CLI framing color may paint, and
# `Styled` runs of Discogs text under its markup's attributes.
Line = str | list[Part]


def _text(lines: list[Line]) -> str:
    """Join a view's lines. Each line is neutralized here, so a line break or
    escape sequence inside a Discogs field cannot leave its line. When stdout
    takes color, each `Span` and `Styled` run is painted after that."""
    color = style.enabled(sys.stdout)
    return "\n".join(_line(line, color=color) for line in lines)


def _line(line: Line, *, color: bool) -> str:
    """One neutralized line. Without color it is the plain text, neutralized
    as one string. With color, each run of text is neutralized on its own
    and each span or styled run painted around its neutralized text, so an
    escape code only ever comes from the CLI's fixed styles."""
    if isinstance(line, str):
        return sanitize.line(line)
    if not color:
        return sanitize.line(plain(line))
    out: list[str] = []
    run: list[str] = []
    for part in line:
        if isinstance(part, str):
            run.append(part)
            continue
        out.append(sanitize.line("".join(run)))
        run.clear()
        styles = (part.style,) if isinstance(part, Span) else part.attrs
        out.append(style.paint(sanitize.line(part.text), *styles, color=True))
    out.append(sanitize.line("".join(run)))
    return "".join(out)


def _ref(entity_type: str, entity_id: int) -> Span:
    return Span(make_ref(entity_type, entity_id), "ref")


def _label(name: str) -> Span:
    """A section label such as `Tracklist:`; never a name Discogs sent."""
    return Span(f"{name}:", "label")


def _joined(groups: Iterable[list[Part]], sep: str) -> list[Part]:
    """`sep.join()` for part lists."""
    parts: list[Part] = []
    for i, group in enumerate(groups):
        if i:
            parts.append(sep)
        parts.extend(group)
    return parts


def _scan_note(stop: ScanStop) -> str:
    """Why a client-side scan returned early, for the page counts."""
    if stop.reason == "rate_limited":
        wait = "" if stop.retry_after is None else f", retry in {stop.retry_after}s"
        return f"scan stopped: rate limited{wait}"
    if stop.reason == "listing_changed":
        return f"scan stopped: {_CHANGED}"
    return f"scan stopped at --max-requests {stop.max_requests}"


# What a `listing_changed` stop found, and what reads the list consistently.
_CHANGED = "the list changed between pages"
_RERUN_FRESH = " Rerun with --fresh to read every page anew."
_FRESH = "; rerun with --fresh"  # the same, inside a header's counts


def _rerun_fresh(stop: ScanStop) -> str:
    """The sentence a note about a read that `stop` ended adds: how to read
    a list that changed between pages, or nothing for another stop."""
    return _RERUN_FRESH if stop.reason == "listing_changed" else ""


def _page_counts(
    page: int,
    shown: int,
    total: int | None,
    noun: str,
    *,
    filtered: bool,
    stop: ScanStop | None = None,
    header_resent: bool = False,
    wantlist_resent: bool = False,
    note: str | None = None,
) -> str:
    """`(page 2, 5 of ≤23 results; scan stopped at --max-requests 3)`.

    `≤` marks a client-side filtered list whose total is the unfiltered API
    count; a scan note means the scan stopped early and the page may be
    short; `note` adds what the view counted besides. With no total, the
    scan read no listing page before `--max-requests` ran out, or a read the
    scan needed first was rate limited, so no page, count or bound is known
    yet. `header_resent` (`--fresh`): the header lookup that spent the
    budget will be sent again by the continuation, so it needs a higher cap.
    `wantlist_resent` (`--fresh`): the same for the username and the whole
    wantlist `get inventory --in-wantlist` read before the scan; a run
    without `--fresh` caches them, so the one after it reaches the scan.
    """
    if total is None and stop is not None and stop.reason == "listing_changed":
        return f"(a list read before the scan changed between pages{_FRESH})"
    if total is None and stop is not None and stop.reason == "rate_limited":
        wait = "" if stop.retry_after is None else f", retry in {stop.retry_after}s"
        return f"(rate limited before the scan started{wait})"
    if total is None:
        cap = "" if stop is None else f" {stop.max_requests}"
        again = ""
        if wantlist_resent:
            again = (
                "; --fresh reads the username and the whole wantlist again on "
                "every run, so continue with a higher --max-requests, or without "
                "--fresh, which caches them for the runs after"
            )
        elif header_resent:
            again = (
                "; --fresh sends the header lookup again on every run, so "
                "continue with a higher --max-requests"
            )
        return f"(--max-requests{cap} ran out before the scan started{again})"
    bound = "≤" if filtered else ""
    stop_note = None if stop is None else _scan_note(stop)
    notes = "".join(f"; {n}" for n in (stop_note, note) if n)
    return f"(page {page}, {shown} of {bound}{total:,} {noun}{notes})"


def _footer(next_page_cmd: str | None, *, capped: bool) -> list[Line]:
    """Continuation footer. `Continue scan:` warns the next window may be short."""
    if not next_page_cmd:
        return []
    label = "Continue scan" if capped else "Next page"
    return ["", [Span(f"{label}:", "dim"), f" {next_page_cmd}"]]


def _artist_parts(artists: list[Any] | None) -> list[Part]:
    """Join artist credits into display parts, each with its ref.

    Refs are always shown: the artist is the most common next hop from a
    release, and `[@a3857]` costs three tokens.
    """
    if not artists:
        return ["Unknown Artist"]
    words: list[list[Part]] = []
    for a in artists:
        words.append([getattr(a, "name", None) or "Unknown"])
        artist_id = getattr(a, "id", None)
        if artist_id is not None:
            words.append(["[", _ref("artist", artist_id), "]"])
        join = getattr(a, "join", None)
        if join:
            words.append([join])
    return _joined(words, " ")


def _genre_lines(entity: Any) -> list[Line]:
    """The `Genres:` and `Styles:` lines, entries `;`-separated.

    One genre is called `Folk, World, & Country`, so a comma cannot separate
    entries; `;` is also what the `Format:` line uses. An empty list prints
    no line.
    """
    lines: list[Line] = []
    for label, attr in (("Genres", "genres"), ("Styles", "styles")):
        values = getattr(entity, attr, None)
        if values:
            lines.append([_label(label), f" {'; '.join(values)}"])
    return lines


def _label_parts(labels: list[Any] | None) -> list[Part]:
    """First label name with its ref and catalog number."""
    if not labels:
        return []
    lbl = labels[0]
    parts: list[Part] = [getattr(lbl, "name", None) or ""]
    label_id = getattr(lbl, "id", None)
    if label_id is not None:
        parts += [" [", _ref("label", label_id), "]"]
    if catno := getattr(lbl, "catalog_number", None) or "":
        parts.append(f" ({catno})")
    return parts


def format_credits(release: Any) -> str:
    """Release and track credits grouped by role, each person with an artist ref."""
    return _text(_credit_lines(release))


def _credit_lines(release: Any) -> list[Line]:
    by_role = credits_by_role(release)
    people = {c.person for entries in by_role.values() for c in entries}
    lines: list[Line] = [
        [
            _label("Credits"),
            " ",
            _ref("release", release.id),
            f' "{release.title}" ',
            Span(f"({len(people)})", "dim"),
        ],
        "",
    ]
    if not by_role:
        lines.append("  (no credits listed)")
        return lines

    for role, entries in by_role.items():
        names: list[list[Part]] = []
        for credit in entries:
            name: list[Part] = [credit.name or "Unknown"]
            if credit.id:
                name += [" [", _ref("artist", credit.id), "]"]
            if credit.tracks:
                name.append(f" ({', '.join(credit.tracks)})")
            names.append(name)
        # The role is a Discogs value, so it is not painted as a label.
        lines.append([f"{role}: ", *_joined(names, ", ")])
    return lines


def format_identifiers(release: Any) -> str:
    """Barcodes, matrix/runout, and other identifiers: what tells pressings apart."""
    return _text(_identifier_lines(release))


def _identifier_lines(release: Any) -> list[Line]:
    identifiers = getattr(release, "identifiers", None) or []
    lines: list[Line] = [
        [
            _label("Identifiers"),
            " ",
            _ref("release", release.id),
            f' "{release.title}"',
        ],
        "",
    ]
    if not identifiers:
        lines.append("  (no identifiers listed)")
        return lines
    for ident in identifiers:
        desc = getattr(ident, "description", None)
        suffix = f" ({desc})" if desc else ""
        lines.append(
            f"{getattr(ident, 'type', None) or 'Other'}: "
            f"{getattr(ident, 'value', None) or ''}{suffix}"
        )
    return lines


def _company_lines(release: Any) -> list[Line]:
    """The release's companies, one line per role as Discogs lists them: a
    company in two roles keeps both, in place. A part Discogs left out is
    left out of the line, its name replaced by `(no name)`."""
    companies = getattr(release, "companies", None) or []
    lines: list[Line] = [
        [
            _label("Companies"),
            " ",
            _ref("release", release.id),
            f' "{release.title}"',
        ],
        "",
    ]
    if not companies:
        lines.append("  (no companies listed)")
        return lines
    for company in companies:
        # The role is a Discogs value, so it is not painted as a label.
        role = getattr(company, "entity_type_name", None)
        parts: list[Part] = [f"{role}: "] if role else []
        parts.append(getattr(company, "name", None) or "(no name)")
        if company_id := getattr(company, "id", None):
            parts += [" [", _ref("label", company_id), "]"]
        if catno := getattr(company, "catalog_number", None):
            parts.append(f" ({catno})")
        lines.append(parts)
    return lines


def _track_artist_prefix(track: Any) -> list[Part]:
    """Return 'Artist - ' prefix for a track, or nothing if no track-level artists."""
    artists = getattr(track, "artists", None)
    if not artists:
        return []
    return [*_artist_parts(artists), " - "]


def _format_track_lines(tracklist: list[Any], depth: int = 1) -> list[Line]:
    """Format a tracklist into display lines with optional per-track artists.

    An index track (a suite or medley) lists its parts one level deeper.
    """
    indent = "  " * depth
    lines: list[Line] = []
    for track in tracklist:
        pos = getattr(track, "position", "") or ""
        title = getattr(track, "title", "") or ""
        dur = getattr(track, "duration", "") or ""
        if getattr(track, "type", None) == "heading":
            lines.append(f"{indent}{title}")
            continue
        dur_str = f" ({dur})" if dur else ""
        number = f"{pos}. " if pos else ""
        lines.append(
            [f"{indent}{number}", *_track_artist_prefix(track), f"{title}{dur_str}"]
        )
        sub_tracks = getattr(track, "sub_tracks", None) or []
        lines.extend(_format_track_lines(sub_tracks, depth + 1))
    return lines


def _release_row(
    *,
    ref: Part,
    type_: str | None = None,
    title: str | None = None,
    artist: str | None = None,
    year: int | str | None = None,
    country: str | None = None,
    label: str | None = None,
    catno: str | None = None,
    fmt: str | None = None,
    role: str | None = None,
    have: int | None = None,
    want: int | None = None,
    folder: str | None = None,
    added: str | None = None,
    rating: int | None = None,
    master_ref: Span | None = None,
    notes: str | None = None,
    owned: Span | None = None,
    wanted: Span | None = None,
    tail: list[Part] | None = None,
) -> list[Part]:
    """One list row: everything an agent needs to pick or navigate, nothing else.

    Shared by search, versions, discography, collection and wantlist views so
    a release looks the same wherever it appears. Every part is optional and
    omitted when empty; `tail` ends the row (a want's Marketplace stats).
    """
    words: list[list[Part]] = [[ref]]
    if type_:
        words.append([f"[{type_}]"])
    if title:
        words.append([f'"{title}"'])
    if artist:
        words.append([f"by {artist}"])
    meta = " ".join(str(p) for p in (known_year(year), country) if p)
    if meta:
        words.append([meta])
    if label or catno:
        words.append(["· " + " ".join(p for p in (label, catno) if p)])
    if fmt:
        words.append([f"· {fmt}"])
    if role:
        words.append([f"· {role}"])
    if have is not None:
        words.append([f"· have {have:,}"])
    if want is not None:
        words.append([f"· want {want:,}"])
    if folder:
        words.append([f"· folder {folder}"])
    if added:
        words.append([f"· added {added}"])
    if rating:
        words.append([f"· rating {rating}"])
    if master_ref:
        words.append(["→ ", master_ref])
    if notes:
        words.append([f"· notes: {notes}"])
    if owned:
        words.append([owned])
    if wanted:
        words.append([wanted])
    if tail:
        words.append(tail)
    return _joined(words, " ")


# Between `owned` and the copy count, as between a format's quantity and name.
_TIMES = "\u00d7"  # multiplication sign


def _copies(count: int) -> str:
    """`owned` for one copy; for more, the count after a multiplication sign."""
    return "owned" if count == 1 else f"owned {_TIMES}{count}"


def _owned(ownership: Ownership | None, row: Any) -> Span | None:
    """`· owned` (one copy, or with the count for more), `· not owned`, or
    `· owned ?` (not in the part of the collection read) for a release row
    under `--owned`; nothing otherwise."""
    if ownership is None or not is_release_row(row):
        return None
    return _owned_mark(ownership.owned(row.id))


def _stat_owned(owned: bool, row: Any) -> Span | None:
    """The `--owned` mark of a `get versions` or `get releases` release row,
    from the count its own stats carry (`owned ?` without one); nothing
    otherwise."""
    if not owned or not is_release_row(row):
        return None
    return _owned_mark(stat_copies(row))


def _owned_mark(copies: int | None) -> Span:
    """The `--owned` mark for a release with `copies` (None: undecided)."""
    if copies is None:
        return Span("· owned ?", "dim")
    return Span(f"· {_copies(copies)}" if copies else "· not owned", "dim")


def _stopped(stop: ScanStop) -> str:
    """Why a read of the user's own list stopped short, after `the read`."""
    if stop.reason == "rate_limited":
        wait = "" if stop.retry_after is None else f", retry in {stop.retry_after}s"
        return f"was rate limited{wait}"
    if stop.reason == "listing_changed":
        return f"stopped: {_CHANGED}"
    return f"stopped at --max-requests {stop.max_requests}"


def format_budget_stop(
    max_requests: int,
    position: int,
    total: int,
    ref: str,
    *,
    partial: bool,
    fresh: bool,
    max_age: str | None = None,
) -> str:
    """The last block of a `get` whose `--max-requests` ran out: the input
    the budget stopped at, by position (a ref may repeat) and as typed, and
    how to go on. `partial`: a block above holds what was read of it.
    `fresh` and `max_age` (as typed): the cache flags that decide whether the
    same command would send the same requests again."""
    advice = ""
    if position > 1:
        advice = " Run the command again with the inputs from that one on."
    elif partial and total > 1:
        advice = " The inputs after it were not read."
    elif not partial and fresh:
        advice = " --fresh sends every request again, so raise --max-requests."
    elif not partial and max_age is not None:
        advice = (
            " Run the command again while the responses already read are cached and "
            f"within --max-age {max_age}. If it stops here again, raise "
            "--max-requests."
        )
    elif not partial:
        advice = " Run the command again: the responses already read are cached."
    stop = f"Stopped at --max-requests {max_requests}"
    return _text(
        [f"{stop}: input {position} of {total}, {ref}, is unfinished.{advice}"]
    )


def _ownership_note(ownership: Ownership | None) -> list[Line]:
    """Why `owned ?` rows are undecided: the collection read stopped short."""
    if ownership is None or ownership.stop is None:
        return []
    total = (
        "" if ownership.total_records is None else f" of {ownership.total_records:,}"
    )
    read = f"{ownership.records_read:,}{total} records read"
    return [
        "",
        [
            _label("Owned"),
            (
                f" the collection read {_stopped(ownership.stop)} ({read}): "
                '"owned ?" rows are not in the part read, and a count may be '
                f"short.{_rerun_fresh(ownership.stop)}"
            ),
        ],
    ]


def _wants_mark(wants: Wants | None, row: Any) -> Span | None:
    """The `search --wanted` mark of a release row, from the wantlist read;
    nothing otherwise."""
    if wants is None or not is_release_row(row):
        return None
    return _wanted_mark(wants.wanted(row.id))


def _stat_wanted(wanted: bool, row: Any) -> Span | None:
    """The `--wanted` mark of a `get versions` or `get releases` release row,
    from the want count its own stats carry (`wanted ?` without one);
    nothing otherwise."""
    if not wanted or not is_release_row(row):
        return None
    return _wanted_mark(stat_wanted(row))


def _wanted_mark(wanted: bool | None) -> Span:
    """`· wanted`, `· not wanted`, or `· wanted ?` (undecided)."""
    if wanted is None:
        return Span("· wanted ?", "dim")
    return Span("· wanted" if wanted else "· not wanted", "dim")


def _wanted_note(wants: Wants | None) -> list[Line]:
    """Why `wanted ?` rows are undecided: the wantlist read stopped short."""
    if wants is None or wants.stop is None:
        return []
    total = "" if wants.total is None else f" of {wants.total:,}"
    return [
        "",
        [
            _label("Wantlist"),
            (
                f" the read {_stopped(wants.stop)} ({wants.read:,}{total} wants "
                'read): "wanted ?" rows are not in the part read.'
                f"{_rerun_fresh(wants.stop)}"
            ),
        ],
    ]


def _owned_line(release_id: int, count: int, folders: list[str]) -> list[Part]:
    """`@r123 owned` (with the count for more than one copy) and the folder
    names (`: Vinyl, Uncategorized`), or `@r123 not owned`."""
    if not count:
        return [_ref("release", release_id), " not owned"]
    names = ", ".join(folders)
    owned = f" {_copies(count)}" + (f": {names}" if names else "")
    return [_ref("release", release_id), owned]


def format_owned(release_id: int, copies: Copies) -> str:
    """`get owned`: `@r123 owned` (with the count for more than one copy) and
    the folder names (`: Vinyl, Uncategorized`), or `@r123 not owned`. A copy
    in no folder Discogs names adds no name."""
    return _text([_owned_line(release_id, copies.count, copies.folders)])


def format_owned_master(master_id: int, copies: MasterCopies) -> str:
    """`get owned @m...`: `@m123 owned in 2 releases` (with the count of
    copies from two, as for a release), then each release owned as `get
    owned @r...` prints it, indented; `@m123 not owned`, or `@m123 owned ?`
    when the part of the collection read holds no copy. A read that stopped
    short ends with its note."""
    master: Part = _ref("master", master_id)
    owned = copies.owned
    lines: list[Line]
    if owned is None:
        lines = [[master, " owned ?"]]
    elif not owned:
        lines = [[master, " not owned"]]
    else:
        n = len(copies.releases)
        lines = [[master, f" {_copies(owned)} in {n} release{'' if n == 1 else 's'}"]]
        lines.extend(["  ", *_owned_line(*release)] for release in copies.releases)
    return _text(lines + _ownership_note(copies.ownership))


def _market_tail(market: Market) -> list[Part]:
    """`· for sale: 3 from EUR 12.50`; the amount is Discogs', not framing."""
    lowest = _price(market.lowest)
    sale = f" {market.for_sale:,}" + (f" from {lowest}" if lowest else "")
    return [Span("· for sale:", "dim"), sale]


def community_rating(rating: Any) -> str | None:
    """`4.43/5 (602 votes)`: a release's community rating, or None when
    Discogs sent no average or no vote count."""
    average = getattr(rating, "average", None)
    count = getattr(rating, "count", None)
    if average is None or count is None:
        return None
    return f"{average:.2f}/5 ({count:,} votes)"


def format_stats(release: Any, market: Market) -> str:
    """`get stats`: one release row, its community numbers (`have`, `want`,
    the rating when anyone voted) from the release record, then its
    Marketplace numbers from the stats, which name their currency. A part
    Discogs did not send is left out."""
    community = getattr(release, "community", None)
    rating = getattr(community, "rating", None)
    rated = community_rating(rating) if getattr(rating, "count", None) else None
    tail: list[list[Part]] = [[f"· rating {rated}"]] if rated else []
    tail.append(_market_tail(market))
    return _text(
        [
            _release_row(
                ref=_ref("release", release.id),
                title=release.title,
                artist=artist_names(release) or None,
                year=getattr(release, "year", None),
                have=count(getattr(community, "have", None)),
                want=count(getattr(community, "want", None)),
                tail=_joined(tail, " "),
            )
        ]
    )


def format_wantlist(
    wants: list[Any],
    username: str,
    page: int,
    total_results: int | None,
    next_page_cmd: str | None,
    *,
    filters: dict[str, str] | None = None,
    filtered: bool = False,
    stop: ScanStop | None = None,
    header_resent: bool = False,
    markets: dict[int, Market] | None = None,
    misses: dict[int, str] | None = None,
) -> str:
    """`get wantlist`: one row per want, the release titled like a search
    result, with the want's notes. Under `--for-sale` (`filtered`), each row
    ends in its Marketplace stats (`markets`), or in the `--cached` miss that
    left it undecided (`misses`, by release id, the error message)."""
    counts = _page_counts(
        page,
        len(wants),
        total_results,
        "wants",
        filtered=filtered,
        stop=stop,
        header_resent=header_resent,
    )
    subject = " ".join(
        p
        for p in (username, "for sale" if filtered else "", _format_filters(filters))
        if p
    )
    lines: list[Line] = [[_label("Wantlist"), f" {subject} ", Span(counts, "dim")], ""]
    markets = markets or {}
    misses = misses or {}
    for want in wants:
        release = getattr(want, "basic_information", None)
        labels = getattr(release, "labels", None) or []
        first = labels[0] if labels else None
        if want.id in misses:
            tail: list[Part] | None = [Span("· ✗", "error"), f" {misses[want.id]}"]
        elif want.id in markets:
            tail = _market_tail(markets[want.id])
        else:
            tail = None
        lines.append(
            _release_row(
                ref=_ref("release", want.id),
                title=artist_title(release),
                year=getattr(release, "year", None),
                label=getattr(first, "name", None),
                catno=getattr(first, "catalog_number", None),
                fmt=format_string(getattr(release, "formats", None)) or None,
                notes=getattr(want, "notes", None),
                tail=tail,
            )
        )
    if misses:
        lines += ["", "Rerun without --cached to check the wants marked ✗."]
    lines.extend(_footer(next_page_cmd, capped=stop is not None))
    return _text(lines)


def _visibility(public: bool | None) -> str | None:
    """`public` or `private`; nothing when Discogs did not say."""
    if public is None:
        return None
    return "public" if public else "private"


def format_lists(
    lists: list[Any],
    username: str,
    page: int,
    total_results: int | None,
    next_page_cmd: str | None,
) -> str:
    """`get lists`: one row per list, its id, name, visibility and the UTC
    day it last changed, ending in the command that opens it. Discogs sends
    no item count here."""
    counts = _page_counts(page, len(lists), total_results, "lists", filtered=False)
    lines: list[Line] = [[_label("Lists"), f" {username} ", Span(counts, "dim")], ""]
    for summary in lists:
        words = [f'{summary.id} "{summary.name}"']
        visibility = _visibility(summary.public)
        if visibility:
            words.append(f"· {visibility}")
        day = _utc_day(summary.date_changed)
        if day:
            words.append(f"· changed {day}")
        words.append(f"→ get list {summary.id}")
        lines.append(" ".join(words))
    lines.extend(_footer(next_page_cmd, capped=False))
    return _text(lines)


def format_list(found: Any) -> str:
    """`get list`: the list's name, visibility and whole description (markup
    converted, never truncated), then one row per item, its ref and title
    with its comment. An item of a type with no ref prefix starts `id N`
    and shows its type, as a search row does."""
    visibility = _visibility(found.public)
    lines: list[Line] = [
        [
            _label("List"),
            f' {found.id} "{found.name}"',
            f" · {visibility}" if visibility else "",
        ]
    ]
    lines.extend(_paragraph("Description", markup.parse(found.description or "")))
    lines.append("")
    items = found.items or []
    if not items:
        lines.append("No items.")
    for item in items:
        item_type = ref_type(item)
        comment: list[Part] | None = (
            [f"· comment: {item.comment}"] if item.comment else None
        )
        if item_type is None:
            ref: Part = f"id {item.id}"
            type_: str | None = item.type or "no type"
        else:
            ref = _ref(item_type, item.id)
            type_ = None
        lines.append(
            _release_row(ref=ref, type_=type_, title=item.display_title, tail=comment)
        )
    return _text(lines)


def format_collection(
    records: list[Any],
    username: str,
    page: int,
    total_results: int | None,
    next_page_cmd: str | None,
    *,
    folders: dict[int, str],
    fields: dict[int, CustomField] | None = None,
    filters: dict[str, str] | None = None,
    filtered: bool = False,
    stop: ScanStop | None = None,
    header_resent: bool = False,
) -> str:
    """`get collection`: one row per copy, the release titled like a search
    result, then the copy's folder by name (`folders`), the day it was added,
    its rating when set and, with the user's custom `fields` (`--fields`),
    `· Name: value` for each of its notes. A filter makes it a scan
    (`filtered`)."""
    counts = _page_counts(
        page,
        len(records),
        total_results,
        "records",
        filtered=filtered,
        stop=stop,
        header_resent=header_resent,
    )
    subject = " ".join(p for p in (username, _format_filters(filters)) if p)
    lines: list[Line] = [
        [_label("Collection"), f" {subject} ", Span(counts, "dim")],
        "",
    ]
    lines.extend(_collection_row(record, folders, fields) for record in records)
    lines.extend(_footer(next_page_cmd, capped=stop is not None))
    return _text(lines)


def _collection_row(
    record: Any, folders: dict[int, str], fields: dict[int, CustomField] | None
) -> Line:
    """One `get collection` row: the release titled like a search result,
    then the copy's folder by name, the day it was added, its rating when
    set and, with `fields`, `· Name: value` for each of its notes."""
    values = {} if fields is None else field_values(record, fields)
    release = getattr(record, "basic_information", None)
    labels = getattr(release, "labels", None) or []
    first = labels[0] if labels else None
    folder_id = getattr(record, "folder_id", None)
    added = getattr(record, "date_added", None)
    return _release_row(
        ref=_ref("release", record.id),
        title=artist_title(release),
        year=getattr(release, "year", None),
        label=getattr(first, "name", None),
        catno=getattr(first, "catalog_number", None),
        fmt=format_string(getattr(release, "formats", None)) or None,
        # `· folder 99` for a folder the list does not name.
        folder=None if folder_id is None else folders.get(folder_id, str(folder_id)),
        # The day in the timestamp's own offset, as `get release` and the
        # JSON `added` beside it give it.
        added=added.date().isoformat() if added else None,
        rating=getattr(record, "rating", None),
        tail=[" ".join(f"· {k}: {v}" for k, v in values.items())] if values else None,
    )


def format_collection_random(
    username: str,
    picked: list[Any],
    requested: int,
    population: int,
    read: CollectionRead | None,
    *,
    folders: dict[int, str],
    fields: dict[int, CustomField] | None,
    filters: dict[str, str],
) -> str:
    """`get collection --random`: the records drawn, as `get collection`
    rows in collection order, under `(3 of 250 records)`, or with a filter
    (`read`, the scan) `(2 of 12 matching records)` and why the scan
    stopped, if it did."""
    if read is None:
        counts = f"({len(picked):,} of {_records(population)})"
    elif read.total_records is None:
        counts = _whole_read(0, read)
    else:
        noun = "record" if population == 1 else "records"
        matching = f"{len(picked):,} of {population:,} matching {noun}"
        counts = f"({matching}{_stop_suffix(read)})"
    subject = " ".join(
        p for p in (username, _format_filters(filters), f"random {requested}") if p
    )
    lines: list[Line] = [[_label("Collection"), f" {subject} ", Span(counts, "dim")]]
    if picked:
        lines.append("")
    lines.extend(_collection_row(record, folders, fields) for record in picked)
    return _text(lines)


def format_collection_value(currency: str, amounts: dict[str, float]) -> str:
    """`get collection --value`: `Collection value (EUR): min 75.50 · median
    100.25 · max 250.00`, bare numbers after the ISO code, never a symbol."""
    words = {"minimum": "min", "median": "median", "maximum": "max"}
    values = " · ".join(f"{words[name]} {value:.2f}" for name, value in amounts.items())
    return _text([[Span("Collection value", "label"), f" ({currency}): {values}"]])


def _records(count: int) -> str:
    return f"{count:,} record{'' if count == 1 else 's'}"


def _whole_read(counted: int, read: CollectionRead, lead: str = "") -> str:
    """The header counts of a view of the whole collection: `(250 records)`,
    `(12 of 250 records)` when filters kept 12 or the read stopped short,
    then why it stopped and after how many records, each after `lead`; or
    that `--max-requests` ran out before the first page."""
    total = read.total_records
    if total is None:
        cap = "" if read.stop is None else f" {read.stop.max_requests}"
        return f"(--max-requests{cap} ran out before the scan started)"
    shown = _records(total) if counted == total else f"{counted:,} of {_records(total)}"
    return f"({lead}{shown}{_stop_suffix(read)})"


def _stop_suffix(read: CollectionRead) -> str:
    """Why a read of the whole collection stopped and after how many
    records, for its header counts, or nothing when it did not."""
    if read.stop is None:
        return ""
    # `scan stopped: rate limited, retry in 30s, after ...`
    sep = "" if read.stop.reason == "max_requests" else ","
    after = f"; {_scan_note(read.stop)}{sep} after {_records(read.records_read)}"
    return after + (_FRESH if read.stop.reason == "listing_changed" else "")


def format_collection_counts(
    username: str,
    key: str,
    counts: Counts,
    read: CollectionRead,
    *,
    filters: dict[str, str],
    top: int | None,
) -> str:
    """`get collection --count-by`: `value: count` per value, largest first
    (the `top` largest with `top`, then how many more there are), a label or
    artist with its ref, then the records with no value for `key`."""
    subject = " ".join(
        p for p in (username, _format_filters(filters), f"by {key}") if p
    )
    lines: list[Line] = [
        [
            _label("Collection"),
            f" {subject} ",
            Span(_whole_read(counts.records, read), "dim"),
        ],
    ]
    shown = counts.groups[:top]
    if shown:
        lines.append("")
    for group in shown:
        if group.ref is None or group.value == group.ref:
            name: list[Part] = [Span(group.ref, "ref") if group.ref else group.value]
        else:
            name = [group.value, " [", Span(group.ref, "ref"), "]"]
        lines.append([*name, f": {group.count:,}"])
    more = len(counts.groups) - len(shown)
    if more:
        lines.append([Span(f"… {more:,} more value{'' if more == 1 else 's'}", "dim")])
    missing = counts.without_value
    if missing:
        verb = "has" if missing == 1 else "have"
        noun = "year" if key == "decade" else key
        lines += ["", f"{_records(missing)} {verb} no {noun}"]
    return _text(lines)


def _copies_row(
    copies: list[Any],
    folders: dict[int, str],
    fields: dict[int, CustomField] | None,
    *,
    group: CopyGroup | None = None,
) -> list[Part]:
    """A `--distinct` group or a `--duplicates` release: the `get collection`
    row of its first copy, without the copy's folder, day added and rating,
    then how many copies and the folders they are in, and the first copy's
    `--fields`. `group` is the copies' group under `--distinct master`: the
    row then names its master and counts its releases, or says `no master`."""
    record = copies[0]
    release = getattr(record, "basic_information", None)
    labels = getattr(release, "labels", None) or []
    first = labels[0] if labels else None
    names = folders_of(folders, copies)
    values = {} if fields is None else field_values(record, fields)
    owned = _owned_mark(len(copies))
    master_ref = None
    tail = []
    if group is not None and group.kind == "master":
        master_ref = Span(group.ref, "ref")
        owned = Span(f"{owned.text}{_in_releases(group)}", "dim")
    elif group is not None:
        tail.append("· no master")
    if names:
        tail.append(f"· folder{'s' if len(names) > 1 else ''} {', '.join(names)}")
    tail += [f"· {name}: {value}" for name, value in values.items()]
    return _release_row(
        ref=_ref("release", record.id),
        title=artist_title(release),
        year=getattr(release, "year", None),
        label=getattr(first, "name", None),
        catno=getattr(first, "catalog_number", None),
        fmt=format_string(getattr(release, "formats", None)) or None,
        master_ref=master_ref,
        owned=owned,
        tail=[" ".join(tail)] if tail else None,
    )


def _in_releases(group: CopyGroup) -> str:
    """` in 2 releases`: how many releases a master's copies are of."""
    n = len(group.releases)
    return f" in {n} release{'' if n == 1 else 's'}"


# The last line of a `--distinct` or `--duplicates` view whose read stopped
# short.
_COPIES_PARTIAL = (
    "Copies and groups may be missing: only part of the collection was read."
)


def format_collection_distinct(
    username: str,
    kind: str,
    found: CopyGroups,
    read: CollectionRead,
    *,
    folders: dict[int, str],
    fields: dict[int, CustomField] | None,
    filters: dict[str, str],
) -> str:
    """`get collection --distinct`: one row per release or master, in the
    order of its first copy, whose row it is, with how many copies; by
    master, a release with none is a row of its own that says so. A read
    that stopped short ends in a note that copies and groups may be
    missing."""
    counted = [
        f"{n:,} {group_kind}{'' if n == 1 else 's'}{note}"
        for group_kind, note in (
            ("master", ""),
            ("release", " with no master" if kind == "master" else ""),
        )
        if (n := sum(group.kind == group_kind for group in found.groups))
    ]
    lead = " and ".join(counted) or ("none" if read.complete else "none found so far")
    subject = " ".join(
        p for p in (username, _format_filters(filters), f"by {kind}") if p
    )
    lines: list[Line] = [
        [
            _label("Distinct"),
            f" {subject} ",
            Span(_whole_read(found.records, read, f"{lead} in "), "dim"),
        ],
    ]
    if found.groups:
        lines.append("")
    lines.extend(
        _copies_row(
            group.records, folders, fields, group=group if kind == "master" else None
        )
        for group in found.groups
    )
    if not read.complete:
        lines += ["", _COPIES_PARTIAL]
    return _text(lines)


def format_collection_duplicates(
    username: str,
    kind: str,
    found: CopyGroups,
    read: CollectionRead,
    *,
    folders: dict[int, str],
    fields: dict[int, CustomField] | None,
    filters: dict[str, str],
) -> str:
    """`get collection --duplicates`: each release owned more than once as
    its row, or each master as `@m123 owned in 2 releases` (with the count
    of copies) and a row per release, indented; then, by master, the records
    with no master and, when the read stopped short, a note that copies and
    groups may be missing."""
    groups = found.groups
    if groups:
        copies = sum(len(group.records) for group in groups)
        many = f"{len(groups):,} {kind}{'' if len(groups) == 1 else 's'}"
        lead = f"{many} owned more than once, {copies:,} copies, in "
    else:
        lead = "none in " if read.complete else "none found so far in "
    subject = " ".join(
        p for p in (username, _format_filters(filters), f"by {kind}") if p
    )
    lines: list[Line] = [
        [
            _label("Duplicates"),
            f" {subject} ",
            Span(_whole_read(found.records, read, lead), "dim"),
        ],
    ]
    if groups:
        lines.append("")
    for group in groups:
        if kind == "release":
            lines.append(_copies_row(group.records, folders, fields))
            continue
        lines.append(
            [
                _ref("master", group.id),
                f" {_copies(len(group.records))}{_in_releases(group)}",
            ]
        )
        lines.extend(
            ["  ", *_copies_row(release, folders, fields)] for release in group.releases
        )
    missing = found.without_master
    if missing:
        one = missing == 1
        verbs = "has no master and is" if one else "have no master and are"
        note = f"{_records(missing)} {verbs} not checked"
        lines += ["", f"{note} (--duplicates release looks at their copies)."]
    if not read.complete:
        lines += ["", _COPIES_PARTIAL]
    return _text(lines)


def listing_grades(listing: Any) -> str | None:
    """`NM/VG+`: the media grade, then the sleeve's (`?` for a media grade
    Discogs did not send), each as its short code; a sleeve that is no grade
    (`Generic`) as sent."""
    media = short_grade(listing.condition)
    sleeve = short_grade(listing.sleeve_condition)
    if sleeve is None:
        return media
    return f"{media or '?'}/{sleeve}"


def _listing_row(listing: Any, ownership: Ownership | None) -> list[Part]:
    """A listing: its release (`listing N` when Discogs sent no release id),
    grades, price, origin and listing day, its status unless For Sale (only
    its seller sees other listings), then the `--owned` mark."""
    release = listing.release
    rid = release_id(listing)
    posted = listing.posted
    status = listing.status
    words = [
        listing_grades(listing),
        _price(listing.price),
        listing.ships_from and f"ships from {listing.ships_from}",
        posted and f"listed {posted.date().isoformat()}",
        status if status != "For Sale" else None,
    ]
    tail: list[list[Part]] = [[f"· {word}"] for word in words if word]
    if ownership is not None:
        tail.append([_owned_mark(ownership.owned(rid))])
    return _release_row(
        ref=f"listing {listing.id}" if rid is None else _ref("release", rid),
        title=listing_title(release),
        fmt=getattr(release, "format", None),
        tail=_joined(tail, " "),
    )


def _wants_note(wants: Wants | None, *, resent: bool) -> list[Line]:
    """Why an `--in-wantlist` page is empty: the wantlist read stopped short,
    so no listing could be judged (and the page has no row). `resent`
    (`--fresh`): the continuation reads the whole wantlist again, so only a
    higher cap moves it on."""
    if wants is None or wants.stop is None:
        return []
    stop = wants.stop
    again = _rerun_fresh(stop)
    if stop.reason == "max_requests" and resent:
        again = (
            " --fresh reads it again on every run, so continue with a higher "
            "--max-requests."
        )
    total = "" if wants.total is None else f" of {wants.total:,}"
    return [
        [
            _label("Wantlist"),
            (
                f" the read {_stopped(stop)} ({wants.read:,}{total} wants read), "
                "so no "
                "listing was scanned: a listing is kept only against the whole "
                f"wantlist.{again}"
            ),
        ],
    ]


def format_inventory(
    listings: list[Any],
    username: str,
    page: int,
    total_results: int | None,
    next_page_cmd: str | None,
    *,
    condition: str | None,
    sleeve: str | None,
    filters: dict[str, str],
    in_wantlist: bool,
    filtered: bool,
    stop: ScanStop | None,
    skipped_currency: int,
    wants: Wants | None,
    wants_resent: bool,
    ownership: Ownership | None,
) -> str:
    """`get inventory`: one row per listing of `username`, under a header
    naming the filters, the minimum grades (short codes) as
    `condition≥NM sleeve≥VG+`, with how many listings priced in another
    currency were skipped."""
    skipped = None
    if skipped_currency:
        where = "another currency" if skipped_currency == 1 else "other currencies"
        noun = "listing" if skipped_currency == 1 else "listings"
        skipped = f"{skipped_currency:,} {noun} in {where} skipped"
    # A wantlist read that stopped short explains itself in `_wants_note()`.
    counts = _page_counts(
        page,
        len(listings),
        total_results,
        "listings",
        filtered=filtered,
        stop=stop,
        wantlist_resent=wants_resent and wants is not None and wants.stop is None,
        note=skipped,
    )
    grades = [
        f"{name}≥{code}"
        for name, code in (("condition", condition), ("sleeve", sleeve))
        if code
    ]
    subject = " ".join(
        p
        for p in (
            username,
            "in wantlist" if in_wantlist else "",
            *grades,
            _format_filters(filters),
        )
        if p
    )
    lines: list[Line] = [[_label("Inventory"), f" {subject} ", Span(counts, "dim")], ""]
    lines += _wants_note(wants, resent=wants_resent)
    lines += [_listing_row(listing, ownership) for listing in listings]
    lines.extend(_ownership_note(ownership))
    lines.extend(_footer(next_page_cmd, capped=stop is not None))
    return _text(lines)


def _format_filters(filters: dict[str, str] | None) -> str:
    """Render applied filters for a list header: `year=1994 label="R & S"`."""
    if not filters:
        return ""
    parts = []
    for key, value in filters.items():
        shown = f'"{value}"' if " " in value else value
        parts.append(f"{key}={shown}")
    return " ".join(parts)


def _profile(text: str | None) -> list[Line]:
    """`Profile: ...`: the markup converted, truncated, on one line."""
    parts = markup.profile(text)
    if not plain(parts):
        return []
    return [[_label("Profile"), " ", *_joined(markup.split_lines(parts), " ")]]


def _paragraph(label: str, parts: list[Part]) -> list[Line]:
    """`Notes: ...`: converted markup kept whole, its line breaks kept. The
    continuation lines are indented: nothing in the text may start a line
    at column 0, where it could pass for CLI framing."""
    if not plain(parts):
        return []
    first, *rest = markup.split_lines(parts)
    return [
        [_label(label), " ", *first],
        *(["  ", *part] if plain(part).strip() else "" for part in rest),
    ]


def format_artist(artist: Any) -> str:
    """Format an artist profile view."""
    lines: list[Line] = [
        [_ref("artist", artist.id), f' [artist] "{artist.name}"'],
    ]

    lines.extend(_profile(getattr(artist, "profile", None)))

    urls = urls_short(getattr(artist, "urls", None))
    if urls:
        lines.append([_label("URLs"), f" {urls}"])

    current, former = split_members(artist)
    if current:
        lines.append([_label("Members"), " ", *named_refs(current, "artist")])
    if former:
        lines.append([_label("Former"), " ", *named_refs(former, "artist")])

    return _text(lines)


def named_refs(items: list[Any], entity_type: str) -> list[Part]:
    """`Name [@a123], Other [@a456]`: every navigable name carries its ref."""
    names: list[list[Part]] = []
    for item in items:
        name = field(item, "name") or "Unknown"
        item_id = field(item, "id")
        names.append(
            [name, " [", _ref(entity_type, item_id), "]"] if item_id else [name]
        )
    return _joined(names, ", ")


def format_label_releases(
    releases: list[Any],
    label_ref: str,
    label_name: str,
    page: int,
    total_results: int | None,
    next_page_cmd: str | None,
    *,
    filtered: bool = False,
    stop: ScanStop | None = None,
    dropped: int = 0,
    header_resent: bool = False,
    owned: bool = False,
    wanted: bool = False,
) -> str:
    """Format a label's catalogue (client-side `--year` scans are `filtered`),
    noting the `dropped` rows that repeated the row before them."""
    noun = "row" if dropped == 1 else "rows"
    counts = _page_counts(
        page,
        len(releases),
        total_results,
        "results",
        filtered=filtered,
        stop=stop,
        header_resent=header_resent,
        note=f"{dropped:,} repeated {noun} dropped" if dropped else None,
    )
    lines: list[Line] = [
        [
            "Releases on ",
            Span(label_ref, "ref"),
            f' "{label_name}" ',
            Span(counts, "dim"),
        ],
        "",
    ]
    lines.extend(
        _release_row(
            ref=_ref("release", rel.id),
            title=rel.title,
            artist=getattr(rel, "artist", None),
            year=getattr(rel, "year", None),
            catno=getattr(rel, "catalog_number", None),
            fmt=getattr(rel, "format", None),
            **community_counts(rel),
            owned=_stat_owned(owned, rel),
            wanted=_stat_wanted(wanted, rel),
        )
        for rel in releases
    )
    lines.extend(_footer(next_page_cmd, capped=stop is not None))
    return _text(lines)


def format_artist_releases(
    releases: list[Any],
    artist_ref: str,
    artist_name: str,
    page: int,
    total_results: int | None,
    next_page_cmd: str | None,
    *,
    filtered: bool = False,
    stop: ScanStop | None = None,
    header_resent: bool = False,
    owned: bool = False,
    wanted: bool = False,
) -> str:
    """Format artist releases/discography."""
    counts = _page_counts(
        page,
        len(releases),
        total_results,
        "results",
        filtered=filtered,
        stop=stop,
        header_resent=header_resent,
    )
    lines: list[Line] = [
        [
            "Releases by ",
            Span(artist_ref, "ref"),
            f' "{artist_name}" ',
            Span(counts, "dim"),
        ],
        "",
    ]

    lines.extend(
        _release_row(
            ref=_ref(getattr(rel, "type", "release"), rel.id),
            type_=getattr(rel, "type", "release"),
            title=rel.title,
            year=getattr(rel, "year", None),
            label=getattr(rel, "label", None),
            fmt=getattr(rel, "format", None),
            role=getattr(rel, "role", None),
            **community_counts(rel),
            owned=_stat_owned(owned, rel),
            wanted=_stat_wanted(wanted, rel),
        )
        for rel in releases
    )
    lines.extend(_footer(next_page_cmd, capped=stop is not None))
    return _text(lines)


def format_label(label: Any) -> str:
    """Format a label profile view."""
    lines: list[Line] = [[_ref("label", label.id), f' [label] "{label.name}"']]

    lines.extend(_profile(getattr(label, "profile", None)))

    urls = urls_short(getattr(label, "urls", None))
    if urls:
        lines.append([_label("URLs"), f" {urls}"])

    parent = getattr(label, "parent_label", None)
    if parent:
        lines.append([_label("Parent"), " ", *named_refs([parent], "label")])

    sub_labels = getattr(label, "sub_labels", None)
    if sub_labels:
        lines.append([_label("Sub-labels"), " ", *named_refs(sub_labels, "label")])

    return _text(lines)


def _market(num_for_sale: int, lowest_price: float | None) -> list[Part]:
    """`Market: 9 for sale from 9.36`, a bare amount in the buyer currency."""
    sale = f" {num_for_sale:,} for sale"
    if lowest_price is not None:
        sale += f" from {lowest_price:.2f}"
    return [_label("Market"), sale]


def format_master(master: Any) -> str:
    """Format a master release detail view."""
    artists = _artist_parts(getattr(master, "artists", None))
    year = known_year(getattr(master, "year", None)) or ""
    year_str = f" ({year})" if year else ""

    lines: list[Line] = [
        [
            _ref("master", master.id),
            f' [master] "{master.title}" by ',
            *artists,
            year_str,
        ]
    ]

    lines.extend(_genre_lines(master))

    main_release = getattr(master, "main_release", None)
    if main_release:
        lines.append([_label("Main release"), " ", _ref("release", main_release)])

    num_for_sale = getattr(master, "num_for_sale", None)
    if num_for_sale is not None:
        lines.append(_market(num_for_sale, getattr(master, "lowest_price", None)))

    tracklist = getattr(master, "tracklist", None)
    if tracklist:
        lines.append("")
        lines.append([_label("Tracklist")])
        lines.extend(_format_track_lines(tracklist))

    return _text(lines)


def format_master_versions(
    versions: list[Any],
    master_ref: str,
    master_title: str,
    page: int,
    total_results: int | None,
    next_page_cmd: str | None,
    *,
    filtered: bool = False,
    stop: ScanStop | None = None,
    header_resent: bool = False,
    owned: bool = False,
    wanted: bool = False,
    market: MarketRead | None = None,
    misses: dict[int, str] | None = None,
) -> str:
    """Format master release versions (`--release-type` scans are `filtered`).
    Under `--market` each row read ends in its Marketplace numbers, or in the
    `--cached` miss that left it unchecked (`misses`, by release id, the error
    message); a read that stopped short says which rows were not checked."""
    counts = _page_counts(
        page,
        len(versions),
        total_results,
        "versions",
        filtered=filtered,
        stop=stop,
        header_resent=header_resent,
    )
    lines: list[Line] = [
        [
            "Versions of ",
            Span(master_ref, "ref"),
            f' "{master_title}" ',
            Span(counts, "dim"),
        ],
        "",
    ]

    misses = misses or {}
    lines.extend(
        _release_row(
            ref=_ref("release", ver.id),
            year=release_date(getattr(ver, "released", None)),
            country=getattr(ver, "country", None),
            label=getattr(ver, "label", None),
            catno=getattr(ver, "catalog_number", None),
            fmt=getattr(ver, "format", None),
            **community_counts(ver),
            owned=_stat_owned(owned, ver),
            wanted=_stat_wanted(wanted, ver),
            tail=_market_or_miss(market, misses, ver.id),
        )
        for ver in versions
    )
    lines.extend(_market_note(market))
    if misses:
        lines += ["", "Rerun without --cached to check the rows marked ✗."]
    lines.extend(_footer(next_page_cmd, capped=stop is not None))
    return _text(lines)


def _market_or_miss(
    market: MarketRead | None, misses: dict[int, str], row_id: int
) -> list[Part] | None:
    """A `--market` row's tail: its numbers, its `--cached` miss, or nothing
    for a row not checked."""
    if row_id in misses:
        return [Span("· ✗", "error"), f" {misses[row_id]}"]
    if market is not None and row_id in market.markets:
        return _market_tail(market.markets[row_id])
    return None


def _market_note(market: MarketRead | None) -> list[Line]:
    """Why some `--market` rows have no numbers: the lookups stopped short."""
    if market is None or market.stop is None:
        return []
    if market.unsent:
        who = "the listing"
    elif market.stop.reason == "rate_limited":
        who = "a lookup"
    else:
        who = "the lookups"
    checked = f"{market.rows_read:,} of {market.rows:,} rows checked"
    return [
        "",
        [
            _label("Market"),
            (
                f" {who} {_stopped(market.stop)} ({checked}): "
                'rows without "for sale:" were not checked.'
            ),
        ],
    ]


def _price(price: Any) -> str | None:
    """`EUR 20.00`: an SDK `Price` with the ISO code Discogs sent, never a symbol.

    A dollar sign would be ambiguous (USD, CAD, AUD) and wrong for anything else.
    None when the price carries no value.
    """
    value = getattr(price, "value", None)
    if value is None:
        return None
    currency = getattr(price, "currency", None)
    return f"{currency} {value:.2f}" if currency else f"{value:.2f}"


def format_price_guide(
    release: Any,
    price_suggestions: Any,
    marketplace_stats: Any,
) -> str:
    """Format price guide for a release."""
    artists = _artist_parts(getattr(release, "artists", None))
    year = getattr(release, "year", None) or ""
    year_str = f" ({year})" if year else ""

    lines: list[Line] = [
        [
            _label("Price Guide"),
            " ",
            _ref("release", release.id),
            f' "{release.title}" by ',
            *artists,
            year_str,
        ],
        "",
    ]

    conditions: Any = getattr(price_suggestions, "conditions", None)

    if conditions:
        for cond in GRADES:
            if cond in conditions:
                amount = _price(conditions[cond])
                if amount is not None:
                    name = f"{cond}:"  # one of the names above, never Discogs'
                    pad = " " * (30 - len(name))
                    lines.append([Span(name, "label"), f"{pad} {amount}"])
    else:
        lines.append("  No price suggestions available")

    lines.append("")

    num_for_sale = getattr(marketplace_stats, "num_for_sale", None)
    lowest = _price(getattr(marketplace_stats, "lowest_price", None))
    market: list[list[Part]] = []
    if num_for_sale is not None:
        market.append([_label("For sale"), f" {num_for_sale:,}"])
    if lowest is not None:
        market.append([_label("Lowest"), f" {lowest}"])
    if market:
        lines.append(_joined(market, " · "))

    return _text(lines)


def format_release(
    release: Any,
    *,
    verbose: bool = False,
    compact: bool = False,
    master_year: int | str | None = None,
    master_error: str | None = None,
) -> str:
    """Format a full release detail view.

    `verbose` appends notes, credits, identifiers, and companies: the facets
    that matter when identifying a pressing or asking who worked on it (the
    image URLs are in JSON output only). `compact` replaces the tracklist with a
    one-line `Tracks:` summary; `tracks @r...` is the dedicated tracklist
    view. Under `--master-year`, the `Master:` line ends in the master's year
    (`master_year`), or in why it was not read (`master_error`, a message).
    """
    artists = _artist_parts(getattr(release, "artists", None))
    year = known_year(getattr(release, "year", None)) or ""
    year_str = f" ({year})" if year else ""

    lines: list[Line] = [
        [
            _ref("release", release.id),
            f' [release] "{release.title}" by ',
            *artists,
            year_str,
        ]
    ]

    label = _label_parts(getattr(release, "labels", None))
    if plain(label):
        lines.append([_label("Label"), " ", *label])

    fmt = format_string(getattr(release, "formats", None))
    if fmt:
        lines.append([_label("Format"), f" {fmt}"])

    country = getattr(release, "country", None)
    released = release_date(getattr(release, "released", None))
    # `released` repeats the header year unless it carries a month/day.
    origin: list[list[Part]] = []
    if country:
        origin.append([_label("Country"), f" {country}"])
    if released and released != str(year):
        origin.append([_label("Released"), f" {released}"])
    added = getattr(release, "date_added", None)
    if added:
        # The day in the timestamp's own offset, not converted to UTC or local.
        origin.append([_label("Added"), f" {added.date().isoformat()}"])
    if origin:
        lines.append(_joined(origin, " · "))

    lines.extend(_genre_lines(release))

    community = getattr(release, "community", None)
    if community:
        rating = community_rating(getattr(community, "rating", None))
        if rating:
            lines.append([_label("Rating"), f" {rating}"])

        have = getattr(community, "have", None)
        want = getattr(community, "want", None)
        if have is not None and want is not None:
            lines.append(
                [_label("Have"), f" {have:,} · ", _label("Want"), f" {want:,}"]
            )

    num_for_sale = getattr(release, "num_for_sale", None)
    if num_for_sale is not None:
        lines.append(_market(num_for_sale, getattr(release, "lowest_price", None)))

    master_id = getattr(release, "master_id", None)
    if master_id:
        master: list[Part] = [_label("Master"), " ", _ref("master", master_id)]
        if master_error:
            master += [" ", Span("· ✗", "error"), f" {master_error}"]
        elif master_year:
            master.append(f" ({master_year})")
        lines.append(master)

    if verbose:
        lines.extend(
            _paragraph("Notes", markup.parse(getattr(release, "notes", None) or ""))
        )

    tracklist = getattr(release, "tracklist", None) or []
    if tracklist and compact:
        lines.append([_label("Tracks"), f" {track_summary(tracklist)}"])
    elif tracklist:
        lines.append("")
        lines.append([_label("Tracklist")])
        lines.extend(_format_track_lines(tracklist))

    if verbose:
        for section in (_credit_lines, _identifier_lines, _company_lines):
            lines.append("")
            lines.extend(section(release))

    return _text(lines)


def format_search_results(
    results: list[Any],
    query: str,
    type_filter: str | None,
    page: int,
    total_results: int | None,
    next_page_cmd: str | None,
    filters: dict[str, str] | None = None,
    *,
    filtered: bool = False,
    stop: ScanStop | None = None,
    ownership: Ownership | None = None,
    wants: Wants | None = None,
) -> str:
    """Format search results as compact text.

    The `[type]` tag is shown only for untyped searches; with a type filter the
    ref prefix already carries it. Release rows carry country, catalog number,
    community have and want counts, and the master ref so an agent can pick
    and navigate without a detail call. A result of an unknown or missing type
    has no ref: its row starts with `id N` and always shows its tag.
    """
    head = _search_head(query, type_filter, filters)
    counts = _page_counts(
        page, len(results), total_results, "results", filtered=filtered, stop=stop
    )
    lines: list[Line] = [[*head, " ", Span(counts, "dim")], ""]

    for result in results:
        result_type = ref_type(result)
        if result_type is None:
            lines.append(
                _release_row(
                    ref=f"id {result.id}",
                    type_=result.type or "no type",
                    title=result.title,
                )
            )
            continue
        ref = _ref(result_type, result.id)
        show_type = None if type_filter else result_type

        if result_type in ("release", "master"):
            label_list = getattr(result, "label", None)
            fmt_list = getattr(result, "format", None)
            master_id = getattr(result, "master_id", None)
            master_ref = (
                _ref("master", master_id)
                if result_type == "release" and master_id
                else None
            )
            lines.append(
                _release_row(
                    ref=ref,
                    type_=show_type,
                    title=result.title,
                    year=getattr(result, "year", None),
                    country=getattr(result, "country", None),
                    label=label_list[0] if label_list else None,
                    catno=getattr(result, "catalog_number", None),
                    fmt=", ".join(fmt_list) if fmt_list else None,
                    **community_counts(result),
                    master_ref=master_ref,
                    owned=_owned(ownership, result),
                    wanted=_wants_mark(wants, result),
                )
            )
        else:
            lines.append(_release_row(ref=ref, type_=show_type, title=result.title))

    lines.extend(_ownership_note(ownership))
    lines.extend(_wanted_note(wants))
    lines.extend(_footer(next_page_cmd, capped=stop is not None))
    return _text(lines)


def _search_head(
    query: str, type_filter: str | None, filters: dict[str, str] | None
) -> list[Part]:
    """`Search: release "query" artist="Nine Inch Nails"`: what was searched."""
    subject = " ".join(
        p for p in (f'"{query}"' if query else "", _format_filters(filters)) if p
    )
    searched = " ".join(p for p in (type_filter or "all", subject) if p)
    return [_label("Search"), f" {searched}"]


def _utc_day(moment: datetime | None) -> str | None:
    """`YYYY-MM-DD`: the UTC day of an aware timestamp."""
    return moment.astimezone(UTC).date().isoformat() if moment else None


def added_day(release: Any) -> str | None:
    """The UTC day a release was added: the day `--added-since` compares, so
    a row never shows a day before the cutoff it passed."""
    return _utc_day(getattr(release, "date_added", None))


def format_added_releases(
    releases: list[Any],
    *,
    query: str,
    filters: dict[str, str],
    since: str,
    total: int,
    complete: bool,
    boundary: ReleaseBoundary | None,
    max_requests: int | None,
) -> str:
    """`search release ... --added-since`: looked-up releases, newest first,
    each row ending in its added day. `total` counts the window before an
    explicit `--limit` cut it to `releases`. Below the rows comes `boundary`,
    the first release before the cutoff, with its timestamp in UTC like the
    rows' days; an incomplete window has none and ends with a note naming the
    cap that stopped it."""
    shown = len(releases)
    count = f"{total:,}" if shown == total else f"{shown} of {total:,}"
    head = _search_head(query, "release", filters)
    lines: list[Line] = [
        [
            *head,
            f" added since {since} ",
            Span(f"({count} results, newest first)", "dim"),
        ],
        "",
    ]
    for rel in releases:
        labels = getattr(rel, "labels", None) or []
        master_id = getattr(rel, "master_id", None)
        lines.append(
            _release_row(
                ref=_ref("release", rel.id),
                title=artist_title(rel),
                year=getattr(rel, "year", None),
                country=getattr(rel, "country", None),
                label=getattr(labels[0], "name", None) if labels else None,
                catno=getattr(labels[0], "catalog_number", None) if labels else None,
                fmt=format_string(getattr(rel, "formats", None)) or None,
                added=added_day(rel),
                master_ref=_ref("master", master_id) if master_id else None,
            )
        )
    if boundary is not None:
        added = boundary.date_added.astimezone(UTC).isoformat().replace("+00:00", "Z")
        if releases:
            lines.append("")
        note = (
            "first release before the cutoff (no local --release-type filter applied)"
        )
        lines.append(
            [
                _label("Boundary"),
                " ",
                _ref("release", boundary.id),
                f" · added {added} · {note}",
            ]
        )
    if not complete:
        lines += [
            "",
            (
                f"Stopped at --max-requests {max_requests}: the result may be "
                "incomplete. Rerun with a higher --max-requests to look further; "
                "the lookups already made are cached and cost nothing."
            ),
        ]
    return _text(lines)


# Discogs serves 60 req/min to any credentials and rejects a request without
# them (401). Consumer key/secret identify an app, not a user, so user-only
# endpoints such as price suggestions refuse them.
_AUTH_LABELS: dict[AuthMode, str] = {
    "token": "token configured (environment, not checked)",
    "oauth": "oauth configured (environment, not checked)",
    "consumer": "consumer configured (app only, not a user, not checked)",
    "none": "none (no credentials: Discogs rejects every request)",
}


def format_status(
    version: str, auth_mode: AuthMode, cache_dir: Path | None, *, stored: bool
) -> str:
    """Format status output. `stored`: the token came from the Keychain;
    `cache_dir` is None when it has no location."""
    auth_str = (
        f"token configured ({keychain.NAME}, not checked)"
        if stored
        else _AUTH_LABELS[auth_mode]
    )
    return _text(
        [
            f"agent-discogs v{version}",
            [_label("Auth"), f" {auth_str}"],
            [
                _label("Cache"),
                f" {UNKNOWN_CACHE_DIR if cache_dir is None else cache_dir} ",
                Span(f"({CACHE_TTL_LABEL} TTL)", "dim"),
            ],
        ]
    )


def format_whoami(username: str, auth_mode: AuthMode, *, stored: bool) -> str:
    """`auth whoami`: the user behind the credentials, their mode and where
    they come from. `stored`: the token came from the Keychain."""
    source = keychain.NAME if stored else "environment"
    return _text(
        [
            [_label("User"), f" {username}"],
            [_label("Auth"), f" {auth_mode} (from the {source})"],
        ]
    )


# What a backup holds, by kind: its name, one of its entries and several.
_BACKUPS: dict[BackupKind, tuple[str, str, str]] = {
    "collection": ("Collection", "copy", "copies"),
    "wantlist": ("Wantlist", "want", "wants"),
    "lists": ("Lists", "list", "lists"),
}


def format_backup(backup: Backup) -> str:
    """A saved backup: how many entries, and the file they are in."""
    name, one, many = _BACKUPS[backup.kind]
    if backup.selection:
        name = "Selected lists"
    what = f"{backup.count} {one if backup.count == 1 else many}"
    return _text([[_label(name), f" {what} saved to {backup.path}"]])


def format_backup_failed(kind: BackupKind) -> str:
    """The line before the error of a backup of `backup all`."""
    return _text([[_label(_BACKUPS[kind][0]), " not saved"]])


def format_tracklist(release: Any) -> str:
    """Format just the tracklist from a release."""
    artists = _artist_parts(getattr(release, "artists", None))
    year = getattr(release, "year", None) or ""
    year_str = f" ({year})" if year else ""

    lines: list[Line] = [
        [
            _label("Tracklist"),
            " ",
            _ref("release", release.id),
            f' "{release.title}" by ',
            *artists,
            year_str,
        ],
        "",
    ]

    tracklist = getattr(release, "tracklist", None) or []
    if not tracklist:
        lines.append("  (no tracklist available)")
        return _text(lines)

    lines.extend(_format_track_lines(tracklist))

    return _text(lines)
