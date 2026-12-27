"""One lookup over several refs, in order: each input's outcome as soon as it
is known, a failed input included.

`run_batch()` owns the rules every such run follows, the CLI's or not: what
rejects the whole batch before its first request, how each ref is resolved,
which failure is one input's own, and where a request cap ends the batch. What
to read for a ref is the caller's `read`, so this module knows no lookup, and
what becomes of an outcome (output, progress, a file) is its consumer's."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Generator, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Generic, Literal, TypeVar

from discogs_sdk import RequestBudgetExhaustedError

from agent_discogs import account
from agent_discogs.errors import Entity, Failure, classify
from agent_discogs.pagination import max_requests_error
from agent_discogs.refs import LOOKUPS, Target, resolve, resolve_typed

if TYPE_CHECKING:
    from agent_discogs.account import UserFeature
    from agent_discogs.client import Invocation

T = TypeVar("T")

# Why an input is incomplete: the reasons a read stops (`pagination.ScanStop`),
# or a row whose own lookup is not in the cache under `cache_only`.
StopReason = Literal["max_requests", "rate_limited", "listing_changed", "cache_miss"]

# What a batch over refs of every type is about, which no single lookup names.
_ANY = "entity"


@dataclass(frozen=True)
class Answer(Generic[T]):
    """What `read` returns for one input: the `value`, why its read stopped
    short, if it did, and whether a row of it is `missed`: not cached under
    `cache_only`, which fails the input though its other rows are there."""

    value: T
    stop_reason: StopReason | None = None
    missed: bool = False


@dataclass(frozen=True)
class Outcome(Generic[T]):
    """What came of the input at `position`: its `result`, whole or as far as
    it was read (`stop_reason`), or its `failure`. `refused` marks the input
    whose request the cap refused, the last outcome of its batch; its `result`
    is None when nothing of it could be read."""

    position: int
    ref: str
    result: T | None = None
    failure: Failure | None = None
    stop_reason: StopReason | None = None
    missed: bool = False
    refused: bool = False

    @property
    def kind(self) -> Literal["result", "incomplete", "error"]:
        if self.failure is not None:
            return "error"
        return "result" if self.stop_reason is None else "incomplete"

    @property
    def failed(self) -> bool:
        """Whether the batch as a whole failed at this input. A stop alone is
        no failure."""
        return self.failure is not None or self.missed


def run_batch(
    invocation: Invocation,
    lookup: str | None,
    inputs: Iterable[tuple[int, str]],
    read: Callable[[Target], Answer[T]],
    *,
    max_requests: int | None = None,
    marks: UserFeature | None = None,
) -> Generator[Outcome[T]]:
    """`read` each of `inputs`, a position and a ref, for `lookup` (a
    `refs.LOOKUPS` key), and yield its `Outcome` before the next one is
    looked up. A `lookup` of None takes typed refs of every type, which `read`
    tells apart by `Target.type`; a raw number is then no ref.

    What rejects the batch is raised here, before a request and before the
    first outcome is asked for: an unknown lookup, a cap below 1, credentials
    that name no user for a lookup, or `marks`, of the user's own data, a
    client that cannot be built. After that every failure is one input's, a
    ref that names the wrong entity and a 429 included, and the later inputs
    still run.

    `max_requests` caps the HTTP sends of the whole batch; cache hits are
    free, also once it is spent. The first request past it ends the batch at
    its input: later ones are not read, not even from the cache. The cap is
    the SDK's `request_budget()`, open from the first outcome until the batch
    has no more or is closed, so a request the consumer sends between two
    outcomes counts too; one of those refused is the consumer's own error,
    which ends nothing here. Consume the batch under `contextlib.closing()`,
    which ends the cap on an early stop and on an error of the consumer, and
    from first to last in one execution context, which is where the SDK keeps
    its budget: there, end a batch before going on with one it was started in.

    Inputs run once each, in the order and at the positions given, a repeated
    ref included, and are taken one at a time. No outcome is kept.
    """
    if lookup is not None and lookup not in LOOKUPS:
        msg = f"unknown lookup {lookup!r}"
        raise ValueError(msg)
    bad_cap = max_requests_error(max_requests)
    if bad_cap:
        raise ValueError(bad_cap)
    account.connect(invocation, lookup or _ANY, marks=marks)
    return _outcomes(invocation, lookup, inputs, read, max_requests)


def _outcomes(
    invocation: Invocation,
    lookup: str | None,
    inputs: Iterable[tuple[int, str]],
    read: Callable[[Target], Answer[T]],
    max_requests: int | None,
) -> Generator[Outcome[T]]:
    if max_requests is None:
        cap, last_send = contextlib.nullcontext(), None
    else:
        cap = invocation.client().request_budget(max_requests)
        last_send = invocation.trace.sends + max_requests
    with cap:
        for position, ref in inputs:
            outcome = [_outcome(invocation, lookup, position, ref, read, last_send)]
            refused = outcome[0].refused
            # Handed over, not kept: the consumer decides how long it lives.
            yield outcome.pop()
            if refused:
                return


def _outcome(
    invocation: Invocation,
    lookup: str | None,
    position: int,
    ref: str,
    read: Callable[[Target], Answer[T]],
    last_send: int | None,
) -> Outcome[T]:
    """`last_send` is the `Trace.sends` at which the batch's cap is spent."""
    trace = invocation.trace
    refusals = trace.refusals

    def cap_refused() -> bool:
        # A batch that `read` runs has a cap of its own, whose refusals leave
        # this one with sends to spare.
        spent = last_send is not None and trace.sends >= last_send
        return spent and trace.refusals > refusals

    try:
        answer = read(resolve(ref, lookup) if lookup else resolve_typed(ref))
    except RequestBudgetExhaustedError:
        return Outcome(position, ref, stop_reason="max_requests", refused=True)
    # classify() maps every exception to the facts of a failure, so catching
    # broadly is the point.
    except Exception as exc:  # noqa: BLE001
        failure = classify(invocation, exc, Entity(lookup or _ANY, ref))
        return Outcome(position, ref, failure=failure, refused=cap_refused())
    # A read that keeps what it has when a request is refused answers in part.
    refused = cap_refused()
    stop = answer.stop_reason or ("cache_miss" if answer.missed else None)
    return Outcome(
        position,
        ref,
        answer.value,
        stop_reason="max_requests" if refused else stop,
        missed=answer.missed,
        refused=refused,
    )
