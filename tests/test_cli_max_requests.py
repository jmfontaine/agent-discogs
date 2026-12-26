"""`--max-requests` as one hard budget for a whole `get`, `tracks` or `price`
command, however many refs it takes: what it counts, where it stops, and how
text, `--json` and `--jsonl` name the first unfinished input. The caps of the
nouns that take no ref, and what a capped scan returns, are in
test_cli_paging.py and the noun's own module."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner, Result

from agent_discogs.cli import cli
from tests.conftest import (
    _Account,
    _AccountHarness,
    _continuation,
    _FakeAPI,
    json_error,
    text_error,
)


def _listing(key: str, params: dict[str, str]) -> object:
    """300 rows; one row in each 100 is by role Main, from 1999, official."""
    page, per = int(params["page"]), int(params["per_page"])
    rows = [
        {
            "id": 1000 + n,
            "title": f"Row{n}",
            "type": "release",
            "role": "Main" if n % 100 == 50 else "Remix",
            "year": 1999 if n % 100 == 50 else 2000,
            "format": "LP" if n % 100 == 50 else "LP, Unofficial Release",
        }
        for n in range((page - 1) * per, min(page * per, 300))
    ]
    if key == "versions":
        rows = [{k: v for k, v in row.items() if k != "year"} for row in rows]
    pages = {"page": page, "pages": -(-300 // per), "items": 300, "per_page": per}
    return {"pagination": pages, key: rows}


def _discogs(path: str, params: dict[str, str]) -> object:
    """Release N is `RN` of master 1, with a price; release 404 does not
    exist and the connection fails on release 500."""
    kind, _, raw = path.rpartition("/")
    if raw in ("releases", "versions"):
        return _listing(raw, params)
    if raw == "404":
        return httpx2.Response(404, json={"message": "Not found."})
    if raw == "500":
        raise httpx2.ConnectError("refused")
    n = int(raw)
    if kind == "/marketplace/stats":
        return {
            "num_for_sale": n,
            "lowest_price": {"currency": "USD", "value": 5.0},
            "blocked_from_sale": False,
        }
    if kind == "/marketplace/price_suggestions":
        return {"Mint (M)": {"currency": "USD", "value": float(n)}}
    return {"id": n, "title": f"R{n}", "name": f"N{n}", "master_id": 1}


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> _FakeAPI:
    return _FakeAPI(monkeypatch, _discogs)


def _run(argv: str, *more: str) -> Result:
    return CliRunner().invoke(cli, [*argv.split(), *more])


def _sends(api: _FakeAPI, result: Result) -> int:
    """What the footer of `result` counts, checked against the transport,
    then forgotten."""
    sent = len(api.sends)
    api.sends.clear()
    counted = re.search(r"api: (\d+) request", result.stderr)
    assert counted
    assert int(counted[1]) == sent
    return sent


def _stop(position: int, ref: str) -> dict[str, Any]:
    return {"position": position, "ref": ref, "stop_reason": "max_requests"}


class TestStatsPairs:
    """`get stats` sends two requests a ref: the release, then its stats."""

    def test_a_cold_pair_stops_inside_the_second(
        self, monkeypatch: pytest.MonkeyPatch, api: _FakeAPI
    ) -> None:
        whole = json.loads(_run("get stats @r1 --json").stdout)
        for path in ("--json", "--jsonl", None):
            api = _FakeAPI(monkeypatch, _discogs)
            more = () if path is None else (path,)
            result = _run("get stats @r1 @r2 --max-requests 3", *more)
            assert result.exit_code == 0, result.output
            assert [p for p, _ in api.sends] == [
                "/releases/1",
                "/marketplace/stats/1",
                "/releases/2",
            ]
            assert _sends(api, result) == 3
            if path == "--json":
                assert json.loads(result.stdout) == [whole, _stop(2, "@r2")]
            elif path == "--jsonl":
                assert [json.loads(line) for line in result.stdout.splitlines()] == [
                    {"kind": "result", "position": 1, "ref": "@r1", "result": whole},
                    {"kind": "incomplete", **_stop(2, "@r2")},
                ]
            else:
                blocks = result.stdout.rstrip("\n").split("\n\n")
                assert blocks[0] == _run("get stats @r1").stdout.rstrip("\n")
                assert blocks[1:] == [
                    (
                        "Stopped at --max-requests 3: input 2 of 2, @r2, is "
                        "unfinished. Run the command again with the inputs from "
                        "that one on."
                    )
                ]

    def test_the_last_allowed_send_is_no_stop(self, api: _FakeAPI) -> None:
        capped = _run("get stats @r1 @r2 --max-requests 4 --json")
        assert _sends(api, capped) == 4
        assert capped.exit_code == 0
        assert capped.stdout == _run("get stats @r1 @r2 --json").stdout
        api.sends.clear()
        text = _run("--fresh get stats @r1 @r2 --max-requests 4")
        assert _sends(api, text) == 4
        assert "Stopped" not in text.stdout

    def test_cache_hits_cost_nothing(self, api: _FakeAPI) -> None:
        _run("get stats @r1")
        api.sends.clear()
        result = _run("get stats @r1 @r2 @r1 --max-requests 2 --json")
        assert result.exit_code == 0
        assert _sends(api, result) == 2
        assert [d["ref"] for d in json.loads(result.stdout)] == ["@r1", "@r2", "@r1"]
        assert "stop_reason" not in result.stdout

    def test_a_repeated_ref_is_named_by_its_position(self, api: _FakeAPI) -> None:
        """Under --fresh nothing is cached, so the repeat costs as much."""
        result = _run("--fresh get stats @r1 @r1 --max-requests 3 --json")
        assert _sends(api, result) == 3
        assert json.loads(result.stdout)[1] == _stop(2, "@r1")

    def test_one_ref_under_a_cap_of_one(self, api: _FakeAPI) -> None:
        result = _run("get stats @r1 --max-requests 1 --json")
        assert result.exit_code == 0
        assert _sends(api, result) == 1
        assert json.loads(result.stdout) == _stop(1, "@r1")
        # The release is cached now, so the same command reads on.
        result = _run("get stats @r1 --max-requests 1 --json")
        assert _sends(api, result) == 1
        assert json.loads(result.stdout)["market"]["for_sale"] == 1

    def test_the_text_of_one_unfinished_ref(self, api: _FakeAPI) -> None:
        result = _run("get stats @r1 --max-requests 1")
        assert result.exit_code == 0
        assert result.stdout == (
            "Stopped at --max-requests 1: input 1 of 1, @r1, is unfinished. "
            "Run the command again: the responses already read are cached.\n"
        )
        result = _run("--fresh get stats @r1 --max-requests 1")
        assert result.stdout == (
            "Stopped at --max-requests 1: input 1 of 1, @r1, is unfinished. "
            "--fresh sends every request again, so raise --max-requests.\n"
        )
        assert api.sends


class TestWhatCounts:
    def test_a_failed_send_counts_and_fails_the_command(self, api: _FakeAPI) -> None:
        result = _run("get stats @r500 @r2 @r3 --max-requests 2 --json")
        assert result.exit_code == 1
        assert [p for p, _ in api.sends] == ["/releases/500", "/releases/2"]
        assert _sends(api, result) == 2
        documents = json.loads(result.stdout)
        assert documents[0]["error"]["code"] == "connection_error"
        assert documents[1:] == [_stop(2, "@r2")]

    def test_a_failure_on_the_last_send_leaves_the_stop_to_the_next_ref(
        self, api: _FakeAPI
    ) -> None:
        result = _run("get stats @r404 --max-requests 1 --json")
        assert json_error(result)["code"] == "not_found"
        api.sends.clear()
        result = _run("get stats @r404 @r2 --max-requests 1")
        assert result.exit_code == 1
        assert [p for p, _ in api.sends] == ["/releases/404"]
        assert "✗" in result.stdout.split("\n\n")[0]
        assert "input 2 of 2, @r2, is unfinished" in result.stdout

    @pytest.mark.parametrize("output", ["", "--json", "--jsonl"])
    def test_a_cached_input_after_the_stop_is_not_read(
        self, api: _FakeAPI, output: str
    ) -> None:
        _run("get release @r3")
        api.sends.clear()
        argv = f"--budget-json get release @r1 @r2 @r3 --max-requests 1 {output}"
        result = _run(argv)
        budget = json.loads(result.stderr.splitlines()[-1].removeprefix("api-budget: "))
        assert budget["cache_hits"] == 0
        assert _sends(api, result) == 1
        assert "R1" in result.stdout
        assert "@r2" in result.stdout
        assert "R3" not in result.stdout
        assert "@r3" not in result.stdout

    def test_a_cached_input_before_the_stop_is_read(self, api: _FakeAPI) -> None:
        """The cap is spent once @r1 is read, but @r3 needs none of it."""
        _run("get release @r3")
        api.sends.clear()
        result = _run("get release @r1 @r3 @r2 --max-requests 1 --json")
        documents = json.loads(result.stdout)
        assert [d.get("title") for d in documents] == ["R1", "R3", None]
        assert documents[2] == _stop(3, "@r2")

    def test_an_invalid_ref_is_its_own_error(self, api: _FakeAPI) -> None:
        result = _run("get release @r1 @m1 @r2 --max-requests 1 --json")
        assert result.exit_code == 1
        documents = json.loads(result.stdout)
        assert documents[1]["error"]["code"] == "invalid_argument"
        assert documents[2] == _stop(3, "@r2")
        assert len(api.sends) == 1

    def test_every_ref_noun_takes_it(self, api: _FakeAPI) -> None:
        argvs = [f"get {n} @r7" for n in ("credits", "identifiers", "release")]
        argvs += ["get tracklist @r7", "get artist @a7", "get label @l7"]
        argvs += ["get master @m7", "get list 7"]
        for argv in argvs:
            api.sends.clear()
            capped = _run(f"--fresh {argv} --max-requests 1 --json")
            assert capped.exit_code == 0, (argv, capped.output)
            assert _sends(api, capped) == 1
            assert capped.stdout == _run(f"--fresh {argv} --json").stdout

    def test_the_master_year_lookup_counts(self, api: _FakeAPI) -> None:
        result = _run("get release @r1 --master-year --max-requests 1 --json")
        assert _sends(api, result) == 1
        assert json.loads(result.stdout) == _stop(1, "@r1")

    @pytest.mark.parametrize("output", ["--json", ""])
    def test_the_shortcuts(self, monkeypatch: pytest.MonkeyPatch, output: str) -> None:
        """`tracks` sends 1 request a ref, `price` 3 (2 with --full)."""
        for shortcut, cap in (("tracks", 1), ("price", 5)):
            api = _FakeAPI(monkeypatch, _discogs)
            capped = _run(f"{shortcut} @r1 @r2 --max-requests {cap} {output}")
            assert capped.exit_code == 0
            assert _sends(api, capped) == cap
            noun = {"tracks": "tracklist"}.get(shortcut, shortcut)
            api = _FakeAPI(monkeypatch, _discogs)
            long = _run(f"get {noun} @r1 @r2 --max-requests {cap} {output}")
            assert long.stdout == capped.stdout
            if output:
                assert json.loads(capped.stdout)[1] == _stop(2, "@r2")
            else:
                assert "input 2 of 2, @r2, is unfinished" in capped.stdout


class TestListings:
    def test_a_partial_scan_keeps_its_rows_and_its_continuation(
        self, api: _FakeAPI
    ) -> None:
        argv = "get releases @a1 @a2 @a3 --role Main --max-requests 5"
        result = _run(argv, "--json")
        assert result.exit_code == 0
        assert _sends(api, result) == 5
        first, second = json.loads(result.stdout)
        assert first["pagination"]["capped"] is False
        assert {k: second[k] for k in ("position", "ref", "stop_reason")} == _stop(
            2, "@a2"
        )
        assert [row["title"] for row in second["results"]] == ["Row50", "Row150"]
        assert second["pagination"]["stop_reason"] == "max_requests"
        assert second["pagination"]["next_cursor"] == "2:200"

    def test_the_text_of_a_partial_scan(self, api: _FakeAPI) -> None:
        result = _run("get releases @a1 @a2 --role Main --max-requests 6")
        assert _sends(api, result) == 6
        assert "scan stopped at --max-requests 6" in result.stdout
        assert result.stdout.endswith(
            "\n\nStopped at --max-requests 6: input 2 of 2, @a2, is unfinished. "
            "Run the command again with the inputs from that one on.\n"
        )
        resumed = _run(" ".join(_continuation(result)))
        assert "@a2" in resumed.stdout
        assert re.findall(r"Row\d+", resumed.stdout) == ["Row150", "Row250"]

    def test_a_header_reached_by_an_earlier_ref_advises_no_higher_cap(
        self, api: _FakeAPI
    ) -> None:
        """@a1 and the header of @a2 spend the cap: alone, @a2 fits in it, so
        even under --fresh its continuation keeps the cap."""
        argv = "get releases @a1 @a2 --role Main --max-requests 5"
        result = _run(f"--fresh {argv}")
        assert _sends(api, result) == 5
        assert "ran out before the scan started)" in result.stdout
        resumed = _run(" ".join(_continuation(result)))
        assert _sends(api, resumed) == 4
        assert re.findall(r"Row\d+", resumed.stdout) == ["Row50", "Row150", "Row250"]

    def test_a_header_that_spends_the_cap_leaves_cached_pages(
        self, api: _FakeAPI
    ) -> None:
        _run("get releases @a1 --role Main --json")
        api.sends.clear()
        result = _run("get releases @a1 --role Main --max-requests 1")
        assert _sends(api, result) == 1
        assert re.findall(r"Row\d+", result.stdout) == ["Row50", "Row150", "Row250"]
        assert "Stopped" not in result.stdout

    def test_a_scan_of_cached_pages_needs_no_budget(self, api: _FakeAPI) -> None:
        """The first ref spends the cap; the second's scan is all cached."""
        whole = _run("get releases @a2 --role Main --json").stdout
        api.sends.clear()
        argv = "get releases @a1 @a2 --role Main --max-requests 3 --json"
        result = _run(argv)
        assert _sends(api, result) == 3
        assert json.loads(result.stdout)[1] == json.loads(whole)
        assert "stop_reason" not in result.stdout

    @pytest.mark.parametrize(
        ("argv", "header"),
        [
            ("get releases @a1", "/artists/1"),
            ("get releases @l1", "/labels/1"),
            ("get versions @m1", "/masters/1"),
            ("get versions @m1 --release-type unofficial", "/masters/1"),
        ],
    )
    def test_a_server_side_page_and_its_header_are_capped(
        self, api: _FakeAPI, argv: str, header: str
    ) -> None:
        listing = header + ("/versions" if "versions" in argv else "/releases")
        page = _run(f"{argv} --max-requests 1 --json")
        assert [p for p, _ in api.sends] == [listing]
        assert _sends(api, page) == 1
        assert "stop_reason" not in page.stdout

        text = _run(f"--fresh {argv} --max-requests 1")
        assert text.exit_code == 0
        assert [p for p, _ in api.sends] == [header]
        assert _sends(api, text) == 1
        assert text.stdout.startswith("Stopped at --max-requests 1: input 1 of 1")

        text = _run(f"--fresh {argv} --max-requests 2")
        assert _sends(api, text) == 2
        assert "Stopped" not in text.stdout
        assert "--max-requests 2" in " ".join(_continuation(text))

    def test_a_second_server_side_page_is_refused(self, api: _FakeAPI) -> None:
        result = _run("get releases @a1 @a2 --max-requests 1 --json")
        assert _sends(api, result) == 1
        first, second = json.loads(result.stdout)
        assert len(first["results"]) == 5
        assert second == _stop(2, "@a2")

    def test_the_market_lookups_of_a_later_master(self, api: _FakeAPI) -> None:
        argv = "--fresh get versions @m1 @m2 @m3 --market --limit 2 --max-requests 5"
        result = _run(argv, "--json")
        assert result.exit_code == 0
        assert _sends(api, result) == 5
        first, second = json.loads(result.stdout)
        assert first["market_read"]["complete"] is True
        assert second["market_read"] == {
            "complete": False,
            "rows_read": 1,
            "rows": 2,
            "stop_reason": "max_requests",
        }
        assert second["position"] == 2
        records = [json.loads(r) for r in _run(argv, "--jsonl").stdout.splitlines()]
        assert [r["kind"] for r in records] == ["result", "incomplete"]
        # The record names the stop, so its document stays as the noun prints it.
        assert "position" not in records[1]["result"]

    def test_a_cached_market_row_is_free_after_the_cap(self, api: _FakeAPI) -> None:
        _run("get stats @r1001")
        api.sends.clear()
        argv = "get versions @m1 --market --limit 2 --max-requests 2 --json"
        result = _run(argv)
        assert _sends(api, result) == 2
        assert json.loads(result.stdout)["market_read"] == {
            "complete": True,
            "rows_read": 2,
            "rows": 2,
        }


class TestOwned:
    def test_a_capped_collection_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Cold: the username, then the collection, 100 records a page."""
        h = _AccountHarness(monkeypatch, _Account())
        argv = ["--fresh", "get", "owned", "@m77", "@m78", "--max-requests", "2"]
        result, sent = h.run(*argv, "--json")
        assert result.exit_code == 0, result.output
        assert len(sent) == 2
        (document,) = json.loads(result.stdout)
        # Release 2, and release 3 once: its second copy is on page 2.
        assert document["owned"] == 2
        assert document["collection"] == {
            "complete": False,
            "records_read": 100,
            "total_records": 250,
            "stop_reason": "max_requests",
        }
        assert document["position"] == 1

        result, _ = h.run(*argv)
        assert "stopped at --max-requests 2" in result.stdout
        assert result.stdout.endswith(
            "Stopped at --max-requests 2: input 1 of 2, @m77, is unfinished. "
            "The inputs after it were not read.\n"
        )

    def test_the_username_counts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _AccountHarness(monkeypatch, _Account())
        argv = ["--max-requests", "1", "--json"]
        result, sent = h.run("--fresh", "get", "owned", "@r2", *argv)
        assert result.exit_code == 0, result.output
        assert sent == ["/oauth/identity"]
        assert json.loads(result.stdout) == _stop(1, "@r2")

        # The read of a master's owner starts, and reports that it read none.
        result, sent = h.run("--fresh", "get", "owned", "@m77", *argv)
        assert sent == ["/oauth/identity"]
        document = json.loads(result.stdout)
        assert document["owned"] is None
        assert document["collection"]["records_read"] == 0
        assert document["stop_reason"] == "max_requests"

    def test_a_refused_folder_list_keeps_the_copies(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The username and three pages spend the cap: the copies are known,
        their folders by id only, so the input is still unfinished."""
        h = _AccountHarness(monkeypatch, _Account())
        argv = ["get", "owned", "@m77", "--max-requests", "4"]
        result, sent = h.run("--fresh", *argv, "--json")
        assert len(sent) == 4
        document = json.loads(result.stdout)
        assert document["owned"] == 3
        assert document["collection"]["complete"] is True
        assert document["releases"][0]["folders"] == ["folder 1"]
        assert document["stop_reason"] == "max_requests"
        result, _ = h.run("--fresh", *argv, "--jsonl")
        record = json.loads(result.stdout)
        assert (record["kind"], record["stop_reason"]) == ("incomplete", "max_requests")
        assert record["result"]["owned"] == 3

        # The same for a release: its copies, then the folder list refused.
        argv = ["get", "owned", "@r3", "--max-requests", "2", "--json"]
        result, sent = h.run("--fresh", *argv)
        assert len(sent) == 2
        document = json.loads(result.stdout)
        assert document["owned"] == 2
        assert all(name.startswith("folder ") for name in document["folders"])
        assert document["stop_reason"] == "max_requests"


class TestRejected:
    @pytest.mark.parametrize("cap", ["0", "-3"])
    @pytest.mark.parametrize(
        "argv",
        ["get stats @r1 @r2", "get releases @a1", "tracks @r1", "price @r1 @r2"],
    )
    def test_a_cap_below_one(self, api: _FakeAPI, argv: str, cap: str) -> None:
        result = _run(f"{argv} --max-requests {cap} --json")
        assert json_error(result)["message"] == (
            f"--max-requests must be 1 or more ({cap} given)."
        )
        assert api.sends == []

    def test_no_number(self, api: _FakeAPI) -> None:
        result = _run("tracks @r1 --max-requests many")
        assert result.exit_code == 2
        assert api.sends == []

    def test_after_still_takes_one_listing(self, api: _FakeAPI) -> None:
        argv = "get releases @a1 @a2 --role Main --max-requests 5 --after 2:5"
        assert "exactly one ref" in text_error(_run(argv))
        assert api.sends == []
