"""`--jsonl` on `get`, `tracks` and `price`: one JSON record per ref,
written and flushed as each ref ends, and the optional `--progress` lines on
stderr."""

from __future__ import annotations

import io
import json
import signal
import sys
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner, Result

from agent_discogs import json_output
from agent_discogs.cli import cli
from tests.conftest import _FakeAPI, json_error, text_error


def _catalogue(path: str, params: dict[str, str]) -> object:
    """Release N is titled `RN`, with one track and a price of N dollars;
    release 404 does not exist. Artist 1 has 300 releases, none Main;
    master 1 has two versions, releases 1 and 2."""
    if path == "/masters/1/versions":
        rows = [{"id": n, "title": f"R{n}", "status": "Accepted"} for n in (1, 2)]
        pagination = {"page": 1, "pages": 1, "items": 2, "per_page": 5}
        return {"pagination": pagination, "versions": rows}
    if path == "/artists/1/releases":
        page = int(params.get("page", 1))
        rows = [
            {"id": n, "title": f"R{n}", "type": "release", "role": "Appearance"}
            for n in range((page - 1) * 100, page * 100)
        ]
        pagination = {"page": page, "pages": 3, "items": 300, "per_page": 100}
        return {"pagination": pagination, "releases": rows}
    kind, _, raw = path.rpartition("/")
    if raw == "404":
        return httpx2.Response(404, json={"message": "Release not found."})
    n = int(raw)
    if kind == "/releases":
        track = {"position": "1", "title": f"T{n}", "duration": "1:00"}
        return {"id": n, "title": f"R{n}", "tracklist": [track]}
    if kind == "/marketplace/price_suggestions":
        return {"Mint (M)": {"currency": "USD", "value": float(n)}}
    return {"num_for_sale": n, "blocked_from_sale": False}


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> _FakeAPI:
    return _FakeAPI(monkeypatch, _catalogue)


def _run(*argv: str) -> Result:
    return CliRunner().invoke(cli, list(argv))


def _records(result: Result) -> list[dict[str, Any]]:
    """stdout parsed line by line: every line one JSON object."""
    assert result.stdout.endswith("\n")
    return [json.loads(line) for line in result.stdout.splitlines()]


_REFS = ("@r1", "@r2", "@r404", "@r2", "@r3")


class TestRecords:
    def test_one_record_per_ref_in_order(self, api: _FakeAPI) -> None:
        result = _run("get", "release", *_REFS, "--jsonl")
        assert result.exit_code == 1
        records = _records(result)
        assert [(r["kind"], r["position"], r["ref"]) for r in records] == [
            ("result", 1, "@r1"),
            ("result", 2, "@r2"),
            ("error", 3, "@r404"),
            ("result", 4, "@r2"),
            ("result", 5, "@r3"),
        ]
        assert records[2]["error"]["code"] == "not_found"
        assert "result" not in records[2]
        # Each result is the --json document of its ref.
        documents = json.loads(_run("get", "release", *_REFS, "--json").stdout)
        assert [r.get("result", r.get("error")) for r in records] == [
            d.get("error", d) for d in documents
        ]
        assert result.stderr == "api: 4 requests\n"
        assert [path for path, _ in api.sends[:4]] == [
            "/releases/1",
            "/releases/2",
            "/releases/404",
            "/releases/3",
        ]

    @pytest.mark.parametrize(
        ("failure", "retryable"),
        [
            (httpx2.ConnectError("Connection refused"), True),
            (httpx2.ProxyError("407 Proxy Authentication Required"), False),
            (httpx2.Response(200, text="<html>"), True),
            (httpx2.Response(503, text="down"), True),
            (httpx2.Response(400, json={"message": "no"}), False),
            (httpx2.Response(429, json={}, headers={"Retry-After": "0"}), True),
        ],
        ids=lambda value: type(value).__name__,
    )
    def test_every_output_gives_the_same_retry_advice(
        self,
        monkeypatch: pytest.MonkeyPatch,
        failure: httpx2.Response | httpx2.TransportError,
        retryable: bool,
    ) -> None:
        """The error of the command, of an input and of a record: one request
        each, never sent again."""

        def respond(path: str, params: dict[str, str]) -> object:
            if path != "/releases/1":
                return _catalogue(path, params)
            if isinstance(failure, httpx2.Response):
                return failure
            raise failure

        monkeypatch.setenv("DISCOGS_TOKEN", "test-token")
        api = _FakeAPI(monkeypatch, respond)
        alone = json_error(_run("tracks", "@r1", "--json"))
        several = _run("tracks", "@r1", "@r2", "--json")
        lines = _run("tracks", "@r1", "@r2", "--jsonl")
        assert (several.exit_code, lines.exit_code) == (1, 1)
        assert alone["retryable"] is retryable
        assert json.loads(several.stdout)[0]["error"] == alone
        assert _records(lines)[0]["error"] == alone
        assert [path for path, _ in api.sends].count("/releases/1") == 3

    def test_each_record_is_flushed_before_the_next_lookup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[bytes] = []

        def respond(path: str, params: dict[str, str]) -> object:
            if path == "/releases/2":
                written = sys.stdout.buffer  # CliRunner's in-memory stdout
                assert isinstance(written, io.BytesIO)
                seen.append(written.getvalue())
            return _catalogue(path, params)

        _FakeAPI(monkeypatch, respond)
        result = _run("get", "release", "@r1", "@r2", "--jsonl")
        assert result.exit_code == 0
        (before_second,) = seen
        assert before_second.endswith(b"\n")
        assert json.loads(before_second) == _records(result)[0]

    def test_interruption_keeps_the_written_lines(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def respond(path: str, params: dict[str, str]) -> object:
            if path == "/releases/3":
                raise KeyboardInterrupt
            return _catalogue(path, params)

        api = _FakeAPI(monkeypatch, respond)
        result = _run("tracks", "@r1", "@r2", "@r3", "@r4", "--jsonl")
        assert result.exit_code == 130
        records = _records(result)
        assert [(r["kind"], r["position"], r["ref"]) for r in records] == [
            ("result", 1, "@r1"),
            ("result", 2, "@r2"),
            ("incomplete", 3, "@r3"),
            ("incomplete", 4, "@r4"),
        ]
        assert records[1]["result"]["tracklist"][0]["title"] == "T2"
        assert records[2] == {
            "kind": "incomplete",
            "position": 3,
            "ref": "@r3",
            "stop_reason": "interrupted",
        }
        assert [path for path, _ in api.sends] == [f"/releases/{n}" for n in (1, 2, 3)]

    def test_progress_reports_only_the_lookups_that_finished(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The `interrupted` records of refs Ctrl-C left undone get no
        progress line."""

        def respond(path: str, params: dict[str, str]) -> object:
            if path == "/releases/2":
                raise KeyboardInterrupt
            return _catalogue(path, params)

        _FakeAPI(monkeypatch, respond)
        result = _run("tracks", "@r1", "@r2", "@r3", "--jsonl", "--progress")
        assert result.exit_code == 130
        assert [r["kind"] for r in _records(result)] == [
            "result",
            "incomplete",
            "incomplete",
        ]
        progress = [
            line for line in result.stderr.splitlines() if line.startswith("progress")
        ]
        assert progress == ["progress 1/3 @r1: result"]

    def test_a_ctrl_c_while_writing_waits_for_the_record(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Ctrl-C while a record is written lands once it is written whole and
        counted: no half line, no position written twice."""
        api = _FakeAPI(monkeypatch, _catalogue)
        dumps = json_output.dumps
        calls: list[object] = []

        def interrupted_dumps(data: object) -> str:
            calls.append(data)
            if len(calls) == 1:
                signal.raise_signal(signal.SIGINT)
            return dumps(data)

        monkeypatch.setattr(json_output, "dumps", interrupted_dumps)
        result = _run("get", "release", "@r1", "@r2", "@r3", "--jsonl")
        assert result.exit_code == 130
        assert [(r["kind"], r["position"]) for r in _records(result)] == [
            ("result", 1),
            ("incomplete", 2),
            ("incomplete", 3),
        ]
        assert [path for path, _ in api.sends] == ["/releases/1"]

    def test_a_ctrl_c_while_writing_the_budget_stop_adds_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The record of the ref at which --max-requests ran out stays last."""
        _FakeAPI(monkeypatch, _catalogue)
        dumps = json_output.dumps

        def interrupted_dumps(data: Any) -> str:
            if data["kind"] == "incomplete":
                signal.raise_signal(signal.SIGINT)
            return dumps(data)

        monkeypatch.setattr(json_output, "dumps", interrupted_dumps)
        argv = ("release", "@r1", "@r2", "@r3", "--jsonl", "--max-requests", "1")
        result = _run("get", *argv)
        assert result.exit_code == 130
        assert [(r["position"], r.get("stop_reason")) for r in _records(result)] == [
            (1, None),
            (2, "max_requests"),
        ]

    @pytest.mark.parametrize("handler", [signal.SIG_IGN, signal.SIG_DFL])
    def test_a_ctrl_c_while_writing_goes_to_the_handler_it_found(
        self, monkeypatch: pytest.MonkeyPatch, handler: signal.Handlers
    ) -> None:
        """An ignored Ctrl-C stays ignored; the default action still runs."""
        _FakeAPI(monkeypatch, _catalogue)
        raised: list[int] = []
        monkeypatch.setattr(signal, "raise_signal", raised.append)
        dumps = json_output.dumps

        def interrupted_dumps(data: object) -> str:
            # A Ctrl-C reaches the handler in place while the record is written.
            current = signal.getsignal(signal.SIGINT)
            assert callable(current)
            current(signal.SIGINT, None)
            return dumps(data)

        monkeypatch.setattr(json_output, "dumps", interrupted_dumps)
        previous = signal.signal(signal.SIGINT, handler)
        try:
            result = _run("get", "release", "@r1", "--jsonl")
        finally:
            signal.signal(signal.SIGINT, previous)
        assert result.exit_code == 0
        assert [r["kind"] for r in _records(result)] == ["result"]
        assert raised == ([signal.SIGINT] if handler == signal.SIG_DFL else [])

    def test_a_ctrl_c_before_the_first_lookup_leaves_every_ref_undone(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def interrupted(_invocation: object) -> None:
            raise KeyboardInterrupt

        monkeypatch.setattr("agent_discogs.client._build", interrupted)
        result = _run("tracks", "@r1", "@r2", "--jsonl")
        assert result.exit_code == 130
        assert _records(result) == [
            {"kind": "incomplete", "position": n, "ref": f"@r{n}"}
            | {"stop_reason": "interrupted"}
            for n in (1, 2)
        ]

    def test_a_client_error_is_the_command_envelope(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(_invocation: object) -> None:
            raise ValueError("no client")

        monkeypatch.setattr("agent_discogs.client._build", broken)
        result = _run("tracks", "@r1", "@r2", "--jsonl")
        assert json_error(result)["message"] == "no client"

    def test_discogs_data_never_marks_a_record_incomplete(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A field Discogs sends that looks like a stop is data, not a stop."""

        def respond(path: str, params: dict[str, str]) -> object:
            body = _catalogue(path, params)
            assert isinstance(body, dict)
            return body | {"pagination": {"stop_reason": "max_requests"}}

        _FakeAPI(monkeypatch, respond)
        result = _run("get", "release", "@r1", "--jsonl", "--full")
        assert result.exit_code == 0
        (record,) = _records(result)
        assert record["kind"] == "result"
        assert "stop_reason" not in record

    @pytest.mark.usefixtures("api")
    def test_one_ref_keeps_the_record_format(self) -> None:
        result = _run("get", "release", "@r1", "--jsonl")
        assert result.exit_code == 0
        (record,) = _records(result)
        assert (record["kind"], record["position"], record["ref"]) == (
            "result",
            1,
            "@r1",
        )
        assert record["result"]["title"] == "R1"

        result = _run("get", "release", "@r404", "--jsonl")
        assert result.exit_code == 1
        (record,) = _records(result)
        assert record["kind"] == "error"
        assert record["error"]["code"] == "not_found"
        assert result.stderr == "api: 1 request\n"

    def test_an_embedded_newline_stays_in_its_record(self, api: _FakeAPI) -> None:
        result = _run("get", "release", "@r1\n@r2", "@r3", "--jsonl")
        assert result.exit_code == 1
        records = _records(result)
        assert len(records) == 2
        assert records[0]["ref"] == "@r1\n@r2"
        assert records[0]["error"]["code"] == "invalid_argument"
        assert records[1]["result"]["title"] == "R3"
        assert [path for path, _ in api.sends] == ["/releases/3"]

    @pytest.mark.usefixtures("api")
    def test_a_partial_listing_is_incomplete(self) -> None:
        argv = ["--fresh", "get", "releases", "@a1", "--role", "Main"]
        argv += ["--max-requests", "1"]
        result = _run(*argv, "--jsonl")
        assert result.exit_code == 0
        (record,) = _records(result)
        assert record["kind"] == "incomplete"
        assert record["stop_reason"] == "max_requests"
        assert record["result"]["pagination"]["stop_reason"] == "max_requests"
        # --json has the position, the ref and the stop beside the document.
        document = json.loads(_run(*argv, "--json").stdout)
        stop = {"position": 1, "ref": "@a1", "stop_reason": "max_requests"}
        assert document == record["result"] | stop

    def test_a_cache_miss_on_a_row_is_incomplete(self, api: _FakeAPI) -> None:
        """Under --cached, a `get versions --market` row whose stats are not
        cached reports its error in its row and fails the command, as with
        --json: only the versions page is cached here."""
        argv = ["--cached", "get", "versions", "@m1", "--market"]
        _run("get", "versions", "@m1", "--json")
        sent = len(api.sends)
        result = _run(*argv, "--jsonl")
        assert len(api.sends) == sent
        assert result.exit_code == 1
        (record,) = _records(result)
        assert {k: v for k, v in record.items() if k != "result"} == {
            "kind": "incomplete",
            "position": 1,
            "ref": "@m1",
            "stop_reason": "cache_miss",
        }
        assert [row["error"]["code"] for row in record["result"]["results"]] == [
            "cache_miss"
        ] * 2
        assert record["result"] == json.loads(_run(*argv, "--json").stdout)

    @pytest.mark.usefixtures("api")
    def test_full_records_hold_the_full_documents(self) -> None:
        result = _run("tracks", "@r1", "@r2", "--jsonl", "--full")
        assert result.exit_code == 0
        full = json.loads(_run("tracks", "@r1", "@r2", "--json", "--full").stdout)
        assert [r["result"] for r in _records(result)] == full

    @pytest.mark.usefixtures("api")
    def test_price_streams(self) -> None:
        result = _run("price", "@r2", "@r404", "--jsonl")
        assert result.exit_code == 1
        records = _records(result)
        assert records[0]["result"]["suggestions"] == {
            "Mint (M)": {"value": 2.0, "currency": "USD"}
        }
        assert records[1]["kind"] == "error"


class TestProgress:
    @pytest.mark.usefixtures("api")
    def test_progress_goes_to_stderr_with_the_debug_panel(self) -> None:
        argv = ["--debug", "--color", "always", "get", "release", "@r1", "@r404"]
        result = _run(*argv, "--jsonl", "--progress")
        assert "\x1b[" not in result.stdout + result.stderr
        assert result.exit_code == 1
        assert [r["kind"] for r in _records(result)] == ["result", "error"]
        lines = result.stderr.splitlines()
        assert [line for line in lines if line.startswith("progress")] == [
            "progress 1/2 @r1: result",
            "progress 2/2 @r404: error (not_found)",
        ]
        # Each line comes as its ref ends: the second request after the first.
        first = lines.index("progress 1/2 @r1: result")
        assert "/releases/404" not in "\n".join(lines[:first])
        assert "/releases/404" in "\n".join(lines[first:])
        panel = next(i for i, line in enumerate(lines) if line.startswith("── debug"))
        assert lines.index("progress 2/2 @r404: error (not_found)") < panel

    @pytest.mark.usefixtures("api")
    def test_progress_is_off_by_default(self) -> None:
        result = _run("get", "release", "@r1", "--jsonl")
        assert "progress" not in result.stderr

    @pytest.mark.usefixtures("api")
    def test_progress_shows_a_ref_as_one_line(self) -> None:
        result = _run("get", "release", "@r1\n\x1b[31m", "--jsonl", "--progress")
        assert result.stderr.splitlines()[0] == (
            "progress 1/1 @r1 \\x1b[31m: error (invalid_argument)"
        )

    @pytest.mark.usefixtures("api")
    def test_a_partial_listing_names_its_stop(self) -> None:
        argv = ["get", "releases", "@a1", "--role", "Main", "--max-requests", "1"]
        result = _run(*argv, "--jsonl", "--progress")
        assert result.stderr.splitlines()[0] == (
            "progress 1/1 @a1: incomplete (max_requests)"
        )


class TestRejected:
    """Invalid combinations fail before any request."""

    @pytest.mark.parametrize(
        ("argv", "message"),
        [
            (
                ["get", "release", "@r1", "--json", "--jsonl"],
                "--json and --jsonl are two output formats: pass one.",
            ),
            (
                ["get", "collection", "--jsonl"],
                (
                    "--jsonl and --progress need a command that accepts several "
                    "refs, and 'get collection' takes no ref: use --json."
                ),
            ),
            (
                ["get", "lists", "--json", "--progress"],
                (
                    "--jsonl and --progress need a command that accepts several "
                    "refs, and 'get lists' takes no ref: use --json."
                ),
            ),
            (
                ["price", "@r1", "--json", "--progress"],
                "--progress requires --jsonl.",
            ),
            (
                ["get", "inventory", "seller", "--jsonl"],
                (
                    "--jsonl and --progress need a command that accepts several "
                    "refs, and 'get inventory' takes a seller's username: use --json."
                ),
            ),
        ],
    )
    def test_json_envelope(self, api: _FakeAPI, argv: list[str], message: str) -> None:
        result = _run(*argv)
        assert json_error(result)["message"] == message
        assert api.sends == []

    @pytest.mark.parametrize(
        ("argv", "message"),
        [
            (["tracks", "@r1", "--progress"], "--progress requires --jsonl."),
            (["get", "release", "@r1", "--full"], "--full requires --json."),
            (["tracks", "@r1", "--full"], "--full requires --json."),
            (["get", "wantlist", "--full"], "--full requires --json."),
            (
                ["get", "collection", "--progress"],
                (
                    "--jsonl and --progress need a command that accepts several "
                    "refs, and 'get collection' takes no ref: use --json."
                ),
            ),
        ],
    )
    def test_text(self, api: _FakeAPI, argv: list[str], message: str) -> None:
        result = _run(*argv)
        assert text_error(result) == f"✗ {message}\n"
        assert api.sends == []

    def test_a_flag_error_is_the_command_envelope(self, api: _FakeAPI) -> None:
        result = _run("get", "release", "@r1", "@r2", "--jsonl", "--limit", "5")
        assert set(json.loads(result.stdout)) == {"error"}
        assert api.sends == []
