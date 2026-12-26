"""Reading one release, its Marketplace numbers or its suggested prices, for
the CLI or any other caller.

The model for an operation: it takes an `Invocation` and says what to read in
keyword arguments, returns the SDK's data and any partial failure as an
`errors.Failure`, and raises what fails it whole. It never prints, serializes,
exits or sees an output mode, and what it returns is already read, so showing
it sends nothing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from discogs_sdk import CacheMissError, NotFoundError

from agent_discogs import account
from agent_discogs.errors import Entity, Failure, classify
from agent_discogs.refs import make_ref
from agent_discogs.rows import known_year
from agent_discogs.wantlist import Market, market_of

if TYPE_CHECKING:
    from discogs_sdk import CurrencyCode

    from agent_discogs.client import Invocation


@dataclass(frozen=True)
class ReleaseResult:
    """A release and, when its master's year was asked for, that year or why
    it was not read. Both stay None for a release without a master, and for a
    master without a known year."""

    release: Any
    master_year: int | str | None = None
    master_failure: Failure | None = None


def read_release(
    invocation: Invocation, release_id: int, *, master_year: bool = False
) -> ReleaseResult:
    """The release, with its master's year when `master_year` asks for it.

    A master that is not cached (`cache_only`) or that Discogs no longer has
    leaves the release whole, with `master_failure`. Any other failure is
    raised: of the release, which is read first, so no master request follows
    it, or of the master, the refusal of a spent `request_budget()` included.
    """
    release = invocation.client().releases.get(release_id)
    # The SDK's proxies send their request when a field is first read.
    _ = release.id
    master_id = release.master_id if master_year else None
    if not master_id:
        return ReleaseResult(release)
    try:
        year = known_year(invocation.client().masters.get(master_id).year)
    except (CacheMissError, NotFoundError) as exc:
        entity = Entity("master", make_ref("master", master_id))
        failure = classify(invocation, exc, entity)
        return ReleaseResult(release, master_failure=failure)
    return ReleaseResult(release, master_year=year)


@dataclass(frozen=True)
class StatsResult:
    """A release, for its community numbers, with its Marketplace `stats` as
    Discogs sent them and as numbers (`market`)."""

    release: Any
    stats: Any
    market: Market


def read_stats(
    invocation: Invocation, release_id: int, *, currency: CurrencyCode | None = None
) -> StatsResult:
    """The release, then its Marketplace stats, priced in `currency` (sent as
    `curr_abbr`), else in the account's. Two requests, the release first: one
    that does not exist sends no stats request, and a failure of either is
    raised rather than leave half the numbers."""
    account.check_currency(currency)
    release = read_release(invocation, release_id).release
    stats = release.marketplace_stats.get(curr_abbr=currency)
    # Reads the stats: `market_of()` reads a field of the lazy proxy.
    return StatsResult(release, stats, market_of(stats))


@dataclass(frozen=True)
class PriceResult:
    """Discogs' price `suggestions` per condition and the Marketplace `stats`
    of a release, and the `release` itself when it was asked for."""

    suggestions: Any
    stats: Any
    release: Any = None


def read_price(
    invocation: Invocation,
    release_id: int,
    *,
    details: Literal["first", "last"] | None = None,
) -> PriceResult:
    """The price suggestions, then the Marketplace stats: two requests, and a
    third for the release with `details`, which says when it is sent.

    `last` spends the least on a release that has no prices to show: an
    account without seller settings, or an unknown release, fails on the
    first request. `first` gets the release before anything can fail on the
    prices, so it is cached for the next lookup. Any failure is raised.
    """
    release = invocation.client().releases.get(release_id)
    if details == "first":
        _ = release.id
    suggestions = release.price_suggestions.get()
    _ = suggestions.conditions
    stats = release.marketplace_stats.get()
    _ = stats.num_for_sale
    if details == "last":
        _ = release.id
    return PriceResult(suggestions, stats, None if details is None else release)
