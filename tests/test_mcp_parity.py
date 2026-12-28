"""The MCP server against the CLI: both installed, each started as its user starts it,
over one synthetic Discogs that counts what arrives. The same question must get the
same records in the same order, say as much about what was not read, and send the same
requests. `_of_the_tool()` and `_of_the_command()` hold every difference in how the two
present an answer. The `test_mcp_*.py` module of each tool compares more of its
arguments, in this process.

The whole module skips where the `mcp` extra is not installed."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any, NamedTuple

import pytest

pytest.importorskip("mcp")

from evals.world import Response
from tests.conftest import MCP_TOOLS, Desk, open_desk

_KINDS = ("release", "master", "artist", "label", "ownership")
# How much of a list of the user's own was read, or of a page's prices.
_READS = ("collection", "market_read", "ownership", "wantlist")


class Facts(NamedTuple):
    """What an answer says, however it is written. `onward` is where it goes on: a
    page, a cursor or a ref; `stop` is why it stopped before."""

    rows: list[Any]
    place: tuple[Any, ...] | None
    onward: Any
    complete: bool
    stop: str | None
    reads: dict[str, dict[str, Any]]
    counts: dict[str, Any]


def _failure(error: dict[str, Any]) -> dict[str, Any]:
    """An error, without its words: each interface advises what its user can do."""
    return {key: error.get(key) for key in ("code", "retryable", "retry_after")}


def _read(coverage: dict[str, Any]) -> dict[str, Any]:
    """How much was read. The tools give each field, null when it does not apply, and
    a way on, where the command leaves the field out. `search` calls the entries of
    each of the user's lists items, and its command calls them records or wants."""
    entry = re.compile(r"(?<=total_)(records|wants)|(records|wants)(?=_read)")
    kept = {
        entry.sub("items", key): value
        for key, value in coverage.items()
        if key not in ("next", "stop")
    }
    if stop := coverage.get("stop"):
        kept["stop_reason"] = stop["reason"]
    if not kept.get("rows_missed", True):
        del kept["rows_missed"]
    return {key: value for key, value in kept.items() if value is not None}


def _stopped(reads: dict[str, dict[str, Any]]) -> str | None:
    """Why one of the reads is not whole."""
    reasons = [read.get("stop_reason") for read in reads.values()]
    assert [read["complete"] for read in reads.values()] == [not r for r in reasons]
    return next(filter(None, reasons), None)


def _of_the_tool(answer: dict[str, Any]) -> Facts:
    """A tool gives each ref of a batch a position and a status, and says at the top
    where the call goes on."""
    rows = []
    for position, result in enumerate(answer["results"], 1):
        if "position" not in result:
            rows.append(result)
            continue
        assert result["position"] == position
        row = {"ref": result["ref"]}
        for kind in _KINDS:
            document = result.get(kind) or {}
            assert document.get("ref", row["ref"]) == row["ref"]
            row |= document
        if "collection" in row:
            row["collection"] = _read(row["collection"])
        if "may_be_low" in row:
            # The command tells it by `collection.complete` alone.
            whole = row.get("collection", {"complete": True})["complete"]
            assert row.pop("may_be_low") is not whole
        if error := result.get("error"):
            row["error"] = _failure(error)
        rows.append(row)
    page, going = answer["page"], (answer["next"] or {}).get("arguments", {})
    place = page and (
        page["number"],
        page["total_items"],
        page["total_items_is_upper_bound"],
        page["total_pages"],
    )
    onward = going.get("after") or going.get("page")
    if "refs" in going:
        onward = going["refs"][0]
    if page:
        assert page["has_next"] == (onward is not None)
        # A list filtered here has no known number of pages.
        assert (page["total_pages"] is None) == page["total_items_is_upper_bound"]
    totals = answer.get("totals") or {}
    return Facts(
        rows=rows,
        place=place,
        onward=onward,
        complete=answer["complete"],
        stop=answer["stop"] and answer["stop"]["reason"],
        reads={k: _read(answer[k]) for k in _READS if answer.get(k)},
        counts={
            **{k: v for k, v in totals.items() if v is not None},
            "skipped_currency": answer.get("skipped_currency"),
        },
    )


def _of_the_command(document: Any) -> Facts:
    """A command prints a batch of one ref as the record itself, and the input at which
    a batch stopped as a record without data. A list filtered here counts the pages of
    what it is filtered from, and the tools count none."""
    counts: dict[str, Any] = {"skipped_currency": None}
    if isinstance(document, list) or "pagination" not in document:
        rows, onward, reads, stop = document, None, {}, None
        if isinstance(document, dict):
            for view in ("counts", "groups", "results"):
                if view in document:
                    rows = document[view]
                    reads = {k: _read(document[k]) for k in _READS if document.get(k)}
                    drawn = document.get("random", {})
                    copies = drawn.get("population", document.get("records"))
                    counts["copies"] = copies
                    if view != "results":
                        counts["groups"] = document.get("distinct", len(rows))
                    if view == "groups":
                        counts["groups"] = len(rows)
                    if "without_value" in document:
                        counts["without_value"] = document["without_value"]
            rows = rows if isinstance(rows, list) else [rows]
        kept = []
        for position, given in enumerate(rows, 1):
            row = dict(given)
            if reason := row.pop("stop_reason", None):
                stop, onward = reason, row["ref"]
                assert row.pop("position") == position
                # A record without data was never read. The others were, in part.
                if not set(row) - {"ref"}:
                    continue
                assert reason == row["collection"]["stop_reason"]
            if "collection" in row:
                row["collection"] = _read(row["collection"])
            if error := row.get("error"):
                row["error"] = _failure(error)
            kept.append(row)
        stop = stop or _stopped(reads)
        return Facts(kept, None, onward, stop is None, stop, reads, counts)
    pages = document["pagination"]
    number, filtered = pages["page"], pages.get("filtered", False)
    onward = pages.get("next_cursor")
    if not filtered and number < pages["total_pages"]:
        onward = number + 1
    counts["skipped_currency"] = pages.get("skipped_currency")
    reads = {k: _read(document[k]) for k in _READS if document.get(k)}
    stop = pages.get("stop_reason") or _stopped(reads)
    assert pages.get("capped", False) == ("stop_reason" in pages)
    return Facts(
        rows=document["results"],
        place=(
            *(number, pages["total_items"], filtered),
            None if filtered else pages["total_pages"],
        ),
        onward=onward,
        complete=stop is None,
        stop=stop,
        reads=reads,
        counts=counts,
    )


@pytest.fixture(scope="module")
def both(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Desk, Any]]:
    """One server for the whole module, as a client keeps it, and the desk."""
    with (
        open_desk(tmp_path_factory.mktemp("parity") / "desk") as desk,
        desk.server() as server,
    ):
        yield desk, server


class Asked(NamedTuple):
    facts: Facts
    cost: dict[str, Any]
    sent: list[tuple[str, str]]


def _timeless(cost: dict[str, Any]) -> dict[str, Any]:
    """Without the seconds since the oldest cached answer, which no two calls share."""
    assert (cost["oldest_cache_hit_seconds"] is None) == (cost["cache_hits"] == 0)
    return {k: v for k, v in cost.items() if k != "oldest_cache_hit_seconds"}


def _tool(both: tuple[Desk, Any], name: str, arguments: dict[str, Any]) -> Asked:
    desk, server = both
    desk.sent()
    answer = server.call(name, arguments).structured_content
    return Asked(_of_the_tool(answer), _timeless(answer["cost"]), desk.sent())


def _command(both: tuple[Desk, Any], *argv: str) -> Asked:
    printed = both[0].run(*argv)
    facts = _of_the_command(printed.document)
    return Asked(facts, _timeless(printed.cost), printed.sent)


_SELLER = "tern_records"
_SAME: list[tuple[str, dict[str, Any], list[str]]] = [
    (
        "search",
        {"title": "Copper Weather", "type": "release"},
        ["search", "release", "--title=Copper Weather"],
    ),
    (
        "search",
        {"query": "Marrow", "type": "release", "release_type": "all", "limit": 3},
        ["search", "release", "Marrow", "--release-type=all", "--limit=3"],
    ),
    (
        "search",
        {"query": "Marrow", "type": "release", "limit": 3},
        ["search", "release", "Marrow", "--limit=3"],
    ),
    (
        "search",
        {"barcode": "5019998003319", "owned": True, "wanted": True},
        ["search", "--barcode=5019998003319", "--owned", "--wanted"],
    ),
    # The collection has two pages, and the cap lets one be read.
    (
        "search",
        {"title": "Paper Comet", "type": "release", "owned": True, "max_requests": 3},
        [
            *("search", "release", "--title=Paper Comet", "--owned"),
            "--max-requests=3",
        ],
    ),
    (
        "get_details",
        {"refs": ["@r920003", "@r1", "@r920001", "@r920003"]},
        ["get", "release", "@r920003", "@r1", "@r920001", "@r920003"],
    ),
    ("get_details", {"refs": ["@m7001"]}, ["get", "master", "@m7001"]),
    ("get_details", {"refs": ["@a501"]}, ["get", "artist", "@a501"]),
    ("get_details", {"refs": ["@l601"]}, ["get", "label", "@l601"]),
    (
        "get_details",
        {"refs": ["@r920003", "@r1", "@r920001"], "max_requests": 2},
        ["get", "release", "@r920003", "@r1", "@r920001", "--max-requests=2"],
    ),
    (
        "get_tracklist",
        {"refs": ["@r920002", "@r910001"]},
        ["get", "tracklist", "@r920002", "@r910001"],
    ),
    (
        "get_releases",
        {"ref": "@a501", "limit": 3, "page": 2},
        ["get", "releases", "@a501", "--limit=3", "--page=2"],
    ),
    (
        "get_releases",
        {"ref": "@a501", "role": "Main", "limit": 4},
        ["get", "releases", "@a501", "--role=Main", "--limit=4"],
    ),
    (
        "get_versions",
        {"ref": "@r910001", "format": "Vinyl", "sort": "released", "desc": True},
        [
            *("get", "versions", "@r910001", "--format=Vinyl", "--sort=released"),
            "--desc",
        ],
    ),
    (
        "get_versions",
        {"ref": "@m7001", "market": True, "limit": 3, "max_requests": 2},
        ["get", "versions", "@m7001", "--market", "--limit=3", "--max-requests=2"],
    ),
    (
        "get_market_stats",
        {"refs": ["@r910004", "@r910003", "@r1"]},
        ["get", "stats", "@r910004", "@r910003", "@r1"],
    ),
    (
        "get_price_suggestions",
        {"refs": ["@r910004", "@r910003"]},
        ["get", "price", "@r910004", "@r910003"],
    ),
    ("get_wantlist", {"limit": 3}, ["get", "wantlist", "--limit=3"]),
    (
        "get_wantlist",
        {"for_sale": True, "max_price": 10, "currency": "EUR"},
        ["get", "wantlist", "--for-sale", "--max-price=10", "--currency=EUR"],
    ),
    (
        "get_wantlist",
        {"for_sale": True, "max_requests": 4},
        ["get", "wantlist", "--for-sale", "--max-requests=4"],
    ),
    (
        "get_seller_inventory",
        {"username": _SELLER, "limit": 2},
        ["get", "inventory", _SELLER, "--limit=2"],
    ),
    (
        "get_seller_inventory",
        {"username": _SELLER, "condition": "VG+", "owned": True, "max_requests": 3},
        [
            *("get", "inventory", _SELLER, "--condition=VG+", "--owned"),
            "--max-requests=3",
        ],
    ),
    (
        "get_seller_inventory",
        {
            "username": _SELLER,
            "in_wantlist": True,
            "max_price": 20,
            "currency": "USD",
        },
        [
            *("get", "inventory", _SELLER, "--in-wantlist", "--max-price=20"),
            "--currency=USD",
        ],
    ),
    ("get_lists", {}, ["get", "lists"]),
    ("get_lists", {"list_id": 55}, ["get", "list", "55"]),
    ("get_collection", {"limit": 3}, ["get", "collection", "--limit=3"]),
    (
        "get_collection",
        {"title": "Paper Comet", "max_requests": 3},
        ["get", "collection", "--title=Paper Comet", "--max-requests=3"],
    ),
    (
        "check_ownership",
        {"refs": ["@r930002", "@r930003", "@m7001"]},
        ["get", "owned", "@r930002", "@r930003", "@m7001"],
    ),
    (
        "check_ownership",
        {"refs": ["@r930002", "@m7001"], "max_requests": 4},
        ["get", "owned", "@r930002", "@m7001", "--max-requests=4"],
    ),
    (
        "analyze_collection",
        {"view": "counts", "count_by": "decade", "max_requests": 2},
        ["get", "collection", "--count-by=decade", "--max-requests=2"],
    ),
    (
        "analyze_collection",
        {"view": "distinct", "title": "Paper*"},
        ["get", "collection", "--distinct=release", "--title=Paper*"],
    ),
    (
        "analyze_collection",
        {"view": "duplicates", "group_by": "release"},
        ["get", "collection", "--duplicates=release"],
    ),
    ("get_collection_value", {}, ["get", "collection", "--value"]),
]


@pytest.mark.parametrize(("name", "arguments", "argv"), _SAME)
def test_the_same_question_has_the_same_answer_and_cost(
    both: tuple[Desk, Any], name: str, arguments: dict[str, Any], argv: list[str]
) -> None:
    """From an empty cache, then from the cache that the other interface filled."""
    desk, _server = both
    desk.cold()
    tool = _tool(both, name, arguments)
    after_the_tool = _command(both, *argv)
    desk.cold()
    command = _command(both, *argv)
    after_the_command = _tool(both, name, arguments)

    assert tool == command
    # Nothing in the dollars asked for is what that inventory has to say.
    assert tool.facts.rows or arguments.get("currency") == "USD"
    assert len(tool.sent) == tool.cost["requests"] > 0
    assert after_the_tool.facts == after_the_command.facts
    assert after_the_tool.sent == after_the_command.sent
    for warm in (after_the_tool, after_the_command):
        assert warm.cost["cache_hits"] > 0
    assert after_the_tool.cost == after_the_command.cost


def test_the_duplicates_are_the_release_owned_twice(both: tuple[Desk, Any]) -> None:
    desk, server = both
    desk.cold()
    asked = {"view": "duplicates", "group_by": "release"}
    (group,) = server.call("analyze_collection", asked).structured_content["results"]
    assert (group["ref"], group["copies"]) == ("@r950002", 2)


def test_every_lookup_is_compared() -> None:
    assert {name for name, *_ in _SAME} == {*MCP_TOOLS} - {"get_guide"}


def test_the_details_of_a_choice_among_search_results(both: tuple[Desk, Any]) -> None:
    """Three releases that one page of a search finds, then the third and the first of
    them. Each keeps its own ID and what tells it from the others."""
    desk, server = both
    desk.cold()
    wanted = {"barcode": "5019998002213", "type": "release", "release_type": "all"}
    found = server.call("search", wanted).structured_content
    searched = desk.sent()
    refs = [row["ref"] for row in found["results"]]
    listed = {row["ref"]: (row["title"], row["year"]) for row in found["results"]}
    assert refs == ["@r920001", "@r920002", "@r920003"]
    assert [path for path, _query in searched] == ["/database/search"]
    assert found["cost"]["requests"] == 1
    chosen = [refs[2], refs[0]]

    asked = {"refs": chosen, "include": ["identifiers", "notes"]}
    details = server.call("get_details", asked).structured_content
    sent = desk.sent()
    assert [path for path, _query in sent] == ["/releases/920003", "/releases/920001"]
    assert details["cost"]["requests"] == 2
    assert [result["ref"] for result in details["results"]] == chosen
    runouts = {"@r920001": "TWR-022-A1 KESTREL", "@r920003": "TWR-022-A1 PLINTH"}
    pressed = {"@r920001": "First pressing.", "@r920003": "Pressed at Plinth."}
    for result in details["results"]:
        ref, release = result["ref"], result["release"]
        assert release["ref"] == ref
        assert listed[ref] == (
            f"Marrow Lantern - {release['title']}",
            str(release["year"]),
        )
        codes = " ".join(code["value"] for code in release["identifiers"])
        assert [r for r, runout in runouts.items() if runout in codes] == [ref]
        assert [r for r, note in pressed.items() if note in release["notes"]] == [ref]

    desk.cold()
    argv = ("--barcode=5019998002213", "--release-type=all")
    command = desk.run("search", "release", *argv)
    assert command.document["results"] == found["results"]
    assert (command.sent, command.cost) == (searched, found["cost"])
    included = ("--include=identifiers", "--include=notes")
    given = ("get", "release", *chosen, *included)
    command = desk.run(*given)
    assert command.document == [result["release"] for result in details["results"]]
    assert command.sent == sent
    assert command.cost["requests"] == details["cost"]["requests"]

    # The same choice when one request may be sent.
    desk.cold()
    first = server.call("get_details", {**asked, "max_requests": 1}).structured_content
    assert [path for path, _query in desk.sent()] == ["/releases/920003"]
    assert first["results"] == details["results"][:1]
    assert (first["complete"], first["stop"]["reason"]) == (False, "max_requests")
    assert first["error"] is None
    assert first["next"]["tool"] == "get_details"
    assert first["next"]["arguments"]["refs"] == [refs[0]]
    desk.cold()
    command = desk.run(*given, "--max-requests=1")
    assert [path for path, _query in command.sent] == ["/releases/920003"]
    assert command.cost == first["cost"]
    read, unread = command.document
    assert read == details["results"][0]["release"]
    assert unread == {"position": 2, "ref": refs[0], "stop_reason": "max_requests"}

    # `next`, as it was given, reads the other and nothing twice.
    desk.cold()
    rest = server.call(first["next"]["tool"], first["next"]["arguments"])
    assert [path for path, _query in desk.sent()] == ["/releases/920001"]
    (result,) = rest.structured_content["results"]
    assert result["release"] == details["results"][1]["release"]
    assert rest.structured_content["complete"]


def test_research_over_several_tools(both: tuple[Desk, Any]) -> None:
    """The cheapest vinyl version of an album on sale, from its title: each step takes
    its refs from the answer before."""
    desk, server = both
    desk.cold()

    def _call(name: str, **arguments: Any) -> dict[str, Any]:
        return server.call(name, arguments).structured_content

    found = _call("search", title="Saltglass Hours", type="master")
    master = found["results"][0]["ref"]
    versions = _call("get_versions", ref=master, format="Vinyl", market=True, limit=20)
    offers = {
        row["ref"]: row["market"]["lowest"]
        for row in versions["results"]
        if row["market"]["for_sale"]
    }
    cheapest = min(offers, key=lambda ref: offers[ref])
    stats = _call("get_market_stats", refs=[cheapest])["results"][0]["release"]
    detail = _call("get_details", refs=[cheapest])
    sent = desk.sent()
    assert stats["market"]["lowest"] == offers[cheapest]
    # Its record was read for the statistics.
    assert detail["cost"]["requests"] == 0

    desk.cold()
    page = desk.run("search", "master", "--title=Saltglass Hours")
    assert page.document["results"][0]["ref"] == master
    listing = desk.run(
        *("get", "versions", master, "--format=Vinyl", "--market", "--limit=20"),
        "--max-requests=10",
    )
    assert listing.document["results"] == versions["results"]
    price = desk.run("get", "stats", cheapest)
    assert price.document == stats
    release = desk.run("get", "release", cheapest)
    assert release.document == detail["results"][0]["release"]
    assert page.sent + listing.sent + price.sent + release.sent == sent


def test_a_collection_question_over_several_tools(both: tuple[Desk, Any]) -> None:
    """What the user owns of an album, which versions of it, and what those are worth:
    the collection is read once for all of it."""
    desk, server = both
    desk.cold()

    def _call(name: str, **arguments: Any) -> dict[str, Any]:
        return server.call(name, arguments).structured_content

    copies = _call("get_collection", title="Paper Comet")
    refs = [copy["ref"] for copy in copies["results"]]
    read = desk.sent()
    grouped = _call("analyze_collection", view="distinct", title="Paper Comet")
    # The folder names, which only the groups show.
    assert desk.sent() == []
    owned = _call("check_ownership", refs=refs)
    worth = _call("get_price_suggestions", refs=refs)
    rest = desk.sent()
    assert refs == ["@r930001", "@r930002"]
    assert [group["ref"] for group in grouped["results"]] == refs
    assert [r["ownership"]["owned"] for r in owned["results"]] == [1, 1]
    assert [r["status"] for r in worth["results"]] == ["found", "found"]

    desk.cold()
    listing = desk.run("get", "collection", "--title=Paper Comet")
    assert listing.document["results"] == copies["results"]
    assert listing.sent == read
    groups = desk.run("get", "collection", "--distinct=release", "--title=Paper Comet")
    assert groups.document["groups"] == grouped["results"]
    checked = desk.run("get", "owned", *refs)
    priced = desk.run("get", "price", *refs)
    assert priced.document == [r["release"] for r in worth["results"]]
    assert groups.sent + checked.sent + priced.sent == rest


@pytest.fixture
def seeded(desk: Desk) -> Desk:
    """A desk whose programs each start from one seed. It puts a file before the
    launcher of this desk alone: `evals.program`, which the evaluation runs, draws at
    random as the package does."""
    launcher = desk.shell.root / "program.py"
    unseeded = launcher.rename(launcher.with_name("unseeded.py"))
    launcher.write_text(
        "import random, runpy\n"
        "random.seed(0)\n"
        f"runpy.run_path({str(unseeded)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    return desk


@pytest.mark.parametrize("chosen", [{}, {"title": "Shelf*"}])
def test_a_random_draw_from_the_same_seed(seeded: Desk, chosen: dict[str, str]) -> None:
    """A new server then draws first what the command does, and goes on to another
    draw. The order is the draw's own."""
    desk = seeded
    drawn = {"view": "random", "sample_size": 3, **chosen}
    with desk.server() as server:
        answer = server.call("analyze_collection", drawn).structured_content
        sent = desk.sent()
        again = server.call("analyze_collection", drawn).structured_content
    desk.cold()
    flags = [f"--{key}={value}" for key, value in chosen.items()]
    command = desk.run("get", "collection", "--random=3", *flags)
    assert _of_the_tool(answer) == _of_the_command(command.document)
    assert len(answer["results"]) == 3
    assert again["results"] != answer["results"]
    assert (command.sent, command.cost) == (sent, answer["cost"])


# --- The cap of a call ---

_PAGES = 40
_NEW = "2026-10-01T10:00:00-07:00"


def _row(kind: str, n: int) -> dict[str, Any]:
    """Row `n` of an endless list of `kind`. No filter below keeps any."""
    basic = {
        "id": n,
        "title": f"T{n}",
        "year": 1990,
        "artists": [{"id": 1, "name": "Band"}],
        "labels": [{"id": 1, "name": "Label", "catno": "L 1"}],
        "formats": [{"name": "Vinyl", "qty": "1", "descriptions": ["LP"]}],
    }
    if kind == "results":
        formats = ["Vinyl", "Unofficial Release"]
        return {"id": n, "type": "release", "title": f"T{n}", "format": formats}
    if kind == "versions":
        return {"id": n, "title": f"T{n}", "format": "LP, Unofficial Release"}
    if kind == "listings":
        price = {"value": 10.0, "currency": "EUR"}
        release = {"id": n, "description": f"T{n}"}
        graded = {"condition": "Good (G)", "sleeve_condition": "Good (G)"}
        return {"id": n, "status": "For Sale", "release": release, "price": price} | (
            graded
        )
    if kind == "releases" and n < 0:
        return {"id": -n, "type": "release", "title": f"T{-n}", "role": "Main"}
    return {
        "id": n,
        "instance_id": n,
        "folder_id": 1,
        "date_added": _NEW,
        "basic_information": basic,
    }


def _endless(path: str, params: Mapping[str, str]) -> Response | None:
    """A Discogs whose lists are far longer than a cap reads."""
    if path == "/oauth/identity" or path.endswith("/folders"):
        return None
    kind = {
        "search": "results",
        "versions": "versions",
        "wants": "wants",
        "inventory": "listings",
        "releases": "releases",
        "0": "releases",
    }.get(path.rsplit("/", 1)[1])
    if kind is None:
        _root, noun, key, *_rest = path.split("/")
        body = {"id": 1, "name": "Name", "title": "Title", "date_added": _NEW}
        if noun == "releases":
            return Response(200, {**body, "id": int(key), "master_id": 1})
        if noun == "marketplace":
            return Response(200, {"num_for_sale": 0, "lowest_price": None})
        return Response(200, {**body, "id": int(key)}) if noun != "users" else None
    page, per_page = int(params.get("page", 1)), int(params.get("per_page", 50))
    first = (page - 1) * per_page + 1
    ids = range(first, first + per_page)
    if path.startswith(("/artists", "/labels")):
        ids = range(-first, -first - per_page, -1)
    counts = {"page": page, "pages": _PAGES, "per_page": per_page}
    following = {"next": "https://api.discogs.com/next"} if page < _PAGES else {}
    pagination = {**counts, "items": _PAGES * per_page, "urls": following}
    return Response(200, {"pagination": pagination, kind: [_row(kind, n) for n in ids]})


_MANY = [f"@r{n}" for n in range(1, 13)]
_CAPPED: list[tuple[str, dict[str, Any]]] = [
    ("get_details", {"refs": _MANY}),
    ("get_tracklist", {"refs": _MANY}),
    ("get_market_stats", {"refs": _MANY}),
    ("get_price_suggestions", {"refs": _MANY}),
    # A scan, then a search by date, then the marks of the user's lists.
    ("search", {"query": "T", "type": "release", "release_type": "official"}),
    ("search", {"query": "T", "type": "release", "added_since": "2020-01-01"}),
    ("search", {"query": "T", "release_type": "all", "owned": True}),
    ("search", {"query": "T", "release_type": "all", "wanted": True}),
    ("get_releases", {"ref": "@l1", "year": 1950}),
    ("get_releases", {"ref": "@a1", "role": "Remix"}),
    ("get_versions", {"ref": "@m1", "market": True, "limit": 30}),
    ("get_versions", {"ref": "@m1", "release_type": "official"}),
    ("get_wantlist", {"for_sale": True}),
    ("get_seller_inventory", {"username": "tern_records", "condition": "VG+"}),
    ("get_seller_inventory", {"username": "tern_records", "in_wantlist": True}),
    ("get_seller_inventory", {"username": "tern_records", "owned": True}),
    ("get_collection", {"title": "Paper Comet"}),
    ("check_ownership", {"refs": ["@m1"]}),
    ("analyze_collection", {"view": "counts", "count_by": "artist"}),
    ("analyze_collection", {"view": "distinct"}),
    ("analyze_collection", {"view": "duplicates"}),
    (
        "analyze_collection",
        {"view": "random", "sample_size": 3, "title": "Paper Comet"},
    ),
]
_WITHOUT_A_CAP: list[tuple[str, dict[str, Any]]] = [
    ("search", {"query": "T", "type": "release", "release_type": "all"}),
    ("get_releases", {"ref": "@a501"}),
    ("get_releases", {"ref": "@l601"}),
    ("get_versions", {"ref": "@m7001"}),
    ("get_wantlist", {}),
    ("get_seller_inventory", {"username": "tern_records"}),
    ("get_lists", {}),
    ("get_lists", {"list_id": 55}),
    ("get_collection", {}),
    ("analyze_collection", {"view": "random", "sample_size": 3}),
    ("get_collection_value", {}),
]


@pytest.fixture
def endless(both: tuple[Desk, Any]) -> Iterator[tuple[Desk, Any]]:
    desk, server = both
    desk.cold()
    ordinary, desk.fixture.fault = desk.fixture.fault, _endless
    yield desk, server
    desk.fixture.fault = ordinary


def _advertised(server: Any, name: str) -> int | None:
    """The cap that the input schema of a tool gives as its default, if it has one. A
    tool whose list needs a filter to take a cap says it in words alone."""
    (tool,) = [tool for tool in server.tools if tool.name == name]
    cap = tool.input_schema["properties"].get("max_requests")
    if cap is None:
        return None
    (said,) = re.findall(r"(\d+) when left out", cap["description"])
    assert cap["default"] in (None, int(said))
    return int(said)


@pytest.mark.parametrize(("name", "arguments"), _CAPPED)
def test_a_call_that_gives_no_cap_stops_at_the_advertised_one(
    endless: tuple[Desk, Any], name: str, arguments: dict[str, Any]
) -> None:
    desk, server = endless
    cap = _advertised(server, name)
    assert cap == 10
    answer = server.call(name, arguments).structured_content
    sent = desk.sent()
    assert answer["stop"]["reason"] == "max_requests", answer
    assert not answer["complete"]
    assert len(sent) == answer["cost"]["requests"] == cap


@pytest.mark.parametrize(("name", "arguments"), _WITHOUT_A_CAP)
def test_a_call_that_cannot_stop_at_a_cap_takes_none(
    both: tuple[Desk, Any], name: str, arguments: dict[str, Any]
) -> None:
    desk, server = both
    desk.cold()
    result = server.call(name, {**arguments, "max_requests": 5})
    assert result.is_error
    message = result.structured_content["error"]["message"]
    assert "max_requests" in message or "an unknown argument" in message
    assert desk.sent() == []
    answer = server.call(name, arguments).structured_content
    assert (answer["error"], answer["stop"]) == (None, None)
    assert len(desk.sent()) == answer["cost"]["requests"] > 0


def test_every_tool_that_reads_discogs_is_asked_about_its_cap(
    both: tuple[Desk, Any],
) -> None:
    capped = {tool for tool in MCP_TOOLS if _advertised(both[1], tool) is not None}
    assert capped == {name for name, _arguments in _CAPPED}
    without = {name for name, _arguments in _WITHOUT_A_CAP}
    assert capped | without | {"get_guide"} == {*MCP_TOOLS}
