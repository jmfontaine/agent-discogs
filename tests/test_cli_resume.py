"""`--resume FILE` with `--jsonl`: a run kept in a file as it goes, and the
same command finishing it after an interruption, a budget stop or a kill,
whatever the cache holds."""

from __future__ import annotations

import errno
import json
import os
import re
import shlex
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner, Result

import agent_discogs.client as client_module
from agent_discogs.cli import cli
from tests.conftest import REPO_ROOT, _FakeAPI, json_error, run_doc_filter, text_error


class World:
    """Release N is `RN`; release 404 does not exist. Artist 1 has 300
    releases, 3 of them by role Main. `stop_at` holds the paths that press
    Ctrl-C and `failing` those that fail, each with its answer or its
    connection error, once each; `header` is one the transport refuses to
    send."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
        self._monkeypatch = monkeypatch
        self.file = path
        self.stop_at: set[str] = set()
        self.failing: dict[str, httpx2.Response | httpx2.TransportError] = {}
        self.header: str | None = None
        self.empty_cache()

    def empty_cache(self) -> None:
        """A client that has cached nothing, as once every entry expired."""
        self.api = _FakeAPI(self._monkeypatch, self._respond)

    def sign_in(self) -> None:
        """Credentials for the errors to name; the client has its own."""
        self._monkeypatch.setenv("DISCOGS_TOKEN", "test-token")

    def _respond(self, path: str, params: dict[str, str]) -> object:
        if path in self.stop_at:
            self.stop_at.remove(path)
            raise KeyboardInterrupt
        failure = self.failing.pop(path, None)
        if isinstance(failure, httpx2.TransportError):
            raise failure
        if failure is not None:
            return failure
        if self.header:
            text = f"Illegal header value {self.header.encode()!r}"
            raise httpx2.LocalProtocolError(text)
        kind, _, raw = path.rpartition("/")
        if raw == "404":
            return httpx2.Response(404, json={"message": "Release not found."})
        if raw == "releases":
            page = int(params["page"])
            rows = [
                {"id": n, "title": f"Row{n}", "type": "release"}
                | {"role": "Main" if n % 100 == 50 else "Remix"}
                for n in range((page - 1) * 100, page * 100)
            ]
            pages = {"page": page, "pages": 3, "items": 300, "per_page": 100}
            return {"pagination": pages, "releases": rows}
        n = int(raw)
        if kind == "/marketplace/stats":
            return {"num_for_sale": n, "blocked_from_sale": False}
        return {"id": n, "title": f"R{n}", "tracklist": []}

    def run(self, argv: str, *more: str, resume: bool = True) -> Result:
        """The command and `--jsonl`, with `--resume` unless told otherwise,
        its sends counted from zero."""
        self.api.sends.clear()
        saved = ["--resume", str(self.file)] if resume else []
        args = [*shlex.split(argv), "--jsonl", *saved, *more]
        return CliRunner().invoke(cli, args)

    def follow(self, args: list[str], *, runs: int = 10) -> list[Result]:
        """Reading Many Refs, step 2, as a caller does it: the same command
        until stderr says that nothing is left to run."""
        results: list[Result] = []
        while not results or "nothing left to run" not in results[-1].stderr:
            assert len(results) < runs, "the run never ends"
            results.append(CliRunner().invoke(cli, args))
        return results

    @property
    def sent(self) -> list[str]:
        return [path for path, _ in self.api.sends]

    @property
    def lines(self) -> list[Any]:
        return [json.loads(line) for line in self.file.read_text().splitlines()]

    def final(self) -> list[Any]:
        """The file's last `result` or `error` record of each position."""
        by_position = {
            r["position"]: r for r in self.lines if r["kind"] in ("result", "error")
        }
        return [by_position[n] for n in sorted(by_position)]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> World:
    return World(monkeypatch, tmp_path / "run.jsonl")


def _records(result: Result) -> list[dict[str, Any]]:
    return [json.loads(line) for line in result.stdout.splitlines()]


def _shape(records: list[dict[str, Any]]) -> list[tuple[str, int, str]]:
    return [(r["kind"], r["position"], r["ref"]) for r in records]


_RUN = "get release @r1 @r404 @r1 @r2 @r3 @r1"


class TestRun:
    def test_a_whole_run_is_kept_as_printed(self, world: World) -> None:
        plain = world.run(_RUN, resume=False)
        assert not world.file.exists()
        world.empty_cache()
        result = world.run(_RUN)
        assert result.exit_code == plain.exit_code == 1
        assert result.stdout == plain.stdout
        header, *records = world.lines
        assert header == {
            "kind": "run",
            "version": 1,
            "noun": "release",
            "refs": ["@r1", "@r404", "@r1", "@r2", "@r3", "@r1"],
            "options": {},
        }
        assert records == _records(result)

    def test_an_interrupted_run_ends_as_an_uninterrupted_one(
        self, world: World
    ) -> None:
        """A repeated ref, a failed one, no warm cache: every position ends
        with the record it would have had, and none done is looked up."""
        whole = _records(world.run(_RUN, resume=False))
        world.empty_cache()
        world.stop_at = {"/releases/2"}
        first = world.run(_RUN)
        assert first.exit_code == 130
        assert _shape(_records(first)) == [
            ("result", 1, "@r1"),
            ("error", 2, "@r404"),
            ("result", 3, "@r1"),
            ("incomplete", 4, "@r2"),
            ("incomplete", 5, "@r3"),
            ("incomplete", 6, "@r1"),
        ]
        assert "resume" not in first.stderr

        world.empty_cache()
        second = world.run(_RUN)
        assert world.sent == ["/releases/2", "/releases/3", "/releases/1"]
        assert _records(second) == whole[3:]
        assert world.final() == whole
        # The run holds a failed ref, whichever command met it.
        assert second.exit_code == 1
        assert second.stderr.startswith(
            "resume: 3 of 6 inputs done, 1 of them failed; continuing at input 4, @r2\n"
        )

    def test_a_complete_run_sends_nothing(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world.run("tracks @r1 @r2")
        saved = world.file.read_bytes()

        def unbuilt(_invocation: object) -> None:
            raise AssertionError("no client is needed")

        monkeypatch.setattr(client_module, "_build", unbuilt)
        # `tracks` is `get tracklist`.
        for argv in ("tracks @r1 @r2", "get tracklist @r1 @r2"):
            result = world.run(argv)
            assert result.exit_code == 0
            assert result.stdout == ""
            assert result.stderr == "resume: all 2 inputs done; nothing left to run\n"
        assert world.file.read_bytes() == saved

    def test_failures_are_done_until_their_lines_are_dropped(
        self, world: World
    ) -> None:
        world.run("tracks @r1 @r404 @r2")
        again = world.run("tracks @r1 @r404 @r2")
        assert again.exit_code == 1
        assert world.sent == []
        assert again.stderr == (
            "resume: all 3 inputs done, 1 of them failed; nothing left to run\n"
        )
        kept = [line for line in world.lines if line["kind"] != "error"]
        world.file.write_text("".join(json.dumps(line) + "\n" for line in kept))
        retried = world.run("tracks @r1 @r404 @r2", "--progress")
        assert "progress 2/3 @r404: error (not_found)\n" in retried.stderr
        assert world.sent == ["/releases/404"]
        assert _shape(_records(retried)) == [("error", 2, "@r404")]

    def test_progress_counts_the_whole_run(self, world: World) -> None:
        world.run("tracks @r1 @r2 @r3", "--max-requests", "1")
        result = world.run("tracks @r1 @r2 @r3", "--progress")
        progress = [ln for ln in result.stderr.splitlines() if ln.startswith("prog")]
        assert progress == [
            "progress 2/3 @r2: result",
            "progress 3/3 @r3: result",
        ]

    def test_an_interruption_inside_the_first_input_keeps_the_run(
        self, world: World
    ) -> None:
        """Nothing is done, yet requests were sent for this command."""
        world.stop_at = {"/marketplace/stats/1"}
        assert world.run("get stats @r1 @r2").exit_code == 130
        assert [line["kind"] for line in world.lines] == ["run"]
        assert "its input 2 is" in json_error(world.run("get stats @r1 @r3"))["message"]
        assert _shape(_records(world.run("get stats @r1 @r2"))) == [
            ("result", 1, "@r1"),
            ("result", 2, "@r2"),
        ]


class TestBudgetStops:
    def test_a_stop_inside_a_result_restarts_it(self, world: World) -> None:
        """`get stats` sends two requests a ref: the third send is the first
        half of the second ref. The cap may change between runs."""
        argv = "--fresh get stats @r1 @r2 @r3"
        stopped = world.run(argv, "--max-requests", "3")
        assert stopped.exit_code == 0
        assert _records(stopped)[1:] == [
            {
                "kind": "incomplete",
                "position": 2,
                "ref": "@r2",
                "stop_reason": "max_requests",
            }
        ]
        assert _shape(world.lines[1:]) == _shape(_records(stopped))
        resumed = world.run(argv, "--max-requests", "4")
        assert resumed.exit_code == 0
        assert world.sent == [
            "/releases/2",
            "/marketplace/stats/2",
            "/releases/3",
            "/marketplace/stats/3",
        ]
        assert _shape(_records(resumed)) == [("result", 2, "@r2"), ("result", 3, "@r3")]
        assert [r["position"] for r in world.final()] == [1, 2, 3]

    def test_a_partial_listing_starts_over(self, world: World) -> None:
        argv = "get releases @a1 --role Main"
        partial = world.run(argv, "--max-requests", "2")
        (record,) = _records(partial)
        assert record["kind"] == "incomplete"
        assert len(record["result"]["results"]) == 2
        resumed = world.run(argv)
        (record,) = _records(resumed)
        assert record["kind"] == "result"
        titles = [row["title"] for row in record["result"]["results"]]
        assert titles == ["Row50", "Row150", "Row250"]
        assert len(world.sent) == 1  # the pages before the stop are cached


class TestOtherRuns:
    """A file of another command is refused before anything is sent."""

    @pytest.mark.parametrize(
        ("argv", "difference"),
        [
            ("get stats @r1 @r2 @r3", "it runs 'get releases', not 'get stats'"),
            ("get releases @a1 @a3 @a2 --limit 7", "its input 2 is @a2, not @a3"),
            ("get releases @a1 @a2 --limit 7", "it has 3 inputs, not 2"),
            ("get releases @a1 @a2 @a3 @a4 --limit 7", "it has 3 inputs, not 4"),
            ("get releases @a1 @a2 @a3", "its options differ (--limit)"),
            ("get releases @a1 @a2 @a3 --limit 8", "its options differ (--limit)"),
            (
                "--fresh get releases @a1 @a2 @a3 --sort year --limit 7",
                "its options differ (--fresh, --sort)",
            ),
            ("get releases @a1 @a2 @a3 --full --limit 7", "options differ (--full)"),
        ],
    )
    def test_refused(self, world: World, argv: str, difference: str) -> None:
        # One input is done: the others must match too.
        world.run("get releases @a1 @a2 @a3 --limit 7", "--max-requests", "1")
        saved = world.file.read_bytes()
        result = world.run(argv)
        error = json_error(result)
        assert error["code"] == "invalid_argument"
        assert difference in error["message"]
        assert world.sent == []
        assert world.file.read_bytes() == saved

    def test_what_does_not_change_a_result_may_differ(self, world: World) -> None:
        world.run("get releases @a1 @a2 --limit 5", "--max-requests", "1")
        # 5 is the default --limit.
        flags = "--wait --debug --budget-json --color never"
        result = world.run(f"{flags} get releases @a1 @a2", "--progress")
        assert result.exit_code == 0, result.output
        assert _shape(_records(result)) == [("result", 2, "@a2")]

    def test_a_currency_in_another_case_is_the_same(self, world: World) -> None:
        world.run("get stats @r1 --currency eur")
        assert world.lines[0]["options"] == {"--currency": "EUR"}
        assert world.run("get stats @r1 --currency EUR").exit_code == 0


def _open_with(monkeypatch: pytest.MonkeyPatch, method: str, after: int) -> None:
    """The run file on a full disk: `method` fails past its first `after`
    calls."""
    real = os.fdopen

    class Full:
        def __init__(self, file: Any) -> None:
            self._file = file
            self._calls = 0

        def __iter__(self) -> Iterator[bytes]:
            return iter(self._file)

        def __getattr__(self, name: str) -> Any:
            if name == method:
                self._calls += 1
                if self._calls > after:
                    raise OSError(errno.ENOSPC, "No space left on device")
            return getattr(self._file, name)

    monkeypatch.setattr(os, "fdopen", lambda *args: Full(real(*args)))


class TestDamage:
    def test_a_last_line_cut_short_runs_again(self, world: World) -> None:
        """What a kill or a full disk leaves: the start of a record."""
        world.run("tracks @r1 @r2 @r3")
        whole = world.file.read_bytes()
        for cut in (1, 30):
            world.file.write_bytes(whole[:-cut])
            world.empty_cache()
            result = world.run("tracks @r1 @r2 @r3")
            assert result.exit_code == 0
            assert world.sent == ["/releases/3"]
            assert result.stderr.startswith(
                "resume: the last line was cut short, so its input runs again\n"
                "resume: 2 of 3 inputs done; continuing at input 3, @r3\n"
            )
            assert world.file.read_bytes() == whole

    @pytest.mark.parametrize(
        "line",
        [
            "",
            '{"kind":"resu',
            "[1]",
            '{"kind":"result","position":2,"ref":"@r2"}',
            '{"kind":"result","position":2,"ref":"@r9","result":{}}',
            '{"kind":"result","position":4,"ref":"@r2","result":{}}',
            '{"kind":"result","position":0,"ref":"@r3","result":{}}',
            '{"kind":"result","position":true,"ref":"@r1","result":{}}',
            '{"kind":"result","position":1,"ref":"@r1","result":{}}',
            '{"kind":"error","position":2,"ref":"@r2","error":"no"}',
            '{"kind":"error","position":2,"ref":"@r2","error":{"code":"x"}}',
            '{"kind":"result","position":2,"ref":"@r2","result":{},"stop_reason":"x"}',
            '{"kind":["result"],"position":2,"ref":"@r2","result":{}}',
            '{"kind":"incomplete","position":2,"ref":"@r2","stop_reason":1}',
            '{"kind":"incomplete","position":2,"ref":"@r2"}',
            '{"kind":"run","position":2,"ref":"@r2"}',
            # Python keeps the last value of a key given twice.
            '{"kind":"incomplete","kind":"result","position":2,"ref":"@r2","result":{}}',
            '{"kind":"result","position":3,"position":2,"ref":"@r2","result":{}}',
            '{"kind":"result","position":2,"ref":"@r2","result":{},"\\u006bind":"result"}',
            '{"kind":"result","position":2,"ref":"@r2","result":{"a":[{"b":1,"b":1}]}}',
            '{"kind":"result","position":2,"ref":"@r2","result":{"a":NaN}}',
            '{"kind":"result","position":2,"ref":"@r2","result":{"a":[Infinity]}}',
            '{"kind":"result","position":2,"ref":"@r2","result":{"a":{"b":-Infinity}}}',
            "[" * 100_000,
            "\udcff",
        ],
    )
    def test_a_bad_line_is_refused_by_number(self, world: World, line: str) -> None:
        """Input 3 is neither done nor cached: accepting the line sends."""
        world.run("tracks @r1 @r2 @r3")
        kept = world.file.read_bytes().splitlines()[:3]
        kept[2] = line.encode("utf-8", "surrogateescape")
        world.file.write_bytes(b"\n".join(kept) + b"\n")
        saved = world.file.read_bytes()
        world.empty_cache()
        error = json_error(world.run("tracks @r1 @r2 @r3"))
        assert error["code"] == "invalid_argument"
        assert "line 3 " in error["message"]
        assert world.sent == []
        assert world.file.read_bytes() == saved

    @pytest.mark.parametrize(
        "content",
        [
            "my notes",
            "my notes\n",
            "\n",
            '{"kind":"result","position":1,"ref":"@r1","result":{}}\n',
            '{"kind":"run","version":2,"noun":"tracklist","refs":[],"options":{}}\n',
            '{"kind":"run","version":true,"noun":"","refs":["@r1"],"options":{}}\n',
            '{"kind":"run","version":1,"noun":"tracklist","refs":"@r1","options":{}}\n',
            '{"kind":"run","version":1,"noun":"tracklist","refs":["@r1"]}\n',
            '{"kind":"run","version":1,"noun":"","refs":["@r1"],"options":{},"x":1}\n',
            (
                '{"kind":"run","version":1,"noun":"tracklist",'
                '"refs":["@r2"],"refs":["@r1"],"options":{}}\n'
            ),
            (
                '{"kind":"run","version":1,"noun":"tracklist","refs":["@r1"],'
                '"options":{"--full":false,"--full":true}}\n'
            ),
            (
                '{"kind":"run","version":1,"noun":"tracklist","refs":["@r1"],'
                '"options":{"--limit":NaN}}\n'
            ),
            '{"kind":"run","version":1,"noun":"tracklist","refs":["@r1"],"opt',
        ],
    )
    def test_a_file_that_is_no_run_is_left_alone(
        self, world: World, content: str
    ) -> None:
        world.file.write_text(content)
        error = json_error(world.run("tracks @r1"))
        assert error["code"] == "invalid_argument"
        assert "is not a run --resume can continue" in error["message"]
        assert world.sent == []
        assert world.file.read_text() == content

    def test_what_only_looks_damaged_is_accepted(self, world: World) -> None:
        """A constant's name in a string, a key in two objects of a line, a
        ref at two positions."""
        world.run("tracks @r1 @r1 @r2")
        header = world.file.read_bytes().splitlines(keepends=True)[0]
        result = '{"title":"NaN","a":[{"b":"Infinity"},{"b":"-Infinity"}]}'
        done = "".join(
            f'{{"kind":"result","position":{n},"ref":"@r1","result":{result}}}\n'
            for n in (1, 2)
        )
        saved = header + done.encode()
        world.file.write_bytes(saved)
        world.empty_cache()
        resumed = world.run("tracks @r1 @r1 @r2")
        assert resumed.exit_code == 0
        assert _shape(_records(resumed)) == [("result", 3, "@r2")]
        assert world.sent == ["/releases/2"]
        assert world.file.read_bytes() == saved + resumed.stdout.encode()

    def test_an_empty_file_starts_a_run(self, world: World) -> None:
        world.file.touch()
        assert world.run("tracks @r1").exit_code == 0
        assert _shape(world.lines[1:]) == [("result", 1, "@r1")]

    def test_a_file_that_cannot_be_opened(self, world: World) -> None:
        world.file = world.file.parent / "missing" / "run.jsonl"
        error = json_error(world.run("tracks @r1"))
        assert "--resume cannot use " in error["message"]
        assert os.strerror(errno.ENOENT) in error["message"]
        world.file = world.file.parent.parent
        assert "not a regular file" in json_error(world.run("tracks @r1"))["message"]
        assert world.sent == []

    def test_a_write_that_fails_ends_the_command(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A record the file could not keep is not printed as done either."""
        _open_with(monkeypatch, "write", after=1)
        result = world.run("tracks @r1 @r2")
        assert "No space left on device" in json_error(result)["message"]
        assert world.sent == ["/releases/1"]

    def test_a_cut_line_that_cannot_be_dropped(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world.run("tracks @r1")
        world.file.write_bytes(world.file.read_bytes()[:-1])
        saved = world.file.read_bytes()
        _open_with(monkeypatch, "truncate", after=0)
        result = world.run("tracks @r1")
        assert "No space left on device" in json_error(result)["message"]
        assert world.sent == []
        assert world.file.read_bytes() == saved

    def test_a_failed_close_is_reported(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Where a network file system says that a write did not last."""
        _open_with(monkeypatch, "close", after=0)
        result = world.run("tracks @r1")
        assert result.exit_code == 1
        record, error = _records(result)
        assert record["kind"] == "result"
        assert "No space left on device" in error["error"]["message"]


class TestCredentials:
    def test_an_unsendable_token_is_not_stored(self, world: World) -> None:
        """A token pasted with its line break: the transport refuses the
        header and quotes it whole."""
        world.header = "Discogs token=s3cret-token\n"
        result = world.run("--debug tracks @r1")
        (record,) = _records(result)
        assert record["error"]["message"] == (
            "Connection error: Illegal header value (hidden)"
        )
        assert "[sdk]" in result.stderr
        for text in (result.stdout, result.stderr, world.file.read_text()):
            assert "s3cret" not in text

    def test_a_failed_check_keeps_no_run(self, world: World) -> None:
        """No credentials: nothing ran, so the file still starts any run."""
        result = world.run("get owned @r1")
        assert json_error(result)["code"] == "auth_required"
        assert world.file.read_bytes() == b""
        assert world.run("tracks @r1").exit_code == 0


class TestFlag:
    def test_it_needs_jsonl(self, world: World) -> None:
        argv = ["tracks", "@r1", "--resume", str(world.file)]
        assert "--resume requires --jsonl." in text_error(CliRunner().invoke(cli, argv))
        error = json_error(CliRunner().invoke(cli, [*argv, "--json"]))
        assert error["message"] == "--resume requires --jsonl."
        assert not world.file.exists()

    def test_a_rejected_flag_touches_no_file(self, world: World) -> None:
        assert json_error(world.run("get release @r1 --limit 5"))
        assert json_error(world.run("get lists"))
        assert not world.file.exists()


# The two guides to a saved run: the section that holds the recipe.
_BUNDLED = (
    "src/agent_discogs/skills/core/references/many-refs.md",
    "# Reading Many Refs\n",
)
_PUBLIC = ("docs/json-output.md", "\n## Resuming a run (--resume)\n")


def _recipe(guide: tuple[str, str], start: str) -> list[str]:
    """The lines of a guide's recipe that begin with `start`."""
    path, heading = guide
    text = (REPO_ROOT / path).read_text(encoding="utf-8")
    section = text.split(heading)[1].split("\n## ")[0]
    return re.findall(rf"^ *({re.escape(start)}.*)$", section, re.MULTILINE)


class TestReadingManyRefs:
    """The recipe of core's `references/many-refs.md`, followed as written:
    no result lost, no input passed over."""

    def _args(self, world: World, *refs: str, cap: int = 60) -> list[str]:
        """The recipe's command, its refs, its file and its cap replaced."""
        (command,) = _recipe(_BUNDLED, "agent-discogs ")
        args = [arg for arg in shlex.split(command)[1:] if not arg.startswith("@")]
        at = args.index("stats") + 1
        args[args.index("run.jsonl")] = str(world.file)
        args[args.index("60")] = str(cap)
        return [*args[:at], *refs, *args[at:]]

    def test_one_command_is_enough_under_the_cap(self, world: World) -> None:
        for refs in (["@r1"], ["@r1", "@r2", "@r1"]):
            world.empty_cache()
            world.file.unlink(missing_ok=True)
            first, last = world.follow(self._args(world, *refs))
            assert first.exit_code == last.exit_code == 0
            assert _shape(_records(first)) == [
                ("result", n, ref) for n, ref in enumerate(refs, 1)
            ]
            assert last.stdout == ""
            assert len(world.sent) == 2 * len(set(refs))  # 2 requests a ref
            assert world.final() == _records(first)

    def test_a_usage_error_prints_no_document(self, world: World) -> None:
        result = CliRunner().invoke(cli, [*self._args(world, "@r1"), "--jsn"])
        assert result.exit_code == 2
        assert result.stdout == ""
        assert "--jsn" in result.stderr
        assert not world.file.exists()

    @pytest.mark.parametrize("output", ["--json", "--jsonl"])
    def test_a_flag_error_is_one_envelope_for_every_input(
        self, world: World, output: str
    ) -> None:
        argv = ["get", "stats", "@r1", "@r2", output, "--limit", "5"]
        result = CliRunner().invoke(cli, argv)
        assert json_error(result)["code"] == "invalid_argument"
        assert json.loads(result.stdout).keys() == {"error"}
        assert world.sent == []

    def test_the_shapes_of_json(self, world: World) -> None:
        """One document for one ref; a list by position for several."""
        run = CliRunner().invoke
        assert json.loads(run(cli, ["get", "stats", "@r1", "--json"]).stdout)["ref"]
        argv = ["get", "stats", "@r1", "@r404", "@r2", "@r3", "--json"]
        items = json.loads(run(cli, [*argv, "--max-requests", "2"]).stdout)
        assert items[0]["ref"] == "@r1"
        assert items[1].keys() == {"ref", "error"}
        assert items[2] == {
            "position": 3,
            "ref": "@r2",
            "stop_reason": "max_requests",
        }
        assert len(items) == 3
        # @r1 from the cache, @r404, the first half of @r2.
        assert world.sent[2:] == ["/releases/404", "/releases/2"]

    def test_a_failure_a_stop_and_an_interruption(self, world: World) -> None:
        """A cap of 3 stops inside the second ref; Ctrl-C comes in the fifth;
        the third does not exist and the first comes back as the fourth."""
        refs = ("@r1", "@r2", "@r404", "@r1", "@r3", "@r4")
        whole = _records(CliRunner().invoke(cli, self._args(world, *refs)))
        world.file.unlink()
        world.empty_cache()
        world.stop_at = {"/marketplace/stats/3"}
        results = world.follow(self._args(world, *refs, cap=3))
        printed = [_shape(_records(r)) for r in results]
        assert printed[0] == [("result", 1, "@r1"), ("incomplete", 2, "@r2")]
        assert 130 in [r.exit_code for r in results]
        assert world.final() == whole
        finals = [r for shapes in printed for r in shapes if r[0] != "incomplete"]
        assert finals == _shape(whole)  # each input answered once, in order

    def test_a_rejected_command_is_fixed_before_the_run_goes_on(
        self, world: World
    ) -> None:
        """It fails the same way each time, and costs the run nothing."""
        args = self._args(world, "@r1", "@r2")
        CliRunner().invoke(cli, [*args, "--max-requests", "2"])
        saved = world.file.read_bytes()
        world.api.sends.clear()
        for _ in range(2):
            rejected = CliRunner().invoke(cli, [*args, "--limit", "5"])
            assert json_error(rejected)["code"] == "invalid_argument"
            assert world.file.read_bytes() == saved
        assert world.sent == []
        world.follow(args)
        assert [r["kind"] for r in world.final()] == ["result", "result"]

    def test_a_cap_too_small_for_one_input(self, world: World) -> None:
        """`get stats` sends two requests: under a cap of 1, the cache lets
        the second command finish the input. Under `--fresh` nothing does
        but a higher cap."""
        stopped = [("incomplete", 1, "@r1")]
        first, second = (
            world.run("get stats @r1", "--max-requests", "1") for _ in range(2)
        )
        assert _shape(_records(first)) == stopped
        assert _shape(_records(second)) == [("result", 1, "@r1")]

        world.file.unlink()
        for _ in range(3):
            fresh = world.run("--fresh get stats @r1", "--max-requests", "1")
            assert _shape(_records(fresh)) == stopped
        raised = world.run("--fresh get stats @r1", "--max-requests", "2")
        assert _shape(_records(raised)) == [("result", 1, "@r1")]


def _throttled() -> httpx2.Response:
    return httpx2.Response(
        429, json={"message": "Too many requests."}, headers={"Retry-After": "0"}
    )


def test_unexpected_retry_command_never_runs_the_cli(
    world: World, tmp_path: Path, cli_marker: Path
) -> None:
    (command,) = _recipe(_PUBLIC, "copy=")
    path = tmp_path / "guide.md"
    path.write_text(f"# Retry\n{command}; agent-discogs get collection\n", "utf-8")
    with pytest.raises(ValueError, match="Unexpected shell example"):
        TestRetryCopy()._copy(world, (str(path), "# Retry\n"))
    assert not cli_marker.exists()


@pytest.mark.parametrize("guide", [_BUNDLED, _PUBLIC], ids=["bundled", "public"])
class TestRetryCopy:
    """The retry both guides describe: their shell command, run as written,
    makes the copy, and their `agent-discogs` command resumes it."""

    _REFS = ("@r1", "@r2", "@r404", "@r2", "@r3", "@r4", "@r5", "@r6", "@r1")

    def _copy(self, world: World, guide: tuple[str, str]) -> Path:
        """The file the guide's copy command names, run in the directory of
        the run under a umask that lets everyone read new files."""
        (command,) = _recipe(guide, "copy=")
        name = run_doc_filter(
            world.file.parent,
            command,
            "copy=$(mktemp retry.XXXXXX) && jq -rR '' run.jsonl "
            '> "$copy" && echo "$copy"',
        )
        return world.file.with_name(name.strip())

    def _args(self, guide: tuple[str, str], file: Path) -> list[str]:
        """The guide's last command, on this run's refs and `file`."""
        command = _recipe(guide, "agent-discogs ")[-1]
        args = [arg for arg in shlex.split(command)[1:] if not arg.startswith("@")]
        args[args.index("--resume") + 1] = str(file)
        at = args.index("stats") + 1
        return [*args[:at], *self._REFS, *args[at:]]

    def _failed_run(self, world: World, guide: tuple[str, str]) -> bytes:
        """A finished run with four failures worth a retry (positions 2, 6,
        7 and 8) and two that are not (3 and 5). A 429 is worth one only
        with credentials."""
        world.sign_in()
        world.failing = {
            "/releases/2": _throttled(),
            "/releases/3": httpx2.ProxyError("407 Proxy Authentication Required"),
            "/releases/4": httpx2.ConnectError("Connection refused"),
            "/releases/5": httpx2.Response(503, text="down"),
            "/releases/6": httpx2.Response(200, text="<html>"),
        }
        world.follow(self._args(guide, world.file))
        kinds = "result error error result error error error error result"
        assert [r["kind"] for r in world.final()] == kinds.split()
        return world.file.read_bytes()

    def test_only_the_eligible_positions_run_again(
        self, world: World, guide: tuple[str, str]
    ) -> None:
        saved = self._failed_run(world, guide)
        copy = self._copy(world, guide)
        assert stat.S_IMODE(copy.stat().st_mode) == 0o600
        copied = copy.read_bytes().splitlines()
        assert copied == [
            line
            for line in saved.splitlines()
            if json.loads(line).get("position") not in (2, 6, 7, 8)
        ]
        world.api.sends.clear()
        first, _ = world.follow(self._args(guide, copy))
        assert _shape(_records(first)) == [
            ("result", 2, "@r2"),
            ("result", 6, "@r4"),
            ("result", 7, "@r5"),
            ("result", 8, "@r6"),
        ]
        # The other @r2 left its responses in the cache.
        assert "/releases/2" not in world.sent
        assert world.file.read_bytes() == saved
        assert copy.read_bytes().splitlines()[: len(copied)] == copied

    def test_records_without_retry_advice_go_by_code_status_and_hint(
        self, world: World, guide: tuple[str, str]
    ) -> None:
        """A version before 0.8.0 wrote no `retryable`; the copy leaves out
        the same failures, and the CLI resumes it."""
        saved = self._failed_run(world, guide)
        with_advice = self._copy(world, guide).read_bytes().splitlines()
        lines = [json.loads(line) for line in saved.splitlines()]
        advice = [line["error"].pop("retryable") for line in lines if "error" in line]
        assert advice == [True, False, False, True, True, True]
        world.file.write_text("".join(json.dumps(line) + "\n" for line in lines))
        copy = self._copy(world, guide)
        kept = [json.loads(line) for line in copy.read_bytes().splitlines()]
        assert [line.get("position") for line in kept] == [
            json.loads(line).get("position") for line in with_advice
        ]
        resumed, _ = world.follow(self._args(guide, copy))
        assert [r["position"] for r in _records(resumed)] == [2, 6, 7, 8]

    @pytest.mark.parametrize("retryable", [True, False])
    def test_retry_advice_wins_over_the_code(
        self, world: World, guide: tuple[str, str], retryable: bool
    ) -> None:
        code = "unexpected" if retryable else "bad_response"
        error = {"code": code, "message": "m", "hint": "h", "retryable": retryable}
        line = json.dumps({"kind": "error", "position": 1, "error": error}) + "\n"
        world.file.write_text(line)
        copy = self._copy(world, guide)
        assert copy.read_text() == ("" if retryable else line)

    def test_an_input_that_fails_again_is_finished(
        self, world: World, guide: tuple[str, str]
    ) -> None:
        self._failed_run(world, guide)
        copy = self._copy(world, guide)
        world.failing = {"/releases/4": _throttled()}
        first, last = world.follow(self._args(guide, copy))
        assert ("error", 6, "@r4") in _shape(_records(first))
        assert last.stdout == ""

    def test_a_copy_overwrites_nothing(
        self, world: World, guide: tuple[str, str]
    ) -> None:
        self._failed_run(world, guide)
        first = self._copy(world, guide)
        first.write_text("mine")
        assert self._copy(world, guide) != first
        assert first.read_text() == "mine"

    def test_a_429_without_credentials_stays_done(
        self, world: World, guide: tuple[str, str]
    ) -> None:
        world.failing = {"/releases/1": _throttled()}
        world.run("get stats @r1")
        copy = self._copy(world, guide)
        assert copy.read_bytes() == world.file.read_bytes()

    def test_a_line_jq_cannot_parse_is_kept(
        self, world: World, guide: tuple[str, str]
    ) -> None:
        """A lone surrogate, which the CLI writes as its escape: jq rejects
        it, and the success around it must not be lost."""
        world.run("get stats @r1")
        with world.file.open("a") as file:
            file.write('{"kind":"result","result":{"title":"\\ud800"}}\n')
        copy = self._copy(world, guide)
        assert copy.read_bytes() == world.file.read_bytes()


def test_both_guides_make_the_same_copy_and_resume_it() -> None:
    assert _recipe(_BUNDLED, "copy=") == _recipe(_PUBLIC, "copy=")
    # The bundled guide repeats its one command, naming the copy in words.
    assert _recipe(_PUBLIC, "agent-discogs ")[-1].endswith(' --resume "$copy"')
