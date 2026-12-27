"""What one call to a tool of the MCP server may use and what it leaves behind: its
cache policy, its request cap, the calls that overlap it and the ones that follow, and
what becomes of a call the client gives up on.

The whole module skips where the `mcp` extra is not installed."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import AsyncGenerator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

import httpx2
import pytest
from discogs_sdk import SQLiteCache

pytest.importorskip("mcp")

from mcp import Client, MCPError
from mcp.shared.memory import create_client_server_memory_streams

from agent_discogs import account
from agent_discogs.collection import valuation
from agent_discogs.mcp_server import tools
from agent_discogs.mcp_server.contract import (
    DEFAULT_CAP,
    Answer,
    Call,
    Capped,
    Reading,
    cost_of,
)
from agent_discogs.mcp_server.server import build
from agent_discogs.mcp_server.tools import Tool
from agent_discogs.searches import Search, SearchPage, run_search, takes_cap
from tests.conftest import FakeKeychain, RealSdk

WAIT = 30  # seconds before a test that hangs fails


class Discogs:
    """A Discogs that knows every release. `asked` is the path and the credentials of
    each request; `failing` maps a path to its status; a request for `held` waits, in
    its worker thread, until `release` is set, and sets `arrived` first."""

    def __init__(self, sdk: RealSdk) -> None:
        self.asked: list[tuple[str, str]] = []
        self.failing: dict[str, int] = {}
        self.held: str | None = None
        self.arrived = threading.Event()
        self.release = threading.Event()
        self.sdk = sdk
        sdk.respond = self._respond

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        path, sent_by = request.url.path, request.headers.get("Authorization", "")
        self.asked.append((path, sent_by.removeprefix("Discogs token=")))
        if path == self.held:
            self.arrived.set()
            assert self.release.wait(WAIT)
        if path in self.failing:
            status = self.failing[path]
            headers = {"Retry-After": "7"} if status == 429 else {}
            return httpx2.Response(status, headers=headers, json={"message": "no"})
        if path == "/oauth/identity":
            return httpx2.Response(200, json={"id": 1, "username": self.asked[-1][1]})
        if path == "/database/search":
            row = {"id": 1, "type": "release", "title": "T1", "format": ["Vinyl"]}
            pages = {"page": 1, "pages": 1, "per_page": 50, "items": 1, "urls": {}}
            return httpx2.Response(200, json={"pagination": pages, "results": [row]})
        if path.endswith("/collection/value"):
            value = {"minimum": "$1.00", "median": "$2.00", "maximum": "$3.00"}
            return httpx2.Response(200, json=value)
        if path.startswith("/users/"):
            profile = {"id": 1, "username": path.split("/")[2], "curr_abbr": "USD"}
            return httpx2.Response(200, json=profile)
        number = int(path.rsplit("/", 1)[1])
        return httpx2.Response(200, json={"id": number, "title": f"T{number}"})

    @property
    def paths(self) -> list[str]:
        return [path for path, _token in self.asked]

    def nothing_open(self) -> bool:
        """Whether every client that opened the cache was closed: the last one to close
        removes the files SQLite keeps beside it."""
        return list(self.sdk.cache_home.rglob("cache.db-*")) == []


@pytest.fixture
def discogs(real_sdk: RealSdk) -> Discogs:
    return Discogs(real_sdk)


@contextlib.asynccontextmanager
async def _served() -> AsyncGenerator[Any]:
    """The client's end of a connection to a new server that exchanges messages, as
    over stdio. Leaving it closes the connection and waits for the server to end."""
    server = build()
    async with create_client_server_memory_streams() as (ours, (reads, writes)):
        options = server.create_initialization_options()
        serving = asyncio.create_task(server.run(reads, writes, options))
        try:
            yield ours
        finally:
            await ours[1].aclose()
            await serving


def session(steps: Callable[[Client], Awaitable[Any]]) -> Any:
    """What `steps` returns, given a client of a new server. It returns once every
    worker thread ended, as the server's own process does."""

    async def _run() -> Any:
        async with asyncio.timeout(WAIT), Client(_served()) as client:
            return await steps(client)

    return asyncio.run(_run())


async def ask(client: Client, *refs: str, **arguments: Any) -> Any:
    result = await client.call_tool("get_details", {"refs": list(refs), **arguments})
    return result.structured_content


def details_of(*refs: str, **arguments: Any) -> Any:
    return session(lambda client: ask(client, *refs, **arguments))


def refs(first: int, last: int) -> list[str]:
    return [f"@r{number}" for number in range(first, last + 1)]


def statuses(answer: Any) -> list[tuple[str, str]]:
    return [
        (r["ref"], r["error"]["code"] if r["status"] == "failed" else "found")
        for r in answer["results"]
    ]


def test_discovery_states_the_policies_and_the_default_cap() -> None:
    async def _listed(client: Client) -> Any:
        return (await client.list_tools()).tools

    tool = next(t for t in session(_listed) if t.name == "get_details")
    known = tool.input_schema["properties"]
    assert known["cache"]["enum"] == ["normal", "cached", "fresh"]
    assert known["cache"]["default"] == "normal"
    assert known["max_requests"]["default"] == DEFAULT_CAP
    assert f"at most {DEFAULT_CAP}" in tool.description
    assert tool.input_schema["required"] == ["refs"]


# The request cap


def test_a_long_batch_stops_at_the_default_and_goes_on(discogs: Discogs) -> None:
    async def _both(client: Client) -> Any:
        first = await ask(client, *refs(1, 12))
        following = await client.call_tool(
            first["next"]["tool"], first["next"]["arguments"]
        )
        return first, following.structured_content

    first, second = session(_both)
    assert statuses(first) == [(ref, "found") for ref in refs(1, 10)]
    assert (first["complete"], first["stop"]["reason"]) == (False, "max_requests")
    assert first["error"] is None
    assert first["next"]["arguments"] == {"refs": refs(11, 12)}
    assert (first["cost"]["requests"], second["cost"]["requests"]) == (10, 2)
    assert statuses(second) == [("@r11", "found"), ("@r12", "found")]
    assert (second["complete"], second["next"]) == (True, None)
    assert discogs.paths == [f"/releases/{n}" for n in range(1, 13)]


def test_the_last_request_allowed_is_no_stop(discogs: Discogs) -> None:
    answer = details_of(*refs(1, DEFAULT_CAP))
    assert (answer["complete"], answer["stop"]) == (True, None)
    assert len(discogs.asked) == DEFAULT_CAP


@pytest.mark.parametrize(
    ("cap", "found", "left"),
    [(2, 2, 10), (12, 12, 0), (11, 11, 1), (None, DEFAULT_CAP, 2)],
)
def test_an_explicit_cap_replaces_the_default(
    cap: int | None, found: int, left: int, discogs: Discogs
) -> None:
    answer = details_of(*refs(1, 12), max_requests=cap, cache="fresh")
    assert (len(answer["results"]), len(discogs.asked)) == (found, found)
    if left == 0:
        assert answer["next"] is None
    else:
        # The call that goes on keeps the policy and the cap.
        assert answer["next"]["arguments"] == {
            "refs": refs(found + 1, 12),
            "max_requests": cap,
            "cache": "fresh",
        }
        assert len(answer["next"]["arguments"]["refs"]) == left


def test_cached_refs_are_free_after_the_last_request(discogs: Discogs) -> None:
    async def _steps(client: Client) -> Any:
        await ask(client, "@r1")
        return await ask(client, "@r2", "@r3", "@r1", "@r4", "@r1", max_requests=2)

    answer = session(_steps)
    assert [ref for ref, _status in statuses(answer)] == ["@r2", "@r3", "@r1"]
    # Everything from the refused ref on is left, a cached one included.
    assert answer["next"]["arguments"]["refs"] == ["@r4", "@r1"]
    assert (answer["cost"]["requests"], answer["cost"]["cache_hits"]) == (2, 1)
    assert discogs.paths == ["/releases/1", "/releases/2", "/releases/3"]


def test_a_failed_request_counts_and_is_not_sent_again(discogs: Discogs) -> None:
    discogs.failing = {"/releases/1": 500, "/releases/2": 404}
    answer = details_of("@r1", "@r2", "@r3", max_requests=2)
    assert statuses(answer) == [("@r1", "api_error"), ("@r2", "not_found")]
    assert (answer["stop"]["reason"], answer["error"]) == ("max_requests", None)
    assert answer["next"]["arguments"]["refs"] == ["@r3"]
    assert answer["cost"]["requests"] == 2
    assert discogs.paths == ["/releases/1", "/releases/2"]


@pytest.mark.parametrize("cap", [2, 5])
def test_nothing_is_sent_after_a_rate_limit(cap: int, discogs: Discogs) -> None:
    discogs.failing = {"/releases/2": 429}

    async def _steps(client: Client) -> Any:
        refs = ["@r1", "@r2", "@r3", "@r1", "@r2"]
        stopped = await client.call_tool(
            "get_details", {"refs": refs, "max_requests": cap, "max_age_seconds": 600}
        )
        sent = list(discogs.paths)
        discogs.failing = {}
        following = stopped.structured_content["next"]
        rest = await client.call_tool(following["tool"], following["arguments"])
        return stopped, sent, rest.structured_content

    result, sent, rest = session(_steps)
    answer = result.structured_content
    assert sent == ["/releases/1", "/releases/2"]
    # What was read is kept and usable, and so is the reason of the refused ref.
    assert not result.is_error
    assert statuses(answer) == [("@r1", "found"), ("@r2", "rate_limited")]
    assert (answer["complete"], answer["error"]) == (False, None)
    assert (answer["cost"]["requests"], answer["cost"]["rate_limited"]) == (2, 1)
    # The wait is Discogs' own, wherever a client looks for it.
    stop = answer["stop"]
    assert (stop["reason"], stop["retry_after"]) == ("rate_limited", 7)
    assert answer["results"][1]["error"]["retry_after"] == 7
    assert "Wait 7 seconds" in stop["advice"]
    assert f"Stopped early (rate_limited): {stop['advice']}" in result.content[0].text
    # The refused ref is read again, and the ones after it for the first time.
    assert answer["next"]["arguments"] == {
        "refs": ["@r2", "@r3", "@r1", "@r2"],
        "max_requests": cap,
        "max_age_seconds": 600,
    }
    assert [ref for ref, _ in statuses(rest)] == ["@r2", "@r3", "@r1", "@r2"]
    assert (rest["complete"], rest["next"]) == (True, None)
    assert discogs.paths[2:] == ["/releases/2", "/releases/3"]


def test_a_call_with_nothing_but_a_rate_limit_failed(discogs: Discogs) -> None:
    discogs.failing = {"/releases/1": 429}

    async def _steps(client: Client) -> Any:
        return await client.call_tool("get_details", {"refs": ["@r1", "@r2"]})

    result = session(_steps)
    assert result.is_error
    assert result.structured_content["next"]["arguments"] == {"refs": ["@r1", "@r2"]}
    assert discogs.paths == ["/releases/1"]


def test_a_rate_limit_for_want_of_credentials_says_to_set_them(
    discogs: Discogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DISCOGS_TOKEN")
    discogs.failing = {"/releases/1": 429}
    stop = details_of("@r1")["stop"]
    assert "without credentials" in stop["advice"]
    assert "Wait" not in stop["advice"]


@pytest.mark.parametrize("cap", [0, -1, 1.5, "5", True])
def test_an_invalid_cap_sends_nothing(cap: Any, discogs: Discogs) -> None:
    answer = details_of("@r1", max_requests=cap)
    assert answer["error"]["code"] == "invalid_argument"
    assert "max_requests: " in answer["error"]["message"]
    assert (discogs.asked, discogs.sdk.clients) == ([], [])


class Searching(Capped):
    """The arguments of a search, only some of whose reads can stop at a cap."""

    release_type: Literal["all", "official"] = "all"
    owned: bool = False

    def search(self, cap: int | None) -> Search:
        kind = self.release_type
        return Search(
            query="blue", release_type=kind, owned=self.owned, max_requests=cap
        )

    @property
    def can_stop(self) -> bool:
        return takes_cap(self.search(None))


def _search(call: Call, given: Searching) -> list[Any]:
    """The cap of the search, and whether its marks were cut short."""
    page = run_search(call.invocation, given.search(given.cap))
    assert isinstance(page, SearchPage)
    owned = page.ownership
    return [given.cap, owned is not None and owned.stop is not None]


def _tool(name: str, arguments: type[Any], run: Callable[..., list[Any]]) -> Tool:
    """A tool whose results are what `run` returns."""

    def _answer(call: Call, given: Any) -> Answer:
        results = run(call, given)
        return Answer(
            results=results,
            page=None,
            complete=True,
            stop=None,
            next=None,
            error=None,
            cost=cost_of(call.invocation.trace),
        )

    return Tool(
        name=name,
        title=name,
        description="",
        arguments=arguments,
        answer=Answer,
        run=_answer,
        summarize=lambda _answer: [],
    )


@pytest.mark.parametrize(
    ("given", "cap", "cut", "sent"),
    [
        ({}, None, False, 1),
        ({"max_requests": None}, None, False, 1),
        ({"release_type": "official"}, DEFAULT_CAP, False, 1),
        ({"release_type": "official", "max_requests": 40}, 40, False, 1),
        # The page is sent first, and leaves nothing for the username.
        ({"owned": True, "max_requests": 1}, 1, True, 1),
    ],
)
def test_the_default_applies_only_where_a_cap_can_stop_the_read(
    given: dict[str, Any],
    cap: int | None,
    cut: bool,  # a parameter of the cases
    sent: int,
    discogs: Discogs,
) -> None:
    tool = _tool("search", Searching, _search)
    answer: Any = tool.call(given, threading.Event()).structured_content
    # The application refuses a cap for the first two itself: none was passed on.
    assert (answer["results"], answer["error"]) == ([cap, cut], None)
    assert answer["cost"]["requests"] == len(discogs.asked) == sent


def _value(call: Call, _arguments: Reading) -> list[Any]:
    return [valuation(call.invocation).currency]


def test_a_read_that_never_stops_at_a_cap_has_none(discogs: Discogs) -> None:
    tool = _tool("value", Reading, _value)
    assert "max_requests" not in tool.listing().input_schema["properties"]
    answer: Any = tool.call({}, threading.Event()).structured_content
    assert (answer["results"], answer["cost"]["requests"]) == (["USD"], 3)
    assert len(discogs.asked) == 3


@pytest.mark.parametrize(
    ("tool", "said"),
    [
        (_tool("search", Searching, _search), "max_requests: nothing in this call"),
        (_tool("value", Reading, _value), "an unknown argument: "),
    ],
)
def test_a_cap_nothing_can_stop_at_is_refused_before_the_read(
    tool: Tool, said: str, discogs: Discogs
) -> None:
    result: Any = tool.call({"max_requests": 5}, threading.Event())
    error = result.structured_content["error"]
    assert (result.is_error, error["code"]) == (True, "invalid_argument")
    assert error["message"].startswith(said)
    assert (discogs.asked, discogs.sdk.clients) == ([], [])


# The cache policies


def test_the_policies_over_a_cold_a_warm_and_a_stale_cache(
    discogs: Discogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1_000_000.0
    monkeypatch.setattr("time.time", lambda: now)

    def _cost(**policy: Any) -> tuple[int, int, int, int]:
        cost = details_of("@r1", **policy)["cost"]
        keys = ("requests", "cache_hits", "cache_misses", "cache_stale")
        return tuple(cost[key] for key in keys)

    assert _cost(cache="cached") == (0, 0, 1, 0)
    assert _cost(cache="fresh") == (1, 0, 0, 0)
    assert _cost(cache="cached") == (0, 0, 1, 0)  # a fresh read stores nothing
    assert _cost() == (1, 0, 0, 0)
    assert _cost(cache="normal") == (0, 1, 0, 0)
    now += 100
    assert _cost(max_age_seconds=100) == (0, 1, 0, 0)
    assert _cost(max_age_seconds=99, cache="cached") == (0, 0, 1, 1)
    assert _cost(max_age_seconds=99) == (1, 0, 0, 1)
    assert _cost(max_age_seconds=0, cache="cached") == (0, 1, 0, 0)
    assert len(discogs.asked) == 3


def test_a_ref_the_cache_does_not_have_fails_alone(
    discogs: Discogs, caplog: pytest.LogCaptureFixture
) -> None:
    async def _steps(client: Client) -> Any:
        await ask(client, "@r1")
        return await ask(client, "@r2", "@r1", cache="cached")

    answer = session(_steps)
    assert statuses(answer) == [("@r2", "cache_miss"), ("@r1", "found")]
    assert "Discogs was not asked" in answer["results"][0]["error"]["message"]
    assert caplog.text == ""  # the answer says it all
    assert answer["complete"] is True
    assert discogs.paths == ["/releases/1"]


@pytest.mark.parametrize(
    "policy",
    [
        {"cache": "fresh", "max_age_seconds": 60},
        {"cache": "clear"},
        {"max_age_seconds": -1},
        {"max_age_seconds": "10m"},
        {"token": "s3cret"},
    ],
)
def test_an_invalid_policy_sends_nothing(
    policy: dict[str, Any], discogs: Discogs
) -> None:
    answer = details_of("@r1", **policy)
    assert answer["error"]["code"] == "invalid_argument"
    assert "s3cret" not in answer["error"]["message"]
    assert (discogs.asked, discogs.sdk.clients) == ([], [])


def test_a_fresh_read_works_without_a_usable_cache(discogs: Discogs) -> None:
    (discogs.sdk.cache_home / "agent-discogs").write_text("a file, not a directory")
    (failed,) = details_of("@r1")["results"]
    assert failed["error"]["code"] == "cache_error"
    assert '`cache` set to "fresh" reads without it' in failed["error"]["advice"]
    (offline,) = details_of("@r1", cache="cached")["results"]
    assert "fresh" not in offline["error"]["advice"]
    assert statuses(details_of("@r1", cache="fresh")) == [("@r1", "found")]


# Each call on its own


def _username(call: Call, _arguments: Any) -> list[Any]:
    """The user of the call, asked for twice, as a lookup of their own data does."""
    return [account.username(call.invocation), account.username(call.invocation)]


def test_each_call_uses_the_credentials_of_its_moment(
    discogs: Discogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(tools.TOOLS, "whoami", _tool("whoami", Capped, _username))

    async def _steps(client: Client) -> list[Any]:
        seen = []
        for token in ("first", "second", "first"):
            monkeypatch.setenv("DISCOGS_TOKEN", token)
            answer = (await client.call_tool("whoami", {})).structured_content
            seen.append((answer["results"], answer["cost"]["requests"]))
        return seen

    # The username is looked up once per call, and cached for its own token only.
    assert session(_steps) == [
        (["first", "first"], 1),
        (["second", "second"], 1),
        (["first", "first"], 0),
    ]
    assert discogs.nothing_open()


def test_the_stored_token_is_read_again_for_each_call(
    discogs: Discogs, fake_keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DISCOGS_TOKEN")

    async def _steps(client: Client) -> None:
        for token in ("first", "second"):
            fake_keychain.stored = token
            await ask(client, "@r1", cache="fresh")

    session(_steps)
    assert discogs.asked == [("/releases/1", "first"), ("/releases/1", "second")]


def test_overlapping_calls_share_nothing(
    discogs: Discogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _steps(client: Client) -> Any:
        await ask(client, "@r3")
        discogs.held = "/releases/1"
        monkeypatch.setenv("DISCOGS_TOKEN", "first")
        slow = asyncio.create_task(ask(client, "@r1", "@r2", "@r9", max_requests=2))
        assert await asyncio.to_thread(discogs.arrived.wait, WAIT)
        monkeypatch.setenv("DISCOGS_TOKEN", "test-token")
        offline = await ask(client, "@r3", "@r1", cache="cached")
        monkeypatch.setenv("DISCOGS_TOKEN", "second")
        fresh = await ask(client, "@r3", cache="fresh")
        assert not slow.done()
        discogs.release.set()
        return await slow, offline, fresh

    slow, offline, fresh = session(_steps)
    assert statuses(slow) == [("@r1", "found"), ("@r2", "found")]
    assert slow["next"]["arguments"]["refs"] == ["@r9"]
    assert statuses(offline) == [("@r3", "found"), ("@r1", "cache_miss")]
    assert statuses(fresh) == [("@r3", "found")]
    assert [a["cost"]["requests"] for a in (slow, offline, fresh)] == [2, 0, 1]
    assert discogs.asked == [
        ("/releases/3", "test-token"),
        ("/releases/1", "first"),
        ("/releases/3", "second"),
        ("/releases/2", "first"),
    ]
    assert discogs.nothing_open()


# Calls the client gives up on


async def _give_up(call: asyncio.Task[Any]) -> None:
    """Cancel `call` as a client does, which tells the server."""
    call.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await call


def test_cancel_during_cache_lookup_prevents_the_send(
    discogs: Discogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancelled = threading.Event()
    lookup = SQLiteCache.get_with_age

    def cancel_on_miss(cache: SQLiteCache, key: str) -> Any:
        result = lookup(cache, key)
        cancelled.set()
        return result

    with monkeypatch.context() as patch:
        patch.setattr(SQLiteCache, "get_with_age", cancel_on_miss)
        with pytest.raises(asyncio.CancelledError):
            tools.TOOLS["get_details"].call({"refs": ["@r1", "@r2"]}, cancelled)

    assert discogs.paths == []
    assert discogs.nothing_open()
    assert statuses(details_of("@r1")) == [("@r1", "found")]
    assert discogs.paths == ["/releases/1"]


def test_a_cancelled_call_sends_nothing_more(discogs: Discogs) -> None:
    async def _steps(client: Client) -> Any:
        discogs.held = "/releases/1"
        call = asyncio.create_task(ask(client, "@r1", "@r2", "@r3"))
        assert await asyncio.to_thread(discogs.arrived.wait, WAIT)
        await _give_up(call)
        # The server still answers, and the late result reaches no other call.
        following = await ask(client, "@r4")
        discogs.release.set()
        return following, await ask(client, "@r5")

    following, last = session(_steps)
    assert statuses(following) == [("@r4", "found")]
    assert statuses(last) == [("@r5", "found")]
    assert following["cost"]["requests"] == last["cost"]["requests"] == 1
    assert discogs.paths == ["/releases/1", "/releases/4", "/releases/5"]
    assert discogs.nothing_open()


class OneWorker(ThreadPoolExecutor):
    """One worker, so a second call waits; `submitted` counts the calls handed over."""

    def __init__(self) -> None:
        super().__init__(1)
        self.submitted = asyncio.Semaphore(0)

    def submit(self, *args: Any, **kwargs: Any) -> Any:
        self.submitted.release()
        return super().submit(*args, **kwargs)


def test_a_call_cancelled_in_the_queue_never_starts(discogs: Discogs) -> None:
    async def _steps(client: Client) -> Any:
        worker = OneWorker()
        asyncio.get_running_loop().set_default_executor(worker)
        discogs.held = "/releases/1"
        running = asyncio.create_task(ask(client, "@r1"))
        await worker.submitted.acquire()
        queued = asyncio.create_task(ask(client, "@r2"))
        await worker.submitted.acquire()
        await _give_up(queued)
        following = asyncio.create_task(ask(client, "@r3"))
        discogs.release.set()
        return await running, await following

    running, following = session(_steps)
    assert statuses(running) == [("@r1", "found")]
    assert statuses(following) == [("@r3", "found")]
    assert discogs.paths == ["/releases/1", "/releases/3"]
    assert len(discogs.sdk.clients) == 2


def test_closing_the_connection_stops_the_work(discogs: Discogs) -> None:
    discogs.held = "/releases/1"

    async def _run() -> None:
        async with asyncio.timeout(WAIT):
            async with Client(_served()) as client:
                call = asyncio.create_task(ask(client, "@r1", "@r2"))
                assert await asyncio.to_thread(discogs.arrived.wait, WAIT)
            # The connection is closed, with the request still on its way.
            discogs.release.set()
            with pytest.raises(MCPError):
                await call

    asyncio.run(_run())
    assert discogs.paths == ["/releases/1"]
    assert discogs.nothing_open()
