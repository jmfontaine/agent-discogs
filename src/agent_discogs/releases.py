"""Reading one release, for the CLI or any other caller.

The model for an operation: it takes an `Invocation` and says what to read in
keyword arguments, returns the SDK's data and any partial failure as an
`errors.Failure`, and raises what fails it whole. It never prints, serializes,
exits or sees an output mode, and what it returns is already read, so showing
it sends nothing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from discogs_sdk import CacheMissError, NotFoundError

from agent_discogs.errors import Entity, Failure, classify
from agent_discogs.refs import make_ref
from agent_discogs.rows import known_year

if TYPE_CHECKING:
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
    master_id = release.master_id
    if not master_year or not master_id:
        return ReleaseResult(release)
    try:
        year = known_year(invocation.client().masters.get(master_id).year)
    except (CacheMissError, NotFoundError) as exc:
        entity = Entity("master", make_ref("master", master_id))
        failure = classify(invocation, exc, entity)
        return ReleaseResult(release, master_failure=failure)
    return ReleaseResult(release, master_year=year)
