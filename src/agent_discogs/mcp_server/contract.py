"""What every tool takes and answers with, whatever it reads: which cached answers it
may use and how many requests it may send; how complete the answer is, where it stopped,
the call that continues it, its error and its cost.

The models are the published schemas, so their docstrings and descriptions are read by
clients. A field of an answer's contract is always sent, null when it does not apply or
is not known. A field of Discogs data is left out when Discogs has no value, as in the
documents of the CLI (`projections`)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Self, TypeVar

from pydantic import BaseModel, Field, WithJsonSchema, model_validator

from agent_discogs.errors import Code

if TYPE_CHECKING:
    import threading

    from agent_discogs.client import CacheScope, Invocation
    from agent_discogs.pagination import PageResult
    from agent_discogs.trace import Trace

T = TypeVar("T")
ModelT = TypeVar("ModelT", bound=BaseModel)

# A sixth of the 60 requests a minute Discogs allows: enough for a usual question, and
# an agent that repeats a call without thought is not refused at once.
DEFAULT_CAP = 10
_SCOPES: dict[str, CacheScope | None] = {
    "normal": None,
    "cached": "cache_only",
    "fresh": "no_cache",
}
# The longest a client waits before the call in `next`: a minute of the rate limit.
_NEXT_CALL_SECONDS = 60

_REF = re.compile(r"@[almr][0-9]{1,18}")
REF_SCHEMA = WithJsonSchema({"type": "string", "pattern": f"^{_REF.pattern}$"})


def check_ref(kinds: str, ref: str) -> str:
    """`ref` when it is one; `kinds` says which the tool takes. One of another kind
    passes: it fails alone, as an input, not the whole call."""
    if _REF.fullmatch(ref) is None:
        msg = (
            f"a ref is {kinds}, then its Discogs number, such as @r847868 "
            "(a number alone does not say what it names)"
        )
        raise ValueError(msg)
    return ref


def model_of(model: type[ModelT], document: dict[str, Any]) -> ModelT:
    """`document`, a projection, as `model`. Half of a surrogate pair, which no answer
    can carry, becomes a `?`: one bad character must not cost the answer."""
    text = json.dumps(document, ensure_ascii=False)
    return model.model_validate_json(text.encode(errors="replace"))


# Why a read stops (`pagination.ScanStop`). An input or a row that is not in the cache
# stops nothing: it fails alone.
StopReason = Literal["max_requests", "rate_limited", "listing_changed"]


class Document(BaseModel, extra="forbid"):
    """The base of every model a tool publishes."""


class Reading(Document):
    """The arguments of every tool that reads Discogs: what it may take from the
    cache."""

    cache: Literal["normal", "cached", "fresh"] = Field(
        "normal",
        description="`normal`: use the answers cached in the last six hours, ask "
        "Discogs for the others. `cached`: send nothing, fail what the cache does not "
        "have. `fresh`: ask Discogs for everything and store nothing, for data that "
        "just changed.",
    )
    max_age_seconds: int | None = Field(
        None,
        ge=0,
        le=999_999_999,
        strict=True,
        description="Use a cached answer only when it was stored at most this long "
        "ago, such as 600 for prices. Not with `fresh`.",
    )

    @property
    def cache_scope(self) -> CacheScope | None:
        return _SCOPES[self.cache]

    @property
    def next_is_cheaper(self) -> bool:
        """Whether the same call, made again, takes from the cache what this one read
        and so gets further under the same cap. With "cached" it sends nothing."""
        age = self.max_age_seconds
        return self.cache == "cached" or (
            self.cache == "normal" and (age is None or age >= _NEXT_CALL_SECONDS)
        )

    @model_validator(mode="after")
    def _one_cache_policy(self) -> Self:
        if self.cache == "fresh" and self.max_age_seconds is not None:
            msg = "max_age_seconds: `fresh` uses no cached answer, so it has no age"
            raise ValueError(msg)
        return self


class Capped(Reading):
    """The arguments of a tool whose read can stop at a request cap. A tool that never
    can takes `Reading`, so an explicit cap is an argument it does not know. One that
    can for some arguments only says so in `can_stop`."""

    max_requests: int | None = Field(
        None,
        ge=1,
        strict=True,
        description=f"The most requests this call may send, failed ones included; "
        f"cached answers are free. {DEFAULT_CAP} when left out or null. A call that "
        "needs more stops there, and its `next` goes on. Discogs allows 60 a minute.",
        json_schema_extra={"default": DEFAULT_CAP},
    )

    @property
    def can_stop(self) -> bool:
        """Whether what these arguments ask for can stop at a cap."""
        return True

    @property
    def cap(self) -> int | None:
        """The cap of the call. None: what it asks for takes none."""
        if not self.can_stop:
            return None
        return DEFAULT_CAP if self.max_requests is None else self.max_requests

    @model_validator(mode="after")
    def _no_useless_cap(self) -> Self:
        if self.max_requests is not None and not self.can_stop:
            msg = "max_requests: nothing in this call can stop at a cap: leave it out"
            raise ValueError(msg)
        return self


@dataclass(frozen=True)
class Call:
    """One call to a tool: the `invocation` it reads in, which no other call shares,
    and whether the client gave up on it, which `cancelled` says from another thread."""

    invocation: Invocation
    cancelled: threading.Event

    def each(self, items: Iterable[T]) -> Iterator[T]:
        """`items`, until the client gives up: then no other item is started, not even
        one the cache could serve. What the item in progress may still send is not up to
        this: `Tool.call()` has the client check before each request."""
        for item in items:
            if self.cancelled.is_set():
                return
            yield item


class Fault(Document):
    """Why something failed, and what to do about it."""

    code: Code = Field(description="Stable: branch on this, not on the message.")
    message: str
    advice: str
    retryable: bool | None = Field(
        description="Whether the same call may succeed later. Null: not known."
    )
    retry_after: int | None = Field(
        description="Seconds to wait before another call, when Discogs said."
    )


class Stop(Document):
    """Why the call ended before it read all it was asked for."""

    reason: StopReason
    advice: str
    retry_after: int | None = Field(
        description="Seconds to wait before another call, when Discogs said."
    )


class Continuation(Document):
    """The call that goes on from here."""

    tool: str
    arguments: dict[str, Any]


class Failed(Document):
    """An input that failed alone."""

    position: int = Field(description="Its place in `refs`, from 1.")
    ref: str
    status: Literal["failed"]
    error: Fault

    @property
    def line(self) -> str:
        """What the text says of it."""
        error = self.error
        return (
            f"{self.position}. {self.ref} failed ({error.code}): "
            f"{error.message} {error.advice}"
        )


class Cost(Document):
    """What the call asked of Discogs."""

    requests: int = Field(description="Requests sent, failed ones included.")
    cache_hits: int = Field(description="Answers the local cache gave, for free.")
    cache_misses: int = Field(description="Lookups refused: not in the cache.")
    cache_stale: int = Field(
        description="Cached answers not used: too old for the call, or of unknown age."
    )
    oldest_cache_hit_seconds: int | None = Field(
        description="Age of the oldest cached answer used. Null: none, or not known."
    )
    rate_limited: int = Field(description="Requests refused by the rate limit.")
    remaining: int | None = Field(
        description="Requests left this minute, as Discogs last reported."
    )
    limit: int | None = Field(description="Requests allowed per minute.")
    retry_after: int | None = Field(description="From the last refusal, in seconds.")


class Page(Document):
    """Where the rows stand in their list."""

    number: int
    has_next: bool = Field(
        description="The read can go on: see `next`. It may find no further row."
    )
    total_items: int | None = Field(description="Null: not known.")
    total_items_is_upper_bound: bool = Field(
        description="`total_items` counts the list before it was filtered."
    )
    total_pages: int | None = Field(
        description="Null: not known, as for every filtered list."
    )


class Answer(Document):
    """The part every tool's answer has. A tool adds its `results`."""

    results: list[Any]
    page: Page | None = Field(
        description="Null: the tool reads no list, or the whole call failed."
    )
    complete: bool = Field(
        description="Whether the call read all it was asked for. It says nothing "
        "about failed inputs, or about the pages after this one."
    )
    stop: Stop | None
    next: Continuation | None = Field(
        description="Null: nothing is left, or nothing continues this read."
    )
    error: Fault | None = Field(description="Why the whole call failed.")
    cost: Cost

    @property
    def failed(self) -> bool:
        """Whether the call gave nothing the client can use (`isError`)."""
        return self.error is not None


class Batch(Answer):
    """The answer of a tool that takes several refs: one result per ref it tried."""

    @property
    def failed(self) -> bool:
        # A call its cap stopped only has to go on, whatever failed before that.
        over = self.stop is None or self.stop.reason != "max_requests"
        return super().failed or (
            over
            and bool(self.results)
            and all(isinstance(result, Failed) for result in self.results)
        )


def from_input(tool: str, arguments: Reading, position: int) -> Continuation:
    """The same call, for the one of its `refs` at `position` and those after it."""
    left = arguments.model_dump(exclude_unset=True)
    left["refs"] = left["refs"][position - 1 :]
    return Continuation(tool=tool, arguments=left)


def cost_of(trace: Trace | None) -> Cost:
    """The cost of the call `trace` counted; None: it was refused before any lookup."""
    spent = trace.budget() if trace is not None else None
    if spent is not None:
        return Cost.model_validate(spent)
    return Cost(
        requests=0,
        cache_hits=0,
        cache_misses=0,
        cache_stale=0,
        oldest_cache_hit_seconds=None,
        rate_limited=0,
        remaining=None,
        limit=None,
        retry_after=None,
    )


_STOPS: dict[StopReason, str] = {
    "max_requests": "The request cap of this call is spent. A higher `max_requests` "
    "reads more in one call.",
    "rate_limited": "Discogs' rate limit is spent.",
    "listing_changed": "The list changed while it was read, so its pages do not fit "
    'together. Read it from the start with `cache` set to "fresh" and no '
    "`max_age_seconds`: the cache still has those pages.",
}


def stopped(reason: StopReason, retry_after: int | None, *, resumable: bool) -> Stop:
    """A stop with its advice: `resumable` says whether the answer has a `next`."""
    then = "Call the tool in `next` to go on." if resumable else "Nothing continues it."
    wait = ""
    if reason == "rate_limited":
        time = "a minute" if retry_after is None else f"{retry_after} seconds"
        wait = f" Wait {time} first."
    return Stop(
        reason=reason, advice=f"{_STOPS[reason]} {then}{wait}", retry_after=retry_after
    )


def rate_limited(error: Fault) -> Stop:
    """The stop of a call at the 429 `error`, which left the call, or one input, without
    an answer. Its advice is that of the error, which knows the credentials: without
    any, waiting does not help."""
    advice = (
        f"{error.message} This call sent nothing after that. {error.advice} The call "
        "that goes on is in `next`."
    )
    return Stop(reason="rate_limited", advice=advice, retry_after=error.retry_after)


def page_of(
    read: PageResult, tool: str, arguments: dict[str, Any]
) -> tuple[Page, Stop | None, Continuation | None]:
    """The `page`, `stop` and `next` of a list `tool` read with `arguments`.

    A list filtered here goes on from a cursor (`after`), any other one by page number
    (`page`). Its `total_pages` is left out: it counts the pages Discogs sends, which
    are not those of the filtered list."""
    onward = None
    if read.has_next:
        kept = {k: v for k, v in arguments.items() if k not in ("after", "page")}
        key, value = (
            ("after", read.next_cursor) if read.filtered else ("page", read.page + 1)
        )
        onward = Continuation(tool=tool, arguments={**kept, key: value})
    page = Page(
        number=read.page,
        has_next=read.has_next,
        total_items=read.total_items,
        total_items_is_upper_bound=read.filtered,
        total_pages=None if read.filtered else read.total_pages,
    )
    if read.stop is None:
        return page, None, onward
    stop = stopped(read.stop.reason, read.stop.retry_after, resumable=read.has_next)
    return page, stop, onward
