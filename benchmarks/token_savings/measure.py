"""Runs both paths over the same replayed API and counts what each one reads.

Both send real HTTP requests into `Replay`, the only transport either has. The
CLI is the installed `agent-discogs`, run in process with its own client, its
own on-disk cache (empty at the start of every task) and none of the parent's
environment.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import shlex
import tempfile
from collections.abc import Callable, Generator, Iterable, Mapping
from dataclasses import dataclass, field, replace
from importlib.metadata import distribution
from pathlib import Path
from typing import Any
from unittest import mock

import httpx2
from click.testing import CliRunner
from discogs_sdk import Discogs

import agent_discogs
import agent_discogs.client as client_module
from agent_discogs import cli, keychain
from benchmarks.token_savings import tasks, world
from benchmarks.token_savings.score import (
    EQUIVALENT,
    PATHS,
    Json,
    overall,
    summarize,
)

HERE = Path(__file__).resolve().parent
# The only credential either path may send. It reaches no transcript.
PLACEHOLDER = "benchmark-placeholder"
# The command group. The pinned release defines it in the package root, where
# this checkout has the module that defines it.
_CLI: Any = getattr(cli, "cli", cli)
_LIMIT = 60  # requests a minute, as Discogs' headers report it

Count = Callable[[str], int]


class IsolationError(RuntimeError):
    """A request the benchmark must never see."""


class CommandError(RuntimeError):
    """A command that failed: its message is what the verdict shows."""


class Replay:
    """The transport of both paths: it answers from `world`, corrupted by
    `corrupt` when given, and rejects a request that is not a `GET` to the API
    with the placeholder credential."""

    def __init__(self, corrupt: tasks.Corrupt | None = None) -> None:
        self.requests: list[str] = []
        self.bodies: dict[str, str] = {}
        self.corrupted = False
        self.violation: Exception | None = None
        self._corrupt = corrupt
        self.client = httpx2.Client(
            transport=httpx2.MockTransport(self._handle), trust_env=False
        )

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        try:
            return self._answer(request)
        except (IsolationError, world.UnknownRequestError) as error:
            # Kept, since the CLI turns it into a message of its own.
            self.violation = error
            raise

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        url = request.url
        sent = f"{request.method} {url}"
        origin = f"{url.scheme}://{url.netloc.decode()}"
        if (request.method, origin) != ("GET", world.API):
            raise IsolationError(sent)
        if request.headers.get("Authorization") != f"Discogs token={PLACEHOLDER}":
            msg = f"{sent} carries another credential"
            raise IsolationError(msg)
        params = dict(url.params)
        if len(params) != len(url.params.multi_items()):
            msg = f"{sent} repeats a parameter"
            raise world.UnknownRequestError(msg)
        body = world.respond(url.path, params)
        if self._corrupt is not None:
            # A copy, since entities share their constants.
            body = json.loads(world.encode(body))
            self.corrupted |= self._corrupt(url.path, body)
        text = world.encode(body)
        self.requests.append(sent)
        self.bodies[sent] = text
        used = len(self.requests)
        headers = {
            "Content-Type": "application/json",
            "X-Discogs-Ratelimit": str(_LIMIT),
            "X-Discogs-Ratelimit-Used": str(used),
            "X-Discogs-Ratelimit-Remaining": str(_LIMIT - used),
        }
        return httpx2.Response(200, text=text, headers=headers)


@dataclass
class Transcript:
    """What one path's agent wrote and read, one entry per command."""

    commands: list[str] = field(default_factory=list)
    results: list[str] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)
    # Why the plan stopped before its end.
    failure: str = ""


@contextlib.contextmanager
def _isolated() -> Generator[None]:
    """An environment holding a placeholder token and an empty home and cache,
    nothing of the parent's, and no Keychain."""
    with tempfile.TemporaryDirectory() as home:
        alone = {"HOME": home, "XDG_CACHE_HOME": home, "DISCOGS_TOKEN": PLACEHOLDER}
        with (
            mock.patch.dict(os.environ, alone, clear=True),
            mock.patch.object(keychain, "available", return_value=False),
        ):
            yield


def _run_cli(command: str) -> tuple[str, str, int]:
    """The stdout, stderr and exit code of an `agent-discogs` command."""
    result = CliRunner().invoke(_CLI, tasks.cli_argv(command))
    return result.stdout, result.stderr, result.exit_code


def _succeeded(exit_code: int, diagnostics: str) -> None:
    if exit_code != 0:
        # One line without a bar, since a verdict is a table cell.
        reason = " ".join(diagnostics.replace("|", "/").split())
        msg = f"exit {exit_code}: {reason}"
        raise CommandError(msg)


def _run_direct(replay: Replay, command: str) -> tuple[str, str, int]:
    """Send the request a `tasks.curl()` command describes. `curl -s` prints
    the body alone."""
    words = shlex.split(command.replace("$DISCOGS_TOKEN", PLACEHOLDER))
    _, _, _, agent, _, authorization, url = words
    name, value = authorization.split(": ", 1)
    response = replay.client.get(url, headers={"User-Agent": agent, name: value})
    return response.text, "", 0


def follow(
    task: tasks.Task, path: str, corrupt: tasks.Corrupt | None = None
) -> tuple[Transcript, Replay]:
    """Carry out one path's plan for `task`, from an empty cache. A plan that
    cannot read what a command printed ends there, with a `failure`; a request
    `Replay` must never see raises."""
    replay, transcript = Replay(corrupt), Transcript()
    send = _run_cli if path == "cli" else functools.partial(_run_direct, replay)

    def run(command: str) -> str:
        result, diagnostics, exit_code = send(command)
        transcript.commands.append(command)
        transcript.results.append(result)
        transcript.diagnostics.append(diagnostics)
        _succeeded(exit_code, diagnostics)
        return result

    # The CLI builds its own client: only the transport under it is replaced.
    build = functools.partial(Discogs, http_client=replay.client)
    with (
        _isolated(),
        replay.client,
        mock.patch.object(client_module, "Discogs", build),
    ):
        try:
            getattr(task, path).plan(run)
        except Exception as error:  # noqa: BLE001  # whatever stopped it, no answer
            transcript.failure = _unreadable(error)
    if replay.violation is not None:
        raise replay.violation
    return transcript, replay


def _unreadable(error: Exception) -> str:
    if isinstance(error, CommandError):
        return f"failed ({error})"
    return f"unreadable ({type(error).__name__})"


def judge(
    task: tasks.Task, path: str, transcript: Transcript, expected: tasks.Answer
) -> str:
    """`EQUIVALENT`, or how the answer read from the printed results alone
    differs from `expected`: any missing, wrong, repeated or misplaced value
    does."""
    if transcript.failure:
        return transcript.failure
    try:
        answer = getattr(task, path).read(transcript.results)
    except Exception as error:  # noqa: BLE001  # any output it cannot read is no answer
        return _unreadable(error)
    if answer == expected:
        return EQUIVALENT
    keys = expected.keys() | answer.keys()
    wrong = [key for key in keys if answer.get(key) != expected.get(key)]
    return f"wrong ({', '.join(sorted(wrong))})"


def _setup(guides: Iterable[str]) -> list[str]:
    """The commands that load the bundled `guides`."""
    return [f"agent-discogs skills get {name}" for name in guides]


def _setup_tokens(commands: list[str], count: Count) -> int:
    """The CLI's setup: the discovery stub its installer gives an agent, then
    each guide the stub or `core` says to load, command included."""
    stub = (HERE / "discovery_stub.md").read_text(encoding="utf-8")
    with _isolated():
        guides = [_run_cli(command) for command in commands]
    for _, diagnostics, exit_code in guides:
        _succeeded(exit_code, diagnostics)
    return sum(map(count, [stub, *commands, *(text for text, _, _ in guides)]))


def _check_corruptions(
    task: tasks.Task, path: str, whole: Transcript, expected: tasks.Answer
) -> list[Json]:
    """Every corruption of `task` must cost `path` its verdict: each of the
    task's own, applied to the bodies, and the loss of the last command's
    result where there are several. One that is accepted raises."""
    outcomes = {}
    for name, corrupt in task.corruptions.items():
        transcript, replay = follow(task, path, corrupt)
        if not replay.corrupted:
            msg = f"{task.id} ({path}): {name} changed nothing"
            raise RuntimeError(msg)
        outcomes[name] = judge(task, path, transcript, expected)
    if len(whole.results) > 1:
        partial = replace(whole, results=whole.results[:-1])
        outcomes["omitted page or step"] = judge(task, path, partial, expected)
    for name, verdict in outcomes.items():
        if verdict == EQUIVALENT:
            msg = f"{task.id} ({path}): {name} was accepted"
            raise RuntimeError(msg)
    return [
        {"task": task.id, "path": path, "corruption": name, "verdict": verdict}
        for name, verdict in outcomes.items()
    ]


def _digest(parts: Mapping[str, bytes]) -> str:
    """SHA-256 of `<name> <SHA-256 of the content>` lines, sorted by name."""
    lines = (
        f"{name} {hashlib.sha256(content).hexdigest()}\n"
        for name, content in sorted(parts.items())
    )
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def source_digest() -> str:
    """The digest of the measured package's files. Raises when the package in
    use is not the installed release, whose version the results name."""
    root = Path(agent_discogs.__file__).resolve().parent
    installed = distribution("agent-discogs").locate_file("agent_discogs")
    if root != Path(str(installed)).resolve():
        msg = f"{root} is not the installed agent-discogs"
        raise IsolationError(msg)
    return _digest(
        {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        }
    )


def measure(count: Count, expected: Mapping[str, tasks.Answer]) -> Json:
    """Every task over both paths: counts, requests, verdicts, corruptions
    and totals. Two calls return equal documents."""
    rows, corruptions, bodies = [], [], {}
    for task in tasks.TASKS:
        row: Json = {"id": task.id, "question": task.question}
        for path in PATHS:
            transcript, replay = follow(task, path)
            verdict = judge(task, path, transcript, expected[task.id])
            setup = _setup(task.guides) if path == "cli" else []
            row[path] = {
                "setup": setup,
                "commands": transcript.commands,
                "requests": replay.requests,
                "verdict": verdict,
                "tokens": {
                    "setup": _setup_tokens(setup, count) if setup else 0,
                    "commands": sum(map(count, transcript.commands)),
                    "results": sum(map(count, transcript.results)),
                    "diagnostics": sum(map(count, transcript.diagnostics)),
                },
            }
            bodies |= replay.bodies
            if verdict == EQUIVALENT:
                corruptions += _check_corruptions(
                    task, path, transcript, expected[task.id]
                )
        rows.append(row)
    guides = dict.fromkeys(name for task in tasks.TASKS for name in task.guides)
    shared_setup = {"direct": 0, "cli": _setup_tokens(_setup(guides), count)}
    return {
        "bodies_sha256": _digest({url: text.encode() for url, text in bodies.items()}),
        "tasks": rows,
        "overall": overall(rows),
        "shared_setup": shared_setup,
        "scopes": summarize(rows, shared_setup),
        "corruptions": corruptions,
    }
