"""What the tools that take several refs have in common: their `refs` argument, one
result per ref, where such a call stops and the call that goes on from there."""

from __future__ import annotations

import contextlib
import functools
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypeVar

from pydantic import AfterValidator, Field, WithJsonSchema

from agent_discogs.batch import Answer as Read
from agent_discogs.batch import run_batch
from agent_discogs.mcp_server.contract import (
    Answer,
    Call,
    Capped,
    Continuation,
    Document,
    Fault,
    Stop,
    cost_of,
    rate_limited,
    stopped,
)
from agent_discogs.mcp_server.failures import describe

if TYPE_CHECKING:
    from agent_discogs.refs import Target

MAX_REFS = 50
_REF = re.compile(r"@[almr][0-9]{1,18}")


def _typed(kinds: str, ref: str) -> str:
    """`ref`, a typed one of any kind, or what a ref of these `kinds` looks like."""
    if _REF.fullmatch(ref) is None:
        msg = (
            f"a ref is {kinds}, then its Discogs number, such as @r847868 (a number "
            "alone does not say what it names)"
        )
        raise ValueError(msg)
    return ref


_ANY_KIND = "@r (release), @m (master), @a (artist) or @l (label)"
_SCHEMA = WithJsonSchema({"type": "string", "pattern": f"^{_REF.pattern}$"})
Ref = Annotated[str, AfterValidator(functools.partial(_typed, _ANY_KIND)), _SCHEMA]
# For a tool that reads releases only. A typed ref of another kind is no mistake of the
# whole call: it fails alone, at its place.
ReleaseRef = Annotated[
    str, AfterValidator(functools.partial(_typed, "@r for a release")), _SCHEMA
]
# For a tool that looks up what the user owns, on the same terms.
OwnedRef = Annotated[
    str,
    AfterValidator(functools.partial(_typed, "@r for a release or @m for a master")),
    _SCHEMA,
]


class Refs(Capped):
    """The arguments of a tool that looks up refs. A tool redeclares `refs` only to say
    which ones it takes."""

    refs: list[Ref] = Field(min_length=1, max_length=MAX_REFS)


class ReleaseRefs(Refs):
    """The arguments of a tool that reads releases only."""

    refs: list[ReleaseRef] = Field(
        min_length=1,
        max_length=MAX_REFS,
        description="The releases to read, such as @r847868. A ref may repeat.",
    )


class Found(Document):
    """A ref that was read. A tool adds the field that holds what it names."""

    position: int = Field(description="Its place in `refs`, from 1.")
    ref: str
    status: Literal["found"]


class Failed(Document):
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


class Batch(Answer):
    """One result per ref that was read, in the order of `refs`."""

    @property
    def failed(self) -> bool:
        # A call its cap stopped only has to go on, whatever failed before that.
        over = self.stop is None or self.stop.reason != "max_requests"
        return super().failed or (
            over
            and bool(self.results)
            and all(r.status == "failed" for r in self.results)
        )


BatchT = TypeVar("BatchT", bound=Batch)


def from_input(tool: str, arguments: Refs, position: int) -> Continuation:
    """The same call, for the ref at `position` and those after it."""
    left = arguments.model_dump(exclude_unset=True)
    left["refs"] = arguments.refs[position - 1 :]
    return Continuation(tool=tool, arguments=left)


def read_refs(
    call: Call,
    tool: str,
    arguments: Refs,
    answer: type[BatchT],
    read: Callable[[Target], Callable[..., Found]],
    *,
    lookup: str | None = None,
) -> BatchT:
    """The `answer` of `tool` for the refs of `arguments`, which are those that `lookup`
    takes, or of every type without one (`run_batch()`). `read` looks one up and returns
    what makes its result, given the `position`, `ref` and `status`."""
    invocation = call.invocation
    results: list[Found | Failed] = []
    stop: Stop | None = None
    onward: Continuation | None = None
    batch = run_batch(
        invocation,
        lookup,
        call.each(enumerate(arguments.refs, 1)),
        lambda target: Read(read(target)),
        max_requests=arguments.cap,
    )
    with contextlib.closing(batch):
        for outcome in batch:
            place: dict[str, Any] = {"position": outcome.position, "ref": outcome.ref}
            if outcome.refused:
                # The last outcome: this ref was not read to the end, and none after it.
                stop = stopped("max_requests", None, resumable=True)
                onward = from_input(tool, arguments, outcome.position)
            elif outcome.failure is not None:
                error = describe(outcome.failure)
                results.append(Failed(**place, status="failed", error=error))
                if error.code == "rate_limited":
                    # The batch would ask for the later refs too: end it here.
                    stop = rate_limited(error)
                    onward = from_input(tool, arguments, outcome.position)
                    break
            elif outcome.result is not None:
                results.append(outcome.result(**place, status="found"))
    return answer(
        results=results,
        page=None,
        complete=stop is None,
        stop=stop,
        next=onward,
        error=None,
        cost=cost_of(invocation.trace),
    )


def summarize(answer: Batch) -> list[str]:
    """The lines about the results of `answer`, for a client that shows only text."""
    failures = [r for r in answer.results if isinstance(r, Failed)]
    found = len(answer.results) - len(failures)
    return [
        f"{found} found, {len(failures)} failed.",
        *(r.line for r in failures),
    ]
