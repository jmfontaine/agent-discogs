"""The programs an evaluation run finds on its PATH.

`shell` copies this file beside the pinned CLI and writes one launcher per
program, each running `python -I program.py <fixture url> <program> <args>`.
`agent-discogs` runs the CLI unchanged, but for its HTTP transport, which
sends every request to the fixture, the Keychain, which it finds absent, and
the guides, which it reads from the run's `skills` beside this file.
Any other name is a program a run must not use (`curl`, `open`, ...): it does
nothing but report the attempt. Not part of the package, and no option or
variable of the CLI leads here.

It imports nothing from `evals`, which a run cannot read.
"""

from __future__ import annotations

import functools
import io
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

import httpx2
from discogs_sdk import Discogs

import agent_discogs
from agent_discogs import client, keychain
from agent_discogs.commands import skills

_DISCOGS = "api.discogs.com"


class _ToFixture(httpx2.BaseTransport):
    """Sends the requests meant for Discogs to the fixture, and no other, as
    long as the run can send any."""

    def __init__(self, url: str) -> None:
        self._base = url
        self._url = httpx2.URL(url)
        self._transport = httpx2.HTTPTransport()

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.host != _DISCOGS:
            message = f"{request.url.host} is not reachable in this evaluation"
            raise httpx2.ConnectError(message, request=request)
        # Asked first, over the harness's own channel, so that a request past the
        # most a run can send never leaves, whichever process it is from.
        refusal = _post(f"{self._base}/_eval/send", {})["refusal"]
        if refusal is not None:
            return httpx2.Response(**refusal, request=request)
        request.url = request.url.copy_with(
            scheme="http", host=self._url.host, port=self._url.port
        )
        return self._transport.handle_request(request)


class _Counted(io.BufferedIOBase):
    """A binary stream that counts the bytes written to it."""

    def __init__(self, target: Any) -> None:
        self._target = target
        self.count = 0

    def writable(self) -> bool:
        return True

    def write(self, data: Any, /) -> int:
        self.count += len(data)
        return self._target.write(data)

    def flush(self) -> None:
        self._target.flush()


def _counted(stream: Any) -> tuple[io.TextIOWrapper, _Counted]:
    counted = _Counted(stream.buffer)
    raw: Any = counted
    text = io.TextIOWrapper(
        raw, encoding=stream.encoding, errors=stream.errors, line_buffering=True
    )
    return text, counted


def _post(url: str, body: dict[str, Any]) -> Any:
    # A loopback address `shell` wrote into the launcher.
    request = urllib.request.Request(url, json.dumps(body).encode())  # noqa: S310
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request) as response:
        return json.load(response)


def _run_cli(url: str, argv: list[str]) -> int:
    transport = _ToFixture(url)
    http = httpx2.Client(transport=transport)
    fixture_client = functools.partial(Discogs, http_client=http)
    client.Discogs = fixture_client  # ty: ignore[invalid-assignment]
    keychain.available = lambda: False  # ty: ignore[invalid-assignment]
    skills._SKILLS_ROOT = Path(__file__).with_name("skills")  # noqa: SLF001
    sys.argv = ["agent-discogs", *argv]
    try:
        agent_discogs.main()
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else int(e.code is not None)
    return 0


def main() -> None:
    url, program, *argv = sys.argv[1:]
    begun = {"program": program, "argv": argv, "cwd": str(Path.cwd())}
    started = _post(f"{url}/_eval/start", begun)
    sys.stdout, out = _counted(sys.stdout)
    sys.stderr, err = _counted(sys.stderr)
    exit_code = 1  # an uncaught exception's
    try:
        if program == "agent-discogs":
            exit_code = _run_cli(url, argv)
        else:
            print(f"{program}: not available in this evaluation", file=sys.stderr)
            exit_code = 126
    finally:
        ended = {
            "id": started["id"],
            "exit_code": exit_code,
            "stdout": out.count,
            "stderr": err.count,
        }
        _post(f"{url}/_eval/end", ended)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
