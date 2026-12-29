"""Shared test setup: environment isolation, SDK stand-ins and harnesses,
and CLI result checks.

Only helpers that more than one test module uses live here, imported with
`from tests.conftest import ...`; test modules never import from each other,
and a helper only one module uses stays in that module. There is no mocking
framework: tests patch with pytest's `monkeypatch` and fake the SDK with
`SimpleNamespace` objects (`fake`, `fake_model`, `fake_client`, `listed`).
Prefer a real model (`SearchResult(...)`, `Release.model_validate(...)`) when
its fields allow the case, and never give a fake a value the model could not
hold. A command builds its listing before `fetch_page` runs, so a test that
fakes `fetch_page` (`serve_page`) still needs a client with listings
(`fake_client()` has a recording `search`).

Two harnesses run the real SDK client over an `httpx2.MockTransport`.
`_FakeAPI` injects one with an in-memory cache by patching `client._build`
(request counts, cache flags, continuation, the query parameters each flag
sends); each invocation closes it, which leaves its injected transport and
cache usable. `real_sdk` lets an `Invocation` build the client itself, so
request events, retries, models and the on-disk cache can be asserted, by a
command or by a test that opens its own `with Invocation()`. The
`release_catalogue` fixture answers `real_sdk` from a `ReleaseCatalogue`, two
releases and the master of one, whose requests a test can make fail
(`test_releases.py` and `test_cli_release.py`). The
`_Collection`/`_Harness` pair (used by the four `test_cli_collection*.py`
modules) and the `_Account`/`_AccountHarness` pair (`test_cli_owned.py`,
`test_cli_get_owned.py` and `test_searches.py`) are the shared data and runners
built on `_FakeAPI`; `_AddedCatalogue` answers it with releases by the date they
were added (`test_cli_added_since.py` and `test_searches.py`), and `BackupAccount`,
through the `backup_account` fixture, with an account to back up
(`test_backups.py`, `test_cli_backup.py` and `test_cli_backup_lists.py`).

`mcp_call` and `mcp_answer` are `call_tool()` as fixtures, `serve_user` answers them
from a `_Collection` or an `_Account`, and `fresh_json()` is the CLI's answer to
compare with (`test_mcp_collection.py` and `test_mcp_analysis.py`).

`call_tool()` calls a tool of the MCP server, for the `test_mcp_*.py` modules, and
`MCP_TOOLS` names those it has. The `desk` fixture is a `Desk`: the installed CLI and
MCP server as processes, over one synthetic Discogs that counts what each sends. Both
start through the launcher of `evals/program.py`, so the package holds no address or
option of a test (`test_mcp_server.py` and `test_mcp_parity.py`).

The `session` fixture runs one session of the agent evaluation (`evals/`) with a
scripted model, for the two modules that test it.

Assert on `result.stdout` and `result.stderr`, not `result.output`, which
mixes the two; leave stderr alone on a `--json` failure, where the budget
footer or `--debug` panel may print (`text_error()`, `json_error()`).
`follow_continuations()` runs a capped scan and each continuation it
prints, checking that every one advances or says why it cannot.

`_isolate_env` is autouse (the `pytester` plugin lets
`tests/test_env_isolation.py` check it): besides the environment, it makes
`keychain.available()` false, so no test reads the developer's Keychain, and
points `XDG_CONFIG_HOME` below `tmp_path`, so none reads or creates the
developer's collector profile, a live test included.
`fake_keychain` makes it true again over a fake `security` program;
`tests/test_keychain_macos.py` makes it true over the real one, in a
disposable keychain, and runs only on request.
`request_event()` builds the event the SDK reports for one request, for the
tests that fill a trace by hand. A stand-in for the SDK client reports nothing
by itself, so one that must be counted passes an event to `report_request()`,
which records it in the running command's trace.
`run_git()` runs git under `GIT_ENV` in a repository a test builds
(`test_check_release.py` and `test_check_version_only.py`).
`DOC_FILES` is the one list of docs the doc tests read.
`session` runs one case of `evals/` with a scripted model, for the
`test_agent_eval*.py` modules."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import importlib
import importlib.metadata
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Generator, Iterator, Mapping
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, NamedTuple

import click
import httpx2
import pytest
from click.testing import CliRunner, Result
from discogs_sdk import Discogs, MemoryCache, RateLimit, RequestEvent

import agent_discogs.client as client_module
from agent_discogs import keychain
from agent_discogs.cli import cli
from agent_discogs.client import Invocation
from agent_discogs.pagination import PageResult
from evals import world
from evals.agent import Usage
from evals.fixture import Fixture
from evals.guides import CHECKOUT, Guides
from evals.scripted import Step, scripted
from evals.shell import SANDBOX, Runtime, Shell
from evals.trial import Case, Limits, run_case

pytest_plugins = ["pytester"]

# What a developer's shell may export that changes CLI output or SDK auth:
# the debug switch, and every credential the SDK falls back to when the
# client gets no explicit one (unsetting DISCOGS_TOKEN alone leaves OAuth on).
ISOLATED_ENV = (
    "AGENT_DISCOGS_DEBUG",
    "DISCOGS_TOKEN",
    "DISCOGS_CONSUMER_KEY",
    "DISCOGS_CONSUMER_SECRET",
    "DISCOGS_ACCESS_TOKEN",
    "DISCOGS_ACCESS_TOKEN_SECRET",
)

# The skills bundled under src/agent_discogs/skills, in the order `skills` lists them.
SKILLS = ("collection", "core", "marketplace", "pressings", "review", "tracks")

REPO_ROOT = Path(__file__).resolve().parent.parent
# The docs a user or an agent reads, whose refs test_doc_examples checks and
# whose `agent-discogs ...` commands test_doc_commands parses.
DOC_FILES = (
    REPO_ROOT / "README.md",
    *sorted((REPO_ROOT / "docs").glob("*.md")),
    REPO_ROOT / "skills" / "agent-discogs" / "SKILL.md",
    *sorted((REPO_ROOT / "src" / "agent_discogs" / "skills").rglob("*.md")),
)


def run_doc_filter(directory: Path, command: str, recipe: str) -> str:
    """Only the single-quoted jq filter may vary. Give it to a fixed shell
    script as data: a subprocess would not inherit our fake Discogs client."""
    before, after = recipe.split("''")
    parts = command.strip().split("'")
    if len(parts) != 3 or parts[0] != before or parts[2] != after or not parts[1]:
        raise ValueError(f"Unexpected shell example: {command!r}")
    script = f'umask 022; {before}"$1"{after}'
    return subprocess.run(  # noqa: S603  # only the test supplies shell syntax
        ["/bin/sh", "-c", script, "sh", parts[1]],
        cwd=directory,
        env={"PATH": os.environ["PATH"]},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout


@pytest.fixture
def cli_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A harmless stand-in for any accidental call to the installed CLI."""
    program = tmp_path / "agent-discogs"
    program.write_text('#!/bin/sh\n: > "$0.called"\n', encoding="utf-8")
    program.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    return tmp_path / "agent-discogs.called"


# A throwaway repository: none of the developer's git configuration (signing,
# hooks, templates) or GIT_* variables (GIT_DIR would point every command at
# another repository) apply, and the identity is fixed.
GIT_ENV = {
    **{
        name: value for name, value in os.environ.items() if not name.startswith("GIT_")
    },
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def run_git(repo: Path, *args: str) -> str:
    """The output of a git command that must succeed."""
    result = subprocess.run(  # noqa: S603  # argv is fixed; nothing user-supplied
        ["git", *args],  # noqa: S607  # git from PATH, as the scripts run it
        cwd=repo,
        env=GIT_ENV,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


@pytest.fixture(autouse=True)
def _isolate_env(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Run offline tests without ISOLATED_ENV and without the macOS Keychain,
    so no test reads the developer's stored token; live tests keep both. Every
    test looks for the collector profile in a directory of its own."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    if request.node.get_closest_marker("live"):
        return
    for name in ISOLATED_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("agent_discogs.keychain.available", lambda: False)


# A stand-in for /usr/bin/security: one item, kept in a file. It logs each
# call, then fails or hangs when the test asked it to.
_SECURITY_SCRIPT = """\
#!{python}
import json
import sys
import time
from pathlib import Path

root = Path({root!r})
item, log = root / "item", root / "calls.jsonl"
args = sys.argv[1:]
stdin = sys.stdin.read() if args == ["-i"] else None
with log.open("a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": args, "stdin": stdin}}) + "\\n")
if (root / "hang").exists():
    time.sleep(5)
if (root / "fail").exists():
    sys.stderr.write((root / "fail").read_text(encoding="utf-8"))
    sys.exit(36)
if args[0] in ("find-generic-password", "delete-generic-password"):
    if not item.exists():
        sys.exit(44)
    if args[0] == "find-generic-password":
        print(item.read_text(encoding="utf-8"))
    else:
        item.unlink()
    sys.exit(0)
words = stdin.split()
token = bytes.fromhex(words[words.index("-X") + 1]).decode()
item.write_text(token, encoding="utf-8")
"""


class FakeKeychain:
    """What `fake_keychain` sets up: the `stored` token (read and set it),
    `calls` (each call's `argv` and `stdin`), `fail()` and `hang()`."""

    def __init__(self, root: Path) -> None:
        self._root = root

    @property
    def stored(self) -> str | None:
        item = self._root / "item"
        return item.read_text(encoding="utf-8") if item.exists() else None

    @stored.setter
    def stored(self, value: str) -> None:
        (self._root / "item").write_text(value, encoding="utf-8")

    @property
    def calls(self) -> list[dict[str, Any]]:
        log = self._root / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]

    def fail(self, message: str) -> None:
        """Every later call prints `message` on stderr and exits 36."""
        (self._root / "fail").write_text(message, encoding="utf-8")

    def hang(self) -> None:
        """Every later call sleeps 5 s before it answers."""
        (self._root / "hang").touch()


@pytest.fixture
def fake_keychain(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeKeychain:
    """The Keychain is available and `security` is a fake program over one
    item under `tmp_path`, empty at first."""
    root = tmp_path / "keychain"
    root.mkdir()
    program = root / "security"
    program.write_text(
        _SECURITY_SCRIPT.format(python=sys.executable, root=str(root)),
        encoding="utf-8",
    )
    program.chmod(0o755)
    monkeypatch.setattr(keychain, "_SECURITY", str(program))
    monkeypatch.setattr(keychain, "available", lambda: True)
    return FakeKeychain(root)


def no_home() -> Path:
    """A `Path.home` stand-in for a machine with no home directory."""
    msg = "Could not determine home directory."
    raise RuntimeError(msg)


def fake(**attrs: object) -> SimpleNamespace:
    """A stand-in for an SDK model or proxy carrying only the attributes the
    code under test reads. Prefer a real model where its fields allow it."""
    return SimpleNamespace(**attrs)


def fake_model(**attrs: object) -> SimpleNamespace:
    """A `fake` that also answers `model_dump()` (any `mode`), as `--full` reads."""
    model = SimpleNamespace(**attrs)
    model.model_dump = lambda **_: dict(attrs)
    return model


class Listing:
    """A fake SDK listing method (`client.search`, `<proxy>.releases.list`) for
    tests that fake `fetch_page`: it records the params of each call."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def __call__(self, **params: object) -> None:
        self.calls.append(params)


def listed(**attrs: object) -> SimpleNamespace:
    """A fake artist, label or master proxy with fake `releases`/`versions`."""
    return SimpleNamespace(
        **attrs, releases=fake(list=Listing()), versions=fake(list=Listing())
    )


def fake_client(
    *,
    artists_get: object = None,
    labels_get: object = None,
    masters_get: object = None,
    releases_get: object = None,
) -> SimpleNamespace:
    """A fake Discogs client with the given resource getters."""
    return SimpleNamespace(
        artists=SimpleNamespace(get=artists_get or (lambda _id: listed())),
        labels=SimpleNamespace(get=labels_get or (lambda _id: listed())),
        masters=SimpleNamespace(get=masters_get or (lambda _id: listed())),
        releases=SimpleNamespace(get=releases_get or (lambda _id: None)),
        search=Listing(),
    )


UseClient = Callable[[object], None]
ServePage = Callable[[PageResult], None]


@pytest.fixture
def use_client(monkeypatch: pytest.MonkeyPatch) -> UseClient:
    """Make every invocation use the given client."""

    def _use(client: object) -> None:
        monkeypatch.setattr(client_module, "_build", lambda _invocation: client)

    return _use


@pytest.fixture
def serve_page(monkeypatch: pytest.MonkeyPatch) -> ServePage:
    """Make every page a command reads, directly or through a filtered scan,
    come back as the given result. The command's listing is never called."""

    def _serve(result: PageResult) -> None:
        def _fetch(*_args: object, **_kwargs: object) -> PageResult:
            return result

        for module in (
            "collection_reads",
            "discography",
            "entities",
            "marketplace",
            "pagination",
            "searches",
        ):
            monkeypatch.setattr(f"agent_discogs.{module}.fetch_page", _fetch)

    return _serve


Run = Callable[[list[str]], tuple[Result, list[Any]]]


def _row(argv: list[str]) -> int:
    """The absolute row a scan command starts at: its `--after` cursor's
    row, or 0 without one."""
    if "--after" not in argv:
        return 0
    return int(argv[argv.index("--after") + 1].split(":")[1])


def follow_continuations(
    run: Run, argv: list[str], *, listing: str, runs: int = 40
) -> str:
    """Run the capped scan `argv`, then each `Continue scan:` or `Next page:`
    command it prints, as an agent would, with the stable input `run` (which
    returns the result and the requests sent) answers from; a continuation
    repeats the global flags, such as `--fresh`. The cursor's absolute row
    never moves back, and moves on from every run that read a page of the scanned
    `listing` (a request path). A run that read none and left the cursor
    where it was must say to continue with a higher --max-requests when
    repeating it cannot advance: under `--fresh`, which resends every
    request, or when it sent nothing an earlier run had not. Returns
    "finished" once a run prints no continuation, or "stuck" for such a run."""
    sent_before: set[str] = set()
    for _ in range(runs):
        result, sent = run(argv)
        assert result.exit_code == 0, result.output
        footer = [
            line
            for line in result.stdout.splitlines()
            if line.startswith(("Continue scan:", "Next page:"))
        ]
        if not footer:
            return "finished"
        following = shlex.split(footer[0].split(":", 1)[1])[1:]
        sends = {repr(send) for send in sent}
        moved = _row(following) - _row(argv)
        assert moved >= 0, (argv, following)
        if not moved:
            assert not any(listing in send for send in sends), (argv, sent)
            if "--fresh" in argv or sends <= sent_before:
                assert "higher --max-requests" in result.stdout, result.stdout
                return "stuck"
        sent_before |= sends
        argv = following
    raise AssertionError(f"no end after {runs} runs: {argv}")


def text_error(result: Result) -> str:
    """Check a text-mode failure: exit 1 with nothing on stdout. Returns
    stderr, which holds the diagnostic (and the budget footer, if any)."""
    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    return result.stderr


def json_error(result: Result) -> dict[str, Any]:
    """Check a `--json` failure: exit 1, and stdout is exactly the error
    envelope. stderr is left alone: it may carry the budget footer or the
    `--debug` panel. Returns the envelope's `error` object."""
    assert result.exit_code == 1, result.output
    document = json.loads(result.stdout)
    assert set(document) == {"error"}
    return document["error"]


# The User-Agent Discogs must see on every request: the CLI's name, its
# installed version and the project URL, written out here rather than read
# from the client, so a test fails when the client sends anything else.
USER_AGENT = (
    f"agent-discogs/{importlib.metadata.version('agent-discogs')} "
    "+https://github.com/jmfontaine/agent-discogs"
)


class RealSdk:
    """What `real_sdk` sets up: the paths it sent (`sends`), the User-Agent of
    each send (`user_agents`), the sleeps the client asked for (`sleeps`), the
    clients the invocations built (`clients`), and `respond`, the function that
    answers each request, which a test sets before it sends anything."""

    def __init__(self, cache_home: Path) -> None:
        self.cache_home = cache_home
        self.sends: list[str] = []
        self.user_agents: list[str | None] = []
        self.sleeps: list[float] = []
        self.clients: list[Discogs] = []
        self.respond: Callable[[httpx2.Request], httpx2.Response] = _unanswered


def _unanswered(request: httpx2.Request) -> httpx2.Response:
    raise AssertionError(f"no response set for {request.url.path}")


@pytest.fixture
def real_sdk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[RealSdk]:
    """An invocation builds the real `Discogs` client, with a token, its
    SQLite cache under `tmp_path` and `time.sleep` recorded; only the HTTP
    transport is faked. Each invocation closes the client it built."""
    sdk = RealSdk(tmp_path)

    def _transport(request: httpx2.Request) -> httpx2.Response:
        sdk.sends.append(request.url.path)
        sdk.user_agents.append(request.headers.get("User-Agent"))
        return sdk.respond(request)

    build = client_module._build

    def _recorded(invocation: Invocation) -> Discogs:
        sdk.clients.append(build(invocation))
        return sdk.clients[-1]

    http = httpx2.Client(transport=httpx2.MockTransport(_transport))
    monkeypatch.setenv("DISCOGS_TOKEN", "test-token")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr("time.sleep", sdk.sleeps.append)
    monkeypatch.setattr(
        client_module, "Discogs", functools.partial(Discogs, http_client=http)
    )
    monkeypatch.setattr(client_module, "_build", _recorded)
    yield sdk
    http.close()


class ReleaseCatalogue:
    """What `release_catalogue` answers `real_sdk` with: release 1 of master 9
    (1959) and release 2 of none. `failing` maps a path to the status it
    answers."""

    def __init__(self, sdk: RealSdk) -> None:
        self.failing: dict[str, int] = {}
        self.master: dict[str, Any] = {"id": 9, "title": "T", "year": 1959}
        sdk.respond = self._respond

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path in self.failing:
            return httpx2.Response(self.failing[path], json={"message": "no"})
        bodies: dict[str, dict[str, Any]] = {
            "/releases/1": {
                "id": 1,
                "title": "Kind \x1b[2JOf Blue",
                "master_id": 9,
                "notes": "Recorded in 1959.",
                "tracklist": [
                    {"position": "A1", "title": "So What", "duration": "9:22"}
                ],
            },
            "/releases/2": {"id": 2, "title": "Alone"},
            "/masters/9": self.master,
        }
        return httpx2.Response(200, json=bodies[path])


@pytest.fixture
def release_catalogue(real_sdk: RealSdk) -> ReleaseCatalogue:
    return ReleaseCatalogue(real_sdk)


def request_event(
    *,
    source: Literal["network", "cache", "miss", "refused"] = "network",
    ratelimit: RateLimit | None = None,
    url: str = "https://api.discogs.com/releases/847868",
    status_code: int | None = 200,
    elapsed_ms: float = 12.0,
    attempts: int = 1,
    cache_age_seconds: float | None = None,
) -> RequestEvent:
    """The event the SDK reports for one request."""
    return RequestEvent(
        method="GET",
        url=url,
        status_code=status_code,
        source=source,
        elapsed_ms=elapsed_ms,
        attempts=attempts,
        stored=False,
        ratelimit=ratelimit,
        cache_age_seconds=cache_age_seconds,
    )


def report_request(event: RequestEvent) -> None:
    """What a stand-in for the SDK client calls to report `event` to the
    running command, as the real client's `on_request` hook does."""
    click.get_current_context().obj.trace.record(event)


class _FakeAPI:
    """The real SDK client, with its in-memory cache and real `cache_only()` /
    `no_cache()`, over a mock transport: `sends` lists every request that
    reached the network as `(path, query params)`. `respond(path, params)`
    returns the JSON body, or an `httpx2.Response` to send as is. Like the
    CLI's own client, it never retries, and each invocation builds its own,
    which reports to that invocation's trace; they share the one cache."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        respond: Callable[[str, dict[str, str]], object],
    ) -> None:
        self.sends: list[tuple[str, dict[str, str]]] = []
        self._respond = respond
        http = httpx2.Client(transport=httpx2.MockTransport(self._handle))
        # The SDK caches nothing for an injected http_client without SDK
        # credentials, so the fake needs a token for cache flags to mean anything.
        cache = MemoryCache(ttl=3600)

        def _build(invocation: Invocation) -> Discogs:
            return Discogs(
                token="fake",  # noqa: S106  # placeholder, never reaches Discogs
                cache=cache,
                http_client=http,
                on_request=invocation.trace.record,
                max_retries=0,
            )

        monkeypatch.setattr(client_module, "_build", _build)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        params = dict(request.url.params)
        self.sends.append((request.url.path, params))
        body = self._respond(request.url.path, params)
        if isinstance(body, httpx2.Response):
            return body
        return httpx2.Response(200, json=body)


_LISTING_KEYS = {"search": "results", "releases": "releases", "versions": "versions"}


def _empty_listing(path: str, params: dict[str, str]) -> object:
    """Every listing is an empty page; every entity is `{"id": 1, ...}`."""
    key = _LISTING_KEYS.get(path.rsplit("/", 1)[-1])
    if key is None:
        return {"id": 1, "name": "Entity", "title": "Entity"}
    page = {"page": int(params.get("page", 1)), "pages": 1, "items": 0}
    return {"pagination": page, key: []}


class _Catalogue:
    """`rows` rows (default 300) behind every listing, titled `Row<id>e<edition>`.
    Only the last two rows of each API page pass the client-side filters
    (official format, role Main, year 1999, official version), so a `--limit
    2` filtered page fills on the last row of each 100-row scan page and every
    continuation needs a new request; with `sparse`, no row passes. Bumping
    `edition` stands in for Discogs changing data after a page was cached."""

    def __init__(self, rows: int = 300, *, sparse: bool = False) -> None:
        self.rows, self.sparse = rows, sparse
        self.edition = 1

    def __call__(self, path: str, params: dict[str, str]) -> object:
        key = _LISTING_KEYS.get(path.rsplit("/", 1)[-1])
        if key is None:
            return {"id": 1, "name": "Entity", "title": "Entity"}
        page, per = int(params["page"]), int(params["per_page"])
        rows = []
        for i in range((page - 1) * per, min(page * per, self.rows)):
            match = not self.sparse and i % per >= per - 2
            title = f"Row{i}e{self.edition}"
            row: dict[str, object] = {"id": i, "title": title, "type": "release"}
            if key == "results":
                row["format"] = ["Vinyl"] if match else ["Unofficial Release"]
            elif key == "releases":
                row["role"] = "Main" if match else "Remix"
                row["year"] = 1999 if match else 2000
            else:  # version rows print the label, not the title
                row["label"] = title
                row["format"] = "LP, Album" if match else "LP, Unofficial Release"
            rows.append(row)
        pagination = {"page": page, "pages": -(-self.rows // per), "items": self.rows}
        return {"pagination": pagination, key: rows}


_NEWEST_ADDED = datetime(2026, 10, 1, 12, tzinfo=timezone(timedelta(hours=-7)))


class _AddedCatalogue:
    """`rows` releases behind a date-sorted release search, five a page, and
    a `/releases/<id>` record for each. Release `i` was added `i` days before
    2026-10-01 (newest first), so `--added-since 2026-09-25` keeps ids 0-6;
    the ids in `unofficial` carry the "Unofficial Release" description, and
    with `shuffled` release 3 claims a later date than release 2."""

    def __init__(
        self,
        rows: int = 12,
        *,
        unofficial: frozenset[int] = frozenset(),
        shuffled: bool = False,
        hour: int = 12,
    ) -> None:
        self.rows, self.unofficial, self.shuffled = rows, unofficial, shuffled
        self.newest = _NEWEST_ADDED.replace(hour=hour)

    def __call__(self, path: str, params: dict[str, str]) -> object:
        if path == "/database/search":
            page, per = int(params.get("page", "1")), 5
            ids = range((page - 1) * per, min(page * per, self.rows))
            pages = -(-self.rows // per)
            urls = {"next": "https://api.discogs.com/next"} if page < pages else {}
            pagination = {"page": page, "pages": pages, "items": self.rows}
            results = [{"id": i, "type": "release", "title": f"T{i}"} for i in ids]
            return {"pagination": {**pagination, "urls": urls}, "results": results}
        release_id = int(path.rsplit("/", 1)[1])
        days_back = 1 if self.shuffled and release_id == 3 else release_id
        added = (self.newest - timedelta(days=days_back)).isoformat()
        descriptions = ["Album"]
        if release_id in self.unofficial:
            descriptions.append("Unofficial Release")
        return {
            "id": release_id,
            "title": f"T{release_id}",
            "artists": [
                {"id": 9, "name": "Band", "join": "&"},
                {"id": 7, "name": "Guest", "join": ""},
            ],
            "year": 2026,
            "master_id": 300 + release_id,
            "country": "US",
            "labels": [{"id": 8, "name": "Lab", "catno": f"C{release_id}"}],
            "formats": [{"name": "CD", "qty": "1", "descriptions": descriptions}],
            "date_added": added,
            "uri": f"https://www.discogs.com/release/{release_id}",
        }


def _tracks_fake(recorder: Callable[[], None]) -> SimpleNamespace:
    """A client serving `tracks @r123` whose lookup also runs `recorder`, the
    way the real client's `on_request` hook fires inside the SDK call."""
    track = fake_model(position="1", title="Song", duration="3:00", type=None)
    release = fake(id=123, title="Album", year=2020, artists=None, tracklist=[track])

    def _get(_id: int) -> object:
        recorder()
        return release

    return fake_client(releases_get=_get)


_ROW = re.compile(r"Row(\d+)e(\d+)")

# The `get collection` API (`_Collection`), its harness and result readers,
# shared by test_cli_collection.py, test_cli_collection_filters.py,
# test_cli_collection_views.py and test_cli_collection_random.py.
_USER = "/users/me"
_RECORDS = f"{_USER}/collection/folders/0/releases"
_FOLDER_LIST = f"{_USER}/collection/folders"
_FIELDS = f"{_USER}/collection/fields"
# The user's custom fields, by position: two grade dropdowns and the notes.
_FIELD_LIST = [
    {"id": 1, "name": "Media Condition", "type": "dropdown", "position": 1},
    {"id": 2, "name": "Sleeve Condition", "type": "dropdown", "position": 2},
    {"id": 3, "name": "Notes", "type": "textarea", "position": 3, "lines": 3},
]
_SEARCH = "/database/search"
# Folder 5 is "Vinyl", 1 is "Uncategorized"; 0 ("All") is never a record's.
# "To Sell" holds the records a test moves there through `odd`.
_FOLDERS = [
    {"id": 0, "name": "All", "count": 250},
    {"id": 1, "name": "Uncategorized", "count": 249},
    {"id": 5, "name": "Vinyl", "count": 1},
    {"id": 7, "name": "To Sell", "count": 0},
]


def _folder(folder_id: int) -> str:
    """The path of one folder's records."""
    return f"{_USER}/collection/folders/{folder_id}/releases"


# The Techno records: 12 of 250, on each of the three 100-record pages.
_TECHNO = (5, 17, 40, 99, 100, 130, 160, 199, 200, 210, 230, 249)
# The masters of the releases that have one: release 7 (records 3 and 120)
# is master 60, as release 1050 is when a test gives it one through `odd`;
# releases 1011 and 1012 are master 61. No other record has a `master_id`.
_MASTERS = {7: 60, 1011: 61, 1012: 61}

_VALUE_PATH = f"{_USER}/collection/value"
# The collection value as Discogs writes it, in the profile's currency.
_VALUE = {"minimum": "€75.50", "median": "€100.25", "maximum": "€1,250.00"}


def _too_many() -> httpx2.Response:
    return httpx2.Response(429, json={}, headers={"Retry-After": "30"})


class _Collection:
    """The token's user `me` owns `size` records, in collection order. Record
    `n` is release `1000 + n`, `Record <n>` by Artist (artist 4242) on Label
    (`CAT<n>`), an Electronic, House LP from 2001 in Uncategorized, added on
    2024-01-(n % 28 + 1), except that the `_TECHNO` records are Techno 12"
    singles from 1992 on Tresor, record 3 is release 7, rated 4, in Vinyl,
    record 120 is release 7 again, in Uncategorized, the releases in
    `_MASTERS` name their master, record 3 has a Media Condition and a Notes
    value, and `odd` replaces records by number. Each folder of `folders`
    (by default `_FOLDERS`) lists the records whose `folder_id` is its id,
    and folder 0 every record; the custom fields are `fields` (by default
    `_FIELD_LIST`). The profile adds `profile` (by default `curr_abbr: EUR`)
    and the collection value is `value` (by default `_VALUE`). `throttle`
    answers with a 429: `"identity"` the username, `"folders"` the folder
    list, `"fields"` the fields list, `"page:N"` page N of any folder. A
    search lists releases 1 and 2."""

    def __init__(
        self,
        size: int = 250,
        *,
        throttle: tuple[str, ...] = (),
        odd: dict[int, dict[str, Any]] | None = None,
        profile: dict[str, Any] | None = None,
        value: dict[str, Any] | None = None,
        folders: list[dict[str, Any]] | None = None,
        fields: list[dict[str, Any]] | None = None,
    ) -> None:
        self.size, self.throttle, self.odd = size, throttle, odd or {}
        self.profile = {"curr_abbr": "EUR"} if profile is None else profile
        self.value = _VALUE if value is None else value
        self.folders = _FOLDERS if folders is None else folders
        self.fields = _FIELD_LIST if fields is None else fields

    def __call__(self, path: str, params: dict[str, str]) -> object:
        if path == "/oauth/identity":
            if "identity" in self.throttle:
                return _too_many()
            return {"id": 7, "username": "me"}
        if path == _FIELDS:
            if "fields" in self.throttle:
                return _too_many()
            return {"fields": self.fields}
        if path == _FOLDER_LIST:
            if "folders" in self.throttle:
                return _too_many()
            return {"folders": self.folders}
        folder = re.fullmatch(rf"{_USER}/collection/folders/(\d+)/releases", path)
        if folder:
            page = int(params["page"])
            if f"page:{page}" in self.throttle:
                return _too_many()
            return self._page(int(folder[1]), page, int(params["per_page"]))
        if path == _USER:
            return {"id": 7, "username": "me", **self.profile}
        if path == _VALUE_PATH:
            return self.value
        if path == _SEARCH:
            rows = [{"id": i, "title": f"Title {i}", "type": "release"} for i in (1, 2)]
            pages = {"page": 1, "pages": 1, "items": 2, "per_page": 100}
            return {"pagination": pages, "results": rows}
        raise AssertionError(path)

    def _page(self, folder: int, page: int, per: int) -> object:
        """Page `page` of folder `folder`: every record for folder 0, else
        the records whose `folder_id` is `folder`."""
        records = [self.odd.get(n) or self.record(n) for n in range(self.size)]
        if folder:
            records = [r for r in records if r.get("folder_id") == folder]
        items = records[(page - 1) * per : page * per]
        pages = {"page": page, "pages": -(-len(records) // per), "items": len(records)}
        return {"pagination": {**pages, "per_page": per}, "releases": items}

    @staticmethod
    def record(n: int) -> dict[str, Any]:
        techno = n in _TECHNO
        release = {3: 7, 120: 7}.get(n, 1000 + n)
        return {
            "id": release,
            "instance_id": 10_000 + n,
            "folder_id": 5 if n == 3 else 1,
            "rating": 4 if n == 3 else 0,
            "date_added": f"2024-01-{n % 28 + 1:02d}T10:00:00-08:00",
            "basic_information": {
                "id": release,
                "title": f"Record {n}",
                "year": 1992 if techno else 2001,
                "artists": [{"id": 4242, "name": "Artist", "join": ""}],
                "labels": [
                    {"name": "Tresor" if techno else "Label", "catno": f"CAT{n}"}
                ],
                "formats": [
                    {
                        "name": "Vinyl",
                        "qty": "1",
                        "descriptions": ['12"', "33 ⅓ RPM"] if techno else ["LP"],
                    }
                ],
                "genres": ["Electronic"],
                "styles": ["Techno"] if techno else ["House"],
            }
            | ({"master_id": _MASTERS[release]} if release in _MASTERS else {}),
        } | (
            {
                "notes": [
                    {"field_id": 1, "value": "Very Good Plus (VG+)"},
                    {"field_id": 3, "value": "Shelf A3"},
                ]
            }
            if n == 3
            else {}
        )


class _Harness:
    """`_FakeAPI` over `collection`. With `token`, the environment holds the
    credentials of a user, as `get collection` needs."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        collection: _Collection | None = None,
        *,
        token: bool = True,
    ) -> None:
        if token:
            monkeypatch.setenv("DISCOGS_TOKEN", "test-token")
        self.api = _FakeAPI(monkeypatch, collection or _Collection())

    def run(self, *args: str) -> tuple[Result, list[tuple[str, dict[str, str]]]]:
        start = len(self.api.sends)
        result = CliRunner().invoke(cli, list(args))
        return result, list(self.api.sends[start:])


def _paths(sent: list[tuple[str, dict[str, str]]]) -> list[str]:
    return [path for path, _ in sent]


def _pages(sent: list[tuple[str, dict[str, str]]]) -> list[int]:
    return [int(params["page"]) for path, params in sent if path == _RECORDS]


def _document(result: Result) -> dict[str, Any]:
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def _refs(result: Result) -> list[str]:
    return [row["ref"] for row in _document(result)["results"]]


def _continuation(result: Result) -> list[str]:
    """The argv of the `Continue scan:` or `Next page:` footer."""
    line = next(
        line
        for line in result.stdout.splitlines()
        if line.startswith(("Continue scan:", "Next page:"))
    )
    return shlex.split(line.split(":", 1)[1])[1:]  # drop "agent-discogs"


_TECHNO_REFS = [f"@r{1000 + n}" for n in _TECHNO]


# The account `--owned`, `--wanted` and `get owned` read (`_Account`) and its
# harness, shared by test_cli_owned.py, test_cli_get_owned.py and
# test_searches.py.
class _Account:
    """Discogs as the token's user `me` sees it. Every listing holds releases
    1-5 (an artist's release 4 is a master; versions 2 and 3 are tagged
    "Unofficial Release", which a versions `format` filter matches); the
    "All" folder holds `size` records, all of other releases except release 2
    once (record 10), release 3 twice (records 20 and 150, the second on page
    2) and release 6 once, in no folder Discogs named (record 30). Each
    record names its release's master (`masters`): releases 2 and 3 are
    pressings of master 77, release 6 has master id 0, and the others none.
    The wantlist holds `wants` wants, all of other releases except release 1
    (want 5, page 1) and release 4 (want 120, page 2). Version, label and
    artist rows carry Discogs' `stats`, the user's `in_collection` being the
    copies the folder holds and `in_wantlist` 1 for a wanted release, except
    the row of release `unstated`, whose `stats.user` is null. `throttle`
    answers with a 429: `"identity"` the username, `"collection:N"`
    collection page N, `"folders"` the folder list, `"wants:N"` wants page
    N, and `"search:2"` a second search page (the search then has two). With
    `label_repeats`, a label catalogue sends releases 2 and 3 twice in a row
    each."""

    def __init__(
        self,
        size: int = 250,
        *,
        wants: int = 250,
        throttle: tuple[str, ...] = (),
        unstated: int | None = None,
        label_repeats: bool = False,
    ) -> None:
        self.size, self.throttle, self.unstated = size, throttle, unstated
        self.label_repeats = label_repeats
        # record: (release id, folder id)
        self.copies = {10: (2, 1), 20: (3, 5), 30: (6, None), 150: (3, 1)}
        self.masters = {2: 77, 3: 77, 6: 0}
        self.wants = [{5: 1, 120: 4}.get(n, 3000 + n) for n in range(wants)]

    def _stats(self, release_id: int) -> dict[str, Any]:
        held = sum(rid == release_id for rid, _ in self.copies.values())
        user = {"in_collection": held, "in_wantlist": int(release_id in self.wants)}
        return {
            "community": {"in_collection": 9, "in_wantlist": 3},
            "user": None if release_id == self.unstated else user,
        }

    def _wants_page(self, page: int, per: int) -> object:
        if f"wants:{page}" in self.throttle:
            return _too_many()
        ids = self.wants[(page - 1) * per : page * per]
        wants = [{"id": rid, "basic_information": {"id": rid}} for rid in ids]
        size = len(self.wants)
        pages = {"page": page, "pages": -(-size // per), "items": size}
        return {"pagination": {**pages, "per_page": per}, "wants": wants}

    def __call__(self, path: str, params: dict[str, str]) -> object:
        if path == "/oauth/identity":
            if "identity" in self.throttle:
                return _too_many()
            return {"id": 7, "username": "me"}
        if path == f"{_USER}/wants":
            return self._wants_page(int(params["page"]), int(params["per_page"]))
        if path == _FOLDER_LIST:
            return _too_many() if "folders" in self.throttle else {"folders": _FOLDERS}
        if path == _RECORDS:
            return self._folder_page(int(params["page"]), int(params["per_page"]))
        if path.startswith(f"{_USER}/collection/releases/"):
            release_id = int(path.rsplit("/", 1)[-1])
            items = [
                {"id": rid, "instance_id": n, "folder_id": folder}
                for n, (rid, folder) in sorted(self.copies.items())
                if rid == release_id
            ]
            pages = {"page": 1, "pages": 1, "items": len(items), "per_page": 100}
            return {"pagination": pages, "releases": items}
        key = path.rsplit("/", 1)[-1]
        # Version and label catalogue rows carry no type; they are releases.
        rows: list[dict[str, Any]] = [
            {"id": i, "title": f"Title {i}"} for i in range(1, 6)
        ]
        if key in ("versions", "releases"):
            for row in rows:
                row["stats"] = self._stats(row["id"])
        if key == "versions":
            for row in rows:
                unofficial = row["id"] in (2, 3)
                row["format"] = "CD, Unofficial Release" if unofficial else "CD"
            # The community's counts, which the row shows before the mark.
            rows[1]["stats"]["community"] = {"in_collection": 41, "in_wantlist": 284}
            if "format" in params:
                rows = [r for r in rows if params["format"] in r["format"].split(", ")]
            return {"pagination": _one_page(len(rows)), "versions": rows}
        if key == "releases" and path.startswith("/labels/"):
            if self.label_repeats:
                twice = (2, 3)
                rows = [
                    r for row in rows for r in [row] * (2 if row["id"] in twice else 1)
                ]
            return {"pagination": _one_page(len(rows)), "releases": rows}
        for row in rows:
            row["type"] = "release"
        if key == "releases":  # an artist's: release 4 is a master
            rows[3]["type"] = "master"
            return {"pagination": _one_page(5), "releases": rows}
        if key == "search":
            if "search:2" not in self.throttle:
                return {"pagination": _one_page(5), "results": rows}
            if params["page"] == "2":
                return _too_many()
            pages = {"page": 1, "pages": 2, "items": 105, "per_page": 100}
            return {"pagination": pages, "results": rows}
        return {"id": 1, "name": "Entity", "title": "Entity"}

    def _folder_page(self, page: int, per: int) -> object:
        if f"collection:{page}" in self.throttle:
            return _too_many()
        items = []
        for n in range((page - 1) * per, min(page * per, self.size)):
            rid, folder = self.copies.get(n, (1000 + n, 1))
            release = {"id": rid, "master_id": self.masters.get(rid)}
            items.append(
                {
                    "id": rid,
                    "instance_id": n,
                    "folder_id": folder,
                    "basic_information": release,
                }
            )
        pages = {"page": page, "pages": -(-self.size // per), "items": self.size}
        return {"pagination": {**pages, "per_page": per}, "releases": items}


class BackupAccount:
    """An account to back up, `me`, whose parts a test changes as it likes: raw
    API objects, pages of 100. `answers` maps a path, or a path and a page, to
    what is sent instead. Any path but the backups' own fails the test."""

    def __init__(self) -> None:
        self.folders = [{"id": 0, "name": "All"}, {"id": 1, "name": "Uncategorized"}]
        self.fields: list[dict[str, Any]] = []
        self.copies: list[dict[str, Any]] = []
        self.wants: list[dict[str, Any]] = []
        self.lists: list[dict[str, Any]] = []
        self.answers: dict[object, object] = {}

    @staticmethod
    def copy(instance_id: int, release_id: int = 7, **values: Any) -> dict[str, Any]:
        """A copy of `release_id`, in Uncategorized."""
        record = {"id": release_id, "instance_id": instance_id, "folder_id": 1}
        return {**record, "rating": 0, **values}

    @staticmethod
    def list_of(list_id: int, name: str, *items: Any, **values: Any) -> dict[str, Any]:
        """The detail of one list. An item is `(type, id, comment)`."""
        rows = [
            {"type": kind, "id": n, "display_title": f"{kind} {n}", "comment": text}
            for kind, n, text in items
        ]
        found = {"list_id": list_id, "name": name, "public": True, "description": ""}
        return {**found, "items": rows, **values}

    @property
    def index(self) -> list[dict[str, Any]]:
        """The rows of the list index."""
        names = ("name", "public", "description")
        return [
            {"id": found["list_id"], **{name: found.get(name) for name in names}}
            for found in self.lists
        ]

    def __call__(self, path: str, params: dict[str, str]) -> object:
        page = int(params.get("page", 1))
        for key in (path, (path, page)):
            if key in self.answers:
                return self.answers[key]
        listings = {
            f"{_USER}/collection/folders/0/releases": ("releases", self.copies),
            f"{_USER}/wants": ("wants", self.wants),
            f"{_USER}/lists": ("lists", self.index),
        }
        if path in listings:
            key, rows = listings[path]
            return self.page(key, rows, page)
        bodies = {
            "/oauth/identity": {"id": 1, "username": "me"},
            f"{_USER}/collection/folders": {"folders": self.folders},
            f"{_USER}/collection/fields": {"fields": self.fields},
            **{f"/lists/{found['list_id']}": found for found in self.lists},
        }
        return bodies[path]

    @staticmethod
    def page(
        key: str, rows: list[dict[str, Any]], page: int, *, total: int | None = None
    ) -> dict[str, Any]:
        """One page of `rows`, which counts `total` items: all of them, unless
        given."""
        items = len(rows) if total is None else total
        pages = max(1, -(-items // 100))
        return {
            "pagination": {"page": page, "pages": pages, "items": items},
            key: rows[(page - 1) * 100 : page * 100],
        }


@pytest.fixture
def backup_account(monkeypatch: pytest.MonkeyPatch) -> tuple[BackupAccount, _FakeAPI]:
    """An empty account and the API that serves it, with a token."""
    monkeypatch.setenv("DISCOGS_TOKEN", "fake")
    account = BackupAccount()
    return account, _FakeAPI(monkeypatch, account)


def backup(directory: Path, *args: str) -> Result:
    """`agent-discogs backup ARGS --output DIRECTORY`."""
    return CliRunner().invoke(cli, ["backup", *args, "--output", str(directory)])


def only_file(directory: Path) -> dict[str, Any]:
    """The backup in `directory`, which holds nothing else."""
    (path,) = directory.iterdir()
    return json.loads(path.read_text(encoding="utf-8"))


def call_tool(name: str, arguments: dict[str, Any]) -> Any:
    """The result of one call to a tool of the MCP server, through the SDK's own
    client, checked for what every result has: it fits the published schema, and the
    JSON text says the same as the structured content. The MCP SDK, which the `mcp`
    extra installs, is loaded here, so every module can import this one."""
    client_of = importlib.import_module("mcp").Client
    build = importlib.import_module("agent_discogs.mcp_server.server").build

    async def _run() -> Any:
        async with client_of(build()) as client:
            (tool,) = [t for t in (await client.list_tools()).tools if t.name == name]
            return tool, await client.call_tool(name, arguments)

    tool, result = asyncio.run(_run())
    schemas = importlib.import_module("jsonschema")  # comes with the MCP SDK
    schemas.validate(result.structured_content, tool.output_schema)
    summary, document = (block.text for block in result.content)
    assert summary.startswith(f"{name}:")
    assert json.loads(document) == result.structured_content
    return result


# Every tool of the MCP server. One that is added, renamed or removed changes what
# each client can do, so it changes here too, and in `scripts/check_mcp_server.py`.
MCP_TOOLS = (
    *("get_details", "get_tracklist", "search", "get_releases", "get_versions"),
    *("get_market_stats", "get_price_suggestions", "get_wantlist"),
    *("get_seller_inventory", "get_lists", "get_collection", "check_ownership"),
    *("analyze_collection", "get_collection_value", "get_guide"),
)


def _desk_scene() -> world.Scene:
    """The Discogs of `Desk`: that of the evaluation's tasks, with a wantlist, a list,
    a seller, and two copies of one release."""
    releases, copies = world.RELEASES, world.WORLD.copies
    wanted = (910004, 930002, 910003, 910002)
    when = "2024-05-01T10:00:00-07:00"
    listed = {
        "id": 55,
        "name": "To compare",
        "description": "Before buying",
        "public": False,
        "url": "https://www.discogs.com/lists/55",
        "date_added": when,
        "date_changed": when,
        "items": [
            {
                "type": "release",
                "id": 920002,
                "display_title": "Copper Weather",
                "comment": "KESTREL",
            },
            {"type": "master", "id": world.MASTER, "display_title": "Saltglass Hours"},
        ],
    }
    offers = (
        (910004, 33.0, "Near Mint (NM or M-)"),
        (930002, 12.5, "Very Good Plus (VG+)"),
        (960001, 9.5, "Good (G)"),
    )
    listings = tuple(
        world.make_listing(8000 + n, releases[key], price, grade, "Very Good (VG)")
        for n, (key, price, grade) in enumerate(offers)
    )
    return replace(
        world.WORLD,
        copies=(*copies[:3], copies[2], *copies[4:]),
        wants=tuple(releases[key] for key in wanted),
        lists={55: listed},
        inventories={"tern_records": listings},
    )


class Printed(NamedTuple):
    """What a command printed with `--json --budget-json`, and what it sent."""

    document: Any
    cost: dict[str, Any]
    sent: list[tuple[str, str]]


class Desk:
    """The installed `agent-discogs`, as a command and as an MCP server, over one
    synthetic Discogs and one cache. `fixture.fault` answers a request first."""

    def __init__(self, root: Path, fixture: Fixture) -> None:
        self.fixture = fixture
        self.shell = Shell(root, Runtime.current(sandboxed=SANDBOXED), fixture.port)

    def server(self, mode: str = "auto") -> Any:
        """The server and the SDK's client of it, an `evals.server.Server`, to enter.
        It is loaded by name: it needs the `mcp` extra."""
        return importlib.import_module("evals.server").Server(self.shell, mode)

    def cold(self) -> None:
        """Empty the cache, and forget what was sent."""
        shutil.rmtree(self.shell.cache)
        self.shell.cache.mkdir()
        self.fixture.reset()

    def sent(self) -> list[tuple[str, str]]:
        """The path and the query of each request since the last time, which arrived
        at Discogs: not what a process says that it sent."""
        found = [(r.path, r.query) for r in self.fixture.requests]
        self.fixture.requests.clear()
        return found

    def run(self, *argv: str) -> Printed:
        """Run `agent-discogs *argv` for its JSON."""
        self.fixture.requests.clear()
        words = ("agent-discogs", "--budget-json", *argv, "--json")
        output = self.shell.run(shlex.join(words), 60)
        stderr = output.stderr.decode()
        (budget,) = re.findall(r"^api-budget: (.+)$", stderr, re.MULTILINE)
        return Printed(json.loads(output.stdout), json.loads(budget), self.sent())


@contextlib.contextmanager
def open_desk(root: Path) -> Generator[Desk]:
    with Fixture(world.no_fault, _desk_scene(), serves=True) as fixture:
        yield Desk(root, fixture)


@pytest.fixture
def desk(tmp_path: Path) -> Iterator[Desk]:
    with open_desk(tmp_path / "desk") as opened:
        yield opened


def _one_page(items: int) -> dict[str, int]:
    return {"page": 1, "pages": 1, "items": items, "per_page": 5}


class _AccountHarness:
    """`_FakeAPI` over `account`. With `token`, the environment holds the
    credentials of a user, as `--owned` and `get owned` need."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, account: _Account, *, token: bool = True
    ) -> None:
        if token:
            monkeypatch.setenv("DISCOGS_TOKEN", "test-token")
        self.api = _FakeAPI(monkeypatch, account)

    def run(self, *args: str) -> tuple[Result, list[str]]:
        start = len(self.api.sends)
        result = CliRunner().invoke(cli, list(args))
        return result, [path for path, _ in self.api.sends[start:]]

    def pages(self) -> list[int]:
        return [int(p["page"]) for path, p in self.api.sends if path == _RECORDS]


# Where the system has a sandbox, a run of `evals/` is tested in it (macOS).
SANDBOXED = SANDBOX.exists()
EVAL_USAGE = Usage(100, 60, 10)

Session = Callable[..., tuple[dict[str, Any], str]]


@pytest.fixture
def session(tmp_path: Path) -> Session:
    """Runs one case of the evaluation with a scripted model. Returns its
    record and all that its tools answered."""

    def _run(
        goal: str,
        *steps: Step,
        cache: str = "cold",
        guidance: str = "stub",
        usage: Usage = EVAL_USAGE,
        limits: Limits = Limits(),  # noqa: B008
        guides: str = "checkout",
        trees: Mapping[str, Guides] | None = None,
        interface: str = "cli",
    ) -> tuple[dict[str, Any], str]:
        case = Case(goal, "tuning", cache, guidance, 1, guides, interface)
        root = tmp_path / "runs" / f"{len(list(tmp_path.rglob('work'))):03}"
        root.mkdir(parents=True)
        runtime = Runtime.current(sandboxed=SANDBOXED)
        known = trees or {"checkout": CHECKOUT}
        record = run_case(case, scripted(steps, usage), runtime, root, limits, known)
        transcript = (root / "transcript.jsonl").read_text(encoding="utf-8")
        messages = [json.loads(line) for line in transcript.splitlines()]
        answers = [m["content"] for m in messages if m["role"] == "tool"]
        return record, "\n".join(answers)

    return _run


@pytest.fixture
def mcp_call() -> Callable[..., Any]:
    """`mcp_call(tool, **arguments)`: the result of one `call_tool()`."""
    return lambda name, **arguments: call_tool(name, arguments)


@pytest.fixture
def mcp_answer(mcp_call: Callable[..., Any]) -> Callable[..., Any]:
    """`mcp_call`, for the structured content of a call that is no error."""

    def _answer(name: str, **arguments: Any) -> Any:
        result = mcp_call(name, **arguments)
        assert not result.is_error, result
        return result.structured_content

    return _answer


@pytest.fixture
def serve_user(monkeypatch: pytest.MonkeyPatch) -> Callable[..., _FakeAPI]:
    """Discogs as the user `me` sees it, over the collection given."""

    def _serve(world: Callable[[str, dict[str, str]], object]) -> _FakeAPI:
        monkeypatch.setenv("DISCOGS_TOKEN", "fake")
        return _FakeAPI(monkeypatch, world)

    return _serve


def fresh_json(api: _FakeAPI, *argv: str) -> tuple[Any, list[Any]]:
    """The document of `--fresh get ... --json`, and what it sent."""
    api.sends.clear()
    result = CliRunner().invoke(cli, ["--fresh", "get", *argv, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout), list(api.sends)
