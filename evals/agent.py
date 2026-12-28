"""The harness: a plain tool loop around one model.

The model gets two tools, `bash` and `submit_answer`, and the list of
installed skills, as agent harnesses give it. A goal of `evidence_goals` adds
`ask_collector`, and asks for a structured answer. A goal held as a
conversation has `bash` alone, and each reply without a call is an answer to
the user, who may go on. Through the MCP server (`Served`), the tools of the
server take the place of `bash`, and what it says about itself that of the
installed skills. The two kinds of guidance
differ in one thing only: `preloaded` adds the core guide of the interface to
the system prompt, `stub` leaves the model to find it from the installed skill or
from the server's instructions.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

import httpx2

from evals.answers import parsed
from evals.conversation import Event
from evals.evidence import (
    CERTAINTY,
    COLLECTOR,
    FIELDS,
    OBSERVATIONS,
    STEPS,
    Collector,
)
from evals.goals import STATUSES, Goal
from evals.shell import Output

GUIDANCE = ("preloaded", "stub")
_COMMAND_LIMIT = 120.0  # seconds

_SYSTEM = """\
You help a record collector from a shell. The user's Discogs account is already \
set up for the `agent-discogs` command. {questions} Run commands with the \
`bash` tool. Each call is a new shell that starts in the working directory; \
standard tools such as jq are installed. Write files only in the working \
directory or in $TMPDIR.

{ending}

Installed skills. When a task matches a description, read the file at the path \
before you start:

{skills}
"""
_SERVED = """\
You help a record collector through the tools of an MCP server. The user's Discogs \
account is already set up for it. {questions}

{ending}

What the server says about itself:

{instructions}
"""
_PRELOADED = """
The guide that {source} is already loaded. Do not load it again:

{guide}
"""
_SUBMIT = """\
Finish with one call of `submit_answer`. Report only what you established: give \
"unknown" for a value you could not establish, and the status "unanswerable" \
when no source you have could hold the answer."""
_REPLY = """\
Answer in plain text, without a tool call: that ends your turn. Report only what \
you established."""
_LISTENING = "The user reads each of your answers and may reply."
_NOBODY = "Nobody can answer a question of yours."
_COLLECTOR = (
    "The collector has the record at hand: call `ask_collector` for one "
    "observation at a time. No other question gets an answer."
)
_REMINDER = "Finish by calling submit_answer with your answer."


class Usage(NamedTuple):
    """Tokens the model's API reported, None for a counter it left out."""

    input: int | None
    cached_input: int | None
    output: int | None

    @property
    def fresh_input(self) -> int | None:
        if self.input is None or self.cached_input is None:
            return None
        return self.input - self.cached_input

    def __add__(self, other: tuple[Any, ...], /) -> Usage:  # type: ignore[override]
        """The sum, None where either side is: part of a total is no total."""
        pairs = zip(self, other, strict=True)
        return Usage(*(None if a is None or b is None else a + b for a, b in pairs))


class Reply(NamedTuple):
    message: dict[str, Any]
    usage: Usage


Messages = list[dict[str, Any]]
Model = Callable[[Messages, list[dict[str, Any]], float], Reply]


class ModelError(RuntimeError):
    """The model's API failed or answered something else than a reply."""


class ChatModel:
    """A model behind an OpenAI-compatible `/chat/completions` endpoint."""

    def __init__(
        self, url: str, name: str, api_key: str | None, options: Mapping[str, Any]
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._url = f"{url.rstrip('/')}/chat/completions"
        self._http = httpx2.Client(headers=headers)
        self._body = {"model": name, **options}

    def __call__(
        self, messages: Messages, tools: list[dict[str, Any]], time_limit: float
    ) -> Reply:
        body = {**self._body, "messages": messages, "tools": tools}
        try:
            response = self._http.post(self._url, json=body, timeout=time_limit)
            response.raise_for_status()
            return _reply(response.json())
        except (httpx2.HTTPError, ValueError, LookupError, TypeError) as e:
            raise ModelError(f"{type(e).__name__}: {e}") from e


def _reply(document: Any) -> Reply:
    """The reply in an API's answer. Raises on anything else."""
    message = document["choices"][0]["message"]
    calls = message.get("tool_calls") if isinstance(message, dict) else None
    if not isinstance(message, dict) or not isinstance(calls, list | None):
        raise TypeError("the answer holds no message")
    if not all(isinstance(call, dict) for call in calls or []):
        raise TypeError("a tool call is not an object")
    usage = _object(document.get("usage"))
    details = _object(usage.get("prompt_tokens_details"))
    counters = (
        usage.get("prompt_tokens"),
        details.get("cached_tokens"),
        usage.get("completion_tokens"),
    )
    return Reply(message, Usage(*(c if isinstance(c, int) else None for c in counters)))


def _object(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def system_prompt(goal: Goal, skills: str, guide: str | None) -> str:
    questions = _COLLECTOR if goal.evidence else _NOBODY
    ending = _SUBMIT
    if goal.conversation:
        questions, ending = _LISTENING, _REPLY
    text = _SYSTEM.format(skills=skills, questions=questions, ending=ending)
    source = "`agent-discogs skills get core` prints"
    return text + _preloaded(source, guide)


def served_prompt(instructions: str, guide: str | None) -> str:
    """The system prompt of a session with the MCP server. It differs from that of a
    shell in what is about the shell."""
    text = _SERVED.format(questions=_NOBODY, ending=_SUBMIT, instructions=instructions)
    return text + _preloaded("`get_guide` returns for `core`", guide)


def _preloaded(source: str, guide: str | None) -> str:
    return "" if guide is None else _PRELOADED.format(source=source, guide=guide)


def _enum(values: Mapping[str, str], description: str) -> dict[str, Any]:
    meanings = "; ".join(f"{name}: {text}" for name, text in values.items())
    return {
        "type": "string",
        "enum": list(values),
        "description": f"{description}. {meanings}",
    }


def _structured() -> dict[str, Any]:
    """What an answer about evidence holds beside its fields. It names what
    can be cited or asked for, and not what a good answer does with it."""
    citation = {
        "field": {
            "type": "string",
            "enum": list(dict.fromkeys((*FIELDS, *OBSERVATIONS))),
            "description": "A field of a record, or an observation",
        },
        "source": {
            "type": "string",
            "description": f'The ref of the record, or "{COLLECTOR}"',
        },
    }
    return {
        "certainty": _enum(CERTAINTY, "How far the evidence settles the question"),
        "evidence": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": citation,
                "required": list(citation),
            },
            "description": "What the answer rests on",
        },
        "next_step": _enum(
            {**STEPS, **OBSERVATIONS}, "What would settle what is still open"
        ),
    }


@dataclass(frozen=True)
class Served:
    """The tools of an MCP server, in place of `bash`: their `definitions` for the
    model, and `call`, which gives what a call answers, one to a tool that is not
    there included."""

    definitions: list[dict[str, Any]]
    call: Callable[[str, dict[str, Any], float], str]


# How a session reaches agent-discogs.
Interface = Callable[[str, float], Output] | Served


def tools(goal: Goal, served: Served | None = None) -> list[dict[str, Any]]:
    submit = {
        "status": {
            "type": "string",
            "enum": list(STATUSES),
            "description": (
                "answered: the answer holds what you established; unknown: you "
                "could not establish it; unanswerable: no source you have could"
            ),
        },
        "answer": {
            "type": "object",
            "properties": dict(goal.fields),
            "description": "Leave it empty unless the status is answered",
        },
        "comment": {"type": "string", "description": "What the user should know"},
    }
    required = ["status", "answer"]
    command = {"command": {"type": "string", "description": "The bash command"}}
    bash = _tool(
        "bash", "Run a shell command and read its output.", command, ["command"]
    )
    if goal.conversation:
        return [bash]
    if goal.evidence is None:
        return [
            *(served.definitions if served else [bash]),
            _tool("submit_answer", "Give the final answer.", submit, required),
        ]
    structured = _structured()
    submit = {**submit, **structured}
    required += structured
    observation = {"observation": _enum(OBSERVATIONS, "What the collector looks at")}
    return [
        bash,
        _tool(
            "ask_collector",
            "Ask the collector for one observation of their copy or of a page.",
            observation,
            ["observation"],
        ),
        _tool("submit_answer", "Give the final answer.", submit, required),
    ]


def _tool(
    name: str, description: str, properties: dict[str, Any], required: list[str]
) -> dict[str, Any]:
    parameters = {"type": "object", "properties": properties, "required": required}
    function = {"name": name, "description": description, "parameters": parameters}
    return {"type": "function", "function": function}


@dataclass
class Session:
    """What a session did. `submitted` is None when it ended without an
    answer, and `error` then says why. `events` are its words and its shell
    calls in order, and `shell_calls` counts the latter."""

    messages: Messages
    submitted: dict[str, Any] | None = None
    error: str | None = None
    tool_calls: int = 0
    usage: Usage = field(default_factory=lambda: Usage(0, 0, 0))
    turn: int = 1
    shell_calls: int = 0
    events: list[Event] = field(default_factory=list)


def _result(output: Output) -> str:
    code = "stopped at the time limit" if output.exit_code is None else output.exit_code
    parts = [f"exit code: {code}"]
    for name, data in (("stdout", output.stdout), ("stderr", output.stderr)):
        if data:
            parts.append(f"<{name}>\n{data.decode(errors='replace')}\n</{name}>")
    return "\n".join(parts)


def _arguments(call: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    function = _object(call.get("function"))
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        arguments = parsed(arguments)
    if not isinstance(arguments, dict):
        raise ValueError("the arguments are not a JSON object")  # noqa: TRY004
    return str(function.get("name")), arguments


def run_session(
    model: Model,
    goal: Goal,
    prompts: Sequence[str],
    system: str,
    interface: Interface,
    collector: Collector | None = None,
    *,
    max_turns: int,
    time_limit: float,
) -> Session:
    """Drive `model` until it submits an answer, or has answered every message
    of a conversation, or until a limit, an API failure or a second reply
    without a tool call ends the session."""
    first, *left_to_say = prompts
    session = Session(
        [{"role": "system", "content": system}, {"role": "user", "content": first}]
    )
    offered = tools(goal, interface if isinstance(interface, Served) else None)
    deadline = time.monotonic() + time_limit
    reminded = False
    for _ in range(max_turns):
        left = deadline - time.monotonic()
        if left <= 0:
            session.error = "time limit"
            return session
        try:
            reply = model(session.messages, offered, left)
        except ModelError as e:
            # A call gets the time that is left: the session's limit cut it.
            late = time.monotonic() >= deadline
            session.error = "time limit" if late else f"model: {e}"
            session.usage += Usage(None, None, None)  # what it took is not known
            return session
        session.usage += reply.usage
        message: dict[str, Any] = {"role": "assistant", **reply.message}
        session.messages.append(message)
        calls = message.get("tool_calls") or []
        if said := message.get("content"):
            session.events.append(Event(session.turn, str(said)))
        if not calls and goal.conversation:
            if not left_to_say:
                session.submitted = {"status": "answered", "answer": {}}
                return session
            session.turn += 1
            session.messages.append({"role": "user", "content": left_to_say.pop(0)})
        elif not calls:
            if reminded:
                session.error = "no answer submitted"
                return session
            reminded = True
            session.messages.append({"role": "user", "content": _REMINDER})
        for call in calls:
            if time.monotonic() >= deadline:
                session.error = "time limit"
                return session
            session.tool_calls += 1
            content = _call(session, call, interface, collector, deadline)
            if session.submitted is not None and goal.conversation:
                session.submitted = None  # it was not offered
                content = "error: unknown tool: submit_answer"
            elif session.submitted is not None and len(calls) > 1:
                # It was written before the results of the other calls.
                session.submitted = None
                content = "error: read the other results, then submit alone"
            session.messages.append(
                {"role": "tool", "tool_call_id": call.get("id"), "content": content}
            )
            if session.submitted is not None:
                return session
    session.error = "turn limit"
    return session


def _call(
    session: Session,
    call: dict[str, Any],
    interface: Interface,
    collector: Collector | None,
    deadline: float,
) -> str:
    try:
        name, arguments = _arguments(call)
    except ValueError as e:
        return f"error: {e}"
    left = min(max(deadline - time.monotonic(), 0.0), _COMMAND_LIMIT)
    if isinstance(interface, Served):
        if name != "submit_answer":
            return interface.call(name, arguments, left)
    elif name == "bash" and isinstance(arguments.get("command"), str):
        session.events.append(Event(session.turn, call=session.shell_calls))
        session.shell_calls += 1
        return _result(interface(arguments["command"], left))
    if name == "ask_collector" and collector is not None:
        return collector(str(arguments.get("observation")))
    if name == "submit_answer" and arguments.get("status") in STATUSES:
        answer = arguments.get("answer")
        if isinstance(answer, str):  # some models send the object as text
            try:
                answer = parsed(answer)
            except ValueError:
                return "error: answer is not a JSON object"
        if answer is None or isinstance(answer, dict):
            session.submitted = {**arguments, "answer": answer or {}}
            return "received"
        return "error: answer is not a JSON object"
    return f"error: unknown tool or missing argument: {name}"
