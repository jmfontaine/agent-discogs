"""The loopback server a run's commands talk to: the synthetic Discogs of
`world`, and the record of what each command sent and printed.

It runs in the harness's process, outside the sandbox, so a run cannot read
the world, and every process a run starts adds to the same counts. A request
counts whoever sends it. `program` asks for each one before it sends it, and
gets the refusal instead once the run has sent all it may. What a command
printed is the word of its launcher, which runs inside the sandbox: a report
with an unknown or used id is refused, but a run that forged a whole command
would add one.
"""

from __future__ import annotations

import json
import secrets
import selectors
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, NamedTuple, Self
from urllib.parse import parse_qsl, urlsplit

from evals.world import TOKEN, WORLD, Fault, Response, Scene

_LIMIT = 60  # requests per minute, as Discogs reports it
_WINDOW = 60.0  # seconds
# What a request gets once the run has sent all it may.
_SPENT = Response(
    429,
    {"message": "This session has used all its requests."},
    {"Retry-After": "86400"},
)


class Request(NamedTuple):
    path: str
    status: int
    query: str = ""


@dataclass
class Invocation:
    """One command a run started. `exit_code` stays None when it was killed."""

    program: str
    argv: list[str]
    cwd: str
    exit_code: int | None = None
    stdout: int = 0  # bytes
    stderr: int = 0


class Fixture:
    """A context manager; `url` is its address. `requests`, those that arrived,
    `refused`, how many were not let go, and `invocations` grow as the run goes.
    `reset()` empties them after the setup commands, and sets how many requests
    the run can send from then on, over all its processes."""

    def __init__(
        self, fault: Fault, scene: Scene = WORLD, *, serves: bool = False
    ) -> None:
        self.fault = fault
        self._scene = scene
        # Whether the MCP server may start. A session of the CLI must not find it:
        # nothing would see what it is asked.
        self._serves = serves
        self._max_sends: int | None = None
        # Called as each command starts and ends, before it goes on.
        self.on_command: Callable[[], None] = lambda: None
        self.requests: list[Request] = []
        self.invocations: list[Invocation] = []
        self._running: dict[str, Invocation] = {}
        self._sent: list[float] = []
        self.refused = 0
        self._allowed = 0  # requests let go
        self._expected = 0  # those of them that have not arrived
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.timeout = 0  # `_serve` waits, not `handle_request()`
        # Closing the first makes the second readable, which ends `_serve`.
        self._stop, self._stopped = socket.socketpair()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self.port: int = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.close()
        self._thread.join()

    def _serve(self) -> None:
        """Take connections until `__exit__`, then release the listener. It sleeps
        until one of the two comes, where `serve_forever()` looks for its end every
        half second and holds up the end of each run."""
        with self._server, self._stopped, selectors.DefaultSelector() as selector:
            selector.register(self._server, selectors.EVENT_READ)
            stopped = selector.register(self._stopped, selectors.EVENT_READ)
            while stopped not in [key for key, _ in selector.select()]:
                self._server.handle_request()

    def reset(self, max_sends: int | None = None) -> None:
        with self._lock:
            self._max_sends = max_sends
            self.requests.clear()
            self.invocations.clear()
            self._sent.clear()
            self.refused = self._allowed = self._expected = 0

    def _allow(self) -> bool:
        """Whether one more request can go, with the lock held."""
        if self._max_sends is not None and self._allowed >= self._max_sends:
            self.refused += 1
            return False
        self._allowed += 1
        return True

    def _limits(self) -> dict[str, str]:
        """The headers on the rate limit, with the lock held."""
        now = time.monotonic()
        self._sent = [t for t in self._sent if now - t < _WINDOW]
        used = min(len(self._sent), _LIMIT)
        return {
            "X-Discogs-Ratelimit": str(_LIMIT),
            "X-Discogs-Ratelimit-Used": str(used),
            "X-Discogs-Ratelimit-Remaining": str(_LIMIT - used),
        }

    def _answer(self, method: str, target: str, authorization: str) -> Response:
        """Answer one API request and count it, whatever the answer."""
        url = urlsplit(target)
        params = dict(parse_qsl(url.query))
        with self._lock:
            if self._expected:
                self._expected -= 1
                allowed = True
            else:  # sent by another program, which did not ask
                allowed = self._allow()
        if not allowed:
            response = _SPENT
        elif method != "GET":
            response = Response(405, {"message": "The evaluation is read-only."})
        elif authorization != f"Discogs token={TOKEN}":
            response = Response(401, {"message": "You must authenticate."})
        else:
            response = self.fault(url.path, params) or self._scene.respond(
                url.path, params
            )
        with self._lock:
            self.requests.append(Request(url.path, response.status, url.query))
            self._sent.append(time.monotonic())
            limits = self._limits()
        return response._replace(headers={**limits, **response.headers})

    def _report(self, target: str, body: dict[str, Any]) -> Response:
        """`program` says that a command started, asks before each request, then
        says that the command ended."""
        with self._lock:
            if target == "/_eval/send":
                if self._allow():
                    self._expected += 1
                    return Response(200, {"refusal": None})
                headers = {**self._limits(), **_SPENT.headers}
                refusal = {"status_code": _SPENT.status, "json": _SPENT.body}
                return Response(200, {"refusal": {**refusal, "headers": headers}})
            self.on_command()
            if target == "/_eval/start":
                invocation = Invocation(body["program"], body["argv"], body["cwd"])
                key = secrets.token_hex(8)
                self._running[key] = invocation
                self.invocations.append(invocation)
                return Response(200, {"id": key, "serves": self._serves})
            invocation = self._running.pop(body["id"])
            invocation.exit_code = int(body["exit_code"])
            invocation.stdout = int(body["stdout"])
            invocation.stderr = int(body["stderr"])
            return Response(200, {})

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size)
                if self.path.startswith("/_eval/"):
                    try:
                        response = fixture._report(self.path, json.loads(body))
                    except (LookupError, TypeError, ValueError):
                        response = Response(400, {"message": "No such command."})
                else:
                    authorization = self.headers.get("Authorization", "")
                    response = fixture._answer(self.command, self.path, authorization)
                payload = json.dumps(response.body).encode()
                self.send_response(response.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                for name, value in response.headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = do_PUT = do_DELETE = _serve  # noqa: N815

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                """Keep the server quiet."""

        return Handler
