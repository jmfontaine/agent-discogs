"""Tests for `get collection --release-type`, `--artist-ref` and `--distinct`,
against the real SDK client over a mock transport."""

from __future__ import annotations

import random
from typing import Any

import pytest

from tests.conftest import (
    _FIELDS,
    _FOLDER_LIST,
    _RECORDS,
    _Collection,
    _continuation,
    _document,
    _folder,
    _Harness,
    _pages,
    _paths,
    _refs,
    follow_continuations,
    json_error,
    text_error,
)

_NIN = {"id": 3857, "name": "Nine Inch Nails", "join": ""}
# Another artist credited under the same name.
_NAMESAKE = {"id": 9999, "name": "Nine Inch Nails", "join": ""}
_GUEST = {"id": 77, "name": "Guest", "join": ""}


def _disc(
    n: int,
    release: int,
    *tags: str,
    name: str = "CD",
    folder: int = 1,
    master: int | None = None,
    artists: tuple[dict[str, Any], ...] = (_NIN,),
) -> dict[str, Any]:
    """Record `n`: a copy of release `release` on one `name` (CD, CDr) with
    the format descriptions `tags`."""
    record = _Collection.record(n)
    basic = {
        **record["basic_information"],
        "id": release,
        "title": f"Release {release}",
        "artists": list(artists),
        "formats": [{"name": name, "qty": "1", "descriptions": list(tags)}],
        "master_id": master,
    }
    return {
        **record,
        "id": release,
        "folder_id": folder,
        "basic_information": basic,
    }


_BOOT = "Unofficial Release"
# Releases 501 and 502 are two pressings of master 90, 501 owned twice; 503
# (owned twice) and 504 (a split) have no master. 505 is a CDr, 506 official,
# 507 tagged "Partially Unofficial" and 508 by the namesake. The other
# records of the collection are official vinyl by artist 4242.
_DISCS = {
    10: _disc(10, 501, "Album", _BOOT, master=90),
    20: _disc(20, 502, "Album", _BOOT, master=90),
    30: _disc(30, 503, _BOOT, master=0),
    40: _disc(40, 504, _BOOT, artists=(_GUEST, _NIN)),
    50: _disc(50, 505, _BOOT, name="CDr", master=90),
    60: _disc(60, 506, "Album", master=91),
    70: _disc(70, 507, "Partially Unofficial"),
    80: _disc(80, 508, _BOOT, artists=(_NAMESAKE,)),
    130: _disc(130, 501, "Album", _BOOT, folder=7, master=90),
    240: _disc(240, 503, _BOOT, folder=5, master=0),
}
_ALL_THREE = [
    "--release-type",
    "unofficial",
    "--format",
    "cd",
    "--artist-ref",
    "@a3857",
]
_GET = ["get", "collection"]
_COMPLETE = {"complete": True, "records_read": 250, "total_records": 250}
_PARTIAL = "Copies and groups may be missing: only part of the collection was read."


def _harness(monkeypatch: pytest.MonkeyPatch, **options: Any) -> _Harness:
    return _Harness(monkeypatch, _Collection(odd=_DISCS, **options))


def _r(*ids: int) -> list[str]:
    return [f"@r{i}" for i in ids]


class TestFilters:
    @pytest.mark.parametrize(
        ("argv", "releases"),
        [
            (_ALL_THREE, [501, 502, 503, 504, 501, 503]),
            (
                ["--release-type", "unofficial"],
                [501, 502, 503, 504, 505, 508, 501, 503],
            ),
            # "Partially Unofficial" counts as official, as in search.
            (["--release-type", "official", "--format", "CD"], [506, 507]),
            (
                ["--release-type", "all", "--artist-ref", "3857"],
                [501, 502, 503, 504, 505, 506, 507, 501, 503],
            ),
            # A name also matches the namesake, an id never does.
            (
                ["--artist", "nine inch nails", "--release-type", "unofficial"],
                [501, 502, 503, 504, 505, 508, 501, 503],
            ),
            (["--artist-ref", "@a9999"], [508]),
            (["--artist-ref", "77"], [504]),
            (["--artist-ref", "@a77", "--artist", "nine*"], [504]),
            (["--artist-ref", "@a5"], []),
        ],
    )
    def test_the_records_kept(
        self, monkeypatch: pytest.MonkeyPatch, argv: list[str], releases: list[int]
    ) -> None:
        h = _harness(monkeypatch)
        result, sent = h.run(*_GET, *argv, "--limit", "100", "--json")
        assert _refs(result) == _r(*releases)
        assert _paths(sent) == ["/oauth/identity", _FOLDER_LIST, *[_RECORDS] * 3]
        text, sent = h.run(*_GET, *argv, "--limit", "100")
        assert sent == []
        rows = [
            line.split()[0]
            for line in text.stdout.splitlines()
            if line.startswith("@r")
        ]
        assert rows == _r(*releases)

    def test_a_typed_and_a_numeric_artist_are_the_same(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        h = _harness(monkeypatch)
        typed, _ = h.run(*_GET, "--artist-ref", "@a3857", "--limit", "100", "--json")
        plain, _ = h.run(*_GET, "--artist-ref", "3857", "--limit", "100", "--json")
        assert _document(typed) == _document(plain)
        assert len(_refs(typed)) == 9

    def test_every_type_is_no_filter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _harness(monkeypatch)
        default, sent = h.run(*_GET, "--page", "2")
        assert _paths(sent) == ["/oauth/identity", _FOLDER_LIST, _RECORDS]
        result, sent = h.run(*_GET, "--page", "2", "--release-type", "all")
        assert sent == []
        assert result.stdout == default.stdout

    def test_one_folder(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _harness(monkeypatch)
        result, sent = h.run(*_GET, *_ALL_THREE, "--folder", "Vinyl", "--json")
        assert _refs(result) == _r(503)
        assert _paths(sent) == ["/oauth/identity", _FOLDER_LIST, _folder(5)]

    @pytest.mark.parametrize(
        ("flags", "header", "releases"),
        [
            (
                ["--release-type", "unofficial"],
                "release-type=unofficial",
                [501, 502, 503, 504, 505, 508, 501, 503],
            ),
            (
                ["--artist-ref", "@a3857"],
                "artist-ref=@a3857",
                [501, 502, 503, 504, 505, 506, 507, 501, 503],
            ),
            (
                _ALL_THREE,
                "release-type=unofficial format=cd artist-ref=@a3857",
                [501, 502, 503, 504, 501, 503],
            ),
        ],
    )
    def test_the_continuation_keeps_the_filters(
        self,
        monkeypatch: pytest.MonkeyPatch,
        flags: list[str],
        header: str,
        releases: list[int],
    ) -> None:
        h = _harness(monkeypatch)
        argv = [*_GET, *flags, "--limit", "2"]
        first, _ = h.run(*argv)
        assert first.stdout.startswith(f"Collection: me {header} (page 1, ")
        assert _continuation(first)[2:-2] == [*flags, "--limit", "2"]
        seen: list[str] = []

        def run(args: list[str]) -> Any:
            result, sent = h.run(*args)
            seen.extend(
                line.split()[0]
                for line in result.stdout.splitlines()
                if line.startswith("@r")
            )
            return result, sent

        assert follow_continuations(run, argv, listing=_RECORDS) == "finished"
        assert seen == _r(*releases)

    @pytest.mark.parametrize(
        "flags", [["--release-type", "unofficial"], ["--artist-ref", "3857"]]
    )
    def test_a_capped_scan_resumes(
        self, monkeypatch: pytest.MonkeyPatch, flags: list[str]
    ) -> None:
        h = _harness(monkeypatch)
        argv = [*_GET, *flags, "--limit", "100", "--max-requests", "3"]
        text, sent = h.run(*argv)
        assert _pages(sent) == [1]
        assert "scan stopped at --max-requests 3" in text.stdout.splitlines()[0]
        assert _continuation(text)[-2:] == ["--after", "2:100"]
        more, sent = h.run(*_continuation(text), "--json")
        assert _pages(sent) == [2, 3]
        assert _refs(more) == _r(501, 503)

    @pytest.mark.parametrize(
        ("flags", "counts"),
        [
            (["--release-type", "unofficial"], {"CD": 7, "CDr": 1}),
            (["--artist-ref", "3857"], {"CD": 8, "CDr": 1}),
        ],
    )
    def test_the_counts(
        self,
        monkeypatch: pytest.MonkeyPatch,
        flags: list[str],
        counts: dict[str, int],
    ) -> None:
        h = _harness(monkeypatch)
        result, _ = h.run(*_GET, *flags, "--count-by", "format", "--json")
        document = _document(result)
        assert {c["value"]: c["count"] for c in document["counts"]} == counts
        assert document["collection"] == _COMPLETE

    @pytest.mark.parametrize(
        "flags", [["--release-type", "unofficial"], ["--artist-ref", "3857"]]
    )
    def test_the_duplicates(
        self, monkeypatch: pytest.MonkeyPatch, flags: list[str]
    ) -> None:
        h = _harness(monkeypatch)
        result, _ = h.run(*_GET, *flags, "--duplicates", "release", "--json")
        groups = _document(result)["groups"]
        assert [(g["ref"], g["copies"]) for g in groups] == [("@r501", 2), ("@r503", 2)]
        official, _ = h.run(
            *_GET, "--release-type", "official", "--duplicates", "release", "--json"
        )
        assert [g["ref"] for g in _document(official)["groups"]] == ["@r7"]

    @pytest.mark.parametrize(
        ("flags", "population", "last"),
        [
            (["--release-type", "unofficial"], 8, 503),
            (["--artist-ref", "3857"], 9, 503),
        ],
    )
    def test_a_random_draw(
        self,
        monkeypatch: pytest.MonkeyPatch,
        flags: list[str],
        population: int,
        last: int,
    ) -> None:
        drawn: list[int] = []

        def sample(pool: range, k: int) -> list[int]:
            drawn.append(len(pool))
            return [len(pool) - 1, 0][:k]

        monkeypatch.setattr(random, "sample", sample)
        h = _harness(monkeypatch)
        result, _ = h.run(*_GET, *flags, "--random", "2", "--json")
        assert _refs(result) == _r(501, last)
        assert drawn == [population]


# Release 501's row in the text view, up to its copies.
_ROW_501 = '@r501 "Nine Inch Nails - Release 501" 2001 · Label CAT10 · CD '
_ROW_501 += "(Album, Unofficial Release)"


class TestDistinct:
    def test_releases(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _harness(monkeypatch)
        argv = [*_GET, *_ALL_THREE, "--distinct", "release"]
        result, sent = h.run(*argv, "--json")
        assert _paths(sent) == ["/oauth/identity", _FOLDER_LIST, *[_RECORDS] * 3]
        document = _document(result)
        assert list(document) == ["distinct", "groups", "records", "collection"]
        assert document["distinct"] == "release"
        assert document["records"] == 6
        assert document["collection"] == _COMPLETE
        assert [(g["ref"], g["copies"], g["folders"]) for g in document["groups"]] == [
            ("@r501", 2, ["Uncategorized", "To Sell"]),
            ("@r502", 1, ["Uncategorized"]),
            ("@r503", 2, ["Uncategorized", "Vinyl"]),
            ("@r504", 1, ["Uncategorized"]),
        ]
        # The row of the first copy, as in --duplicates.
        assert document["groups"][0]["catno"] == "CAT10"
        assert "added" not in document["groups"][0]

        text, sent = h.run(*argv)
        assert sent == []
        lines = text.stdout.splitlines()
        assert lines[0] == (
            "Distinct: me release-type=unofficial format=cd artist-ref=@a3857 "
            "by release (4 releases in 6 of 250 records)"
        )
        assert lines[1] == ""
        assert lines[2] == (
            f"{_ROW_501} · owned \u00d72 · folders Uncategorized, To Sell"
        )
        assert [line.split()[0] for line in lines[2:]] == _r(501, 502, 503, 504)
        assert lines[3].endswith(" · owned · folder Uncategorized")

    def test_masters(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _harness(monkeypatch)
        argv = [*_GET, *_ALL_THREE, "--distinct", "master"]
        result, _ = h.run(*argv, "--json")
        document = _document(result)
        assert list(document) == [
            "distinct",
            "groups",
            "records",
            "without_master",
            "collection",
        ]
        assert document["records"] == 6
        assert document["without_master"] == 3
        master, first, second = document["groups"]
        assert (master["ref"], master["master"]) == ("@r501", "@m90")
        assert (master["copies"], master["releases"]) == (3, _r(501, 502))
        assert master["folders"] == ["Uncategorized", "To Sell"]
        assert "ungrouped" not in master
        for group, ref, copies in ((first, "@r503", 2), (second, "@r504", 1)):
            assert (group["ref"], group["copies"]) == (ref, copies)
            assert group["ungrouped"] is True
            assert "master" not in group
            assert "releases" not in group

        text, _ = h.run(*argv)
        lines = text.stdout.splitlines()
        assert lines[0].endswith(
            " by master (1 master and 2 releases with no master in 6 of 250 records)"
        )
        assert lines[2] == (
            f"{_ROW_501} → @m90 · owned \u00d73 in 2 releases "
            "· folders Uncategorized, To Sell"
        )
        assert lines[3].startswith("@r503 ")
        assert lines[3].endswith(
            " · owned \u00d72 · no master · folders Uncategorized, Vinyl"
        )
        assert lines[4].startswith("@r504 ")
        assert lines[4].endswith(" · owned · no master · folder Uncategorized")
        assert len(lines) == 5

    @pytest.mark.parametrize(
        ("flags", "counts"),
        [
            (["--artist-ref", "@a77"], "1 release with no master in 1 of 250 records"),
            (["--release-type", "official", "--format", "CD", "--title", "*506"],
             "1 master in 1 of 250 records"),
            (["--artist-ref", "@a5"], "none in 0 of 250 records"),
        ],
    )  # fmt: skip
    def test_the_header_counts(
        self, monkeypatch: pytest.MonkeyPatch, flags: list[str], counts: str
    ) -> None:
        h = _harness(monkeypatch)
        text, _ = h.run(*_GET, *flags, "--distinct", "master")
        assert text.stdout.splitlines()[0].endswith(f" by master ({counts})")

    def test_the_whole_collection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # 250 records: 501, 503 and 7 are owned twice.
        h = _harness(monkeypatch)
        text, sent = h.run(*_GET, "--distinct", "release")
        lines = text.stdout.splitlines()
        assert lines[0] == "Distinct: me by release (247 releases in 250 records)"
        assert len(lines) == 249
        # In the order of each first copy, singletons included.
        assert [line.split()[0] for line in lines[2:7]] == _r(1000, 1001, 1002, 7, 1004)
        assert _pages(sent) == [1, 2, 3]

    def test_one_folder(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _harness(monkeypatch)
        argv = [*_GET, "--folder", "vinyl", "--distinct", "release"]
        text, sent = h.run(*argv)
        assert _paths(sent) == ["/oauth/identity", _FOLDER_LIST, _folder(5)]
        lines = text.stdout.splitlines()
        assert lines[0] == (
            "Distinct: me folder=vinyl by release (2 releases in 2 records)"
        )
        assert [line.split()[0] for line in lines[2:]] == _r(7, 503)

    def test_fields(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _harness(monkeypatch)
        argv = [*_GET, "--folder", "vinyl", "--distinct", "release", "--fields"]
        result, sent = h.run(*argv, "--json")
        assert _paths(sent) == [
            "/oauth/identity",
            _FOLDER_LIST,
            _FIELDS,
            _folder(5),
        ]
        first, second = _document(result)["groups"]
        assert first["fields"]["Media Condition"]
        assert "fields" not in second
        text, _ = h.run(*argv)
        assert "· folder Vinyl · Media Condition: " in text.stdout.splitlines()[2]

    def test_full(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _harness(monkeypatch)
        argv = [*_GET, *_ALL_THREE, "--distinct", "master", "--json", "--full"]
        result, sent = h.run(*argv)
        assert _paths(sent) == ["/oauth/identity", *[_RECORDS] * 3]
        document = _document(result)
        assert [
            (g["ref"], [r["id"] for r in g["instances"]]) for g in document["groups"]
        ] == [
            ("@m90", [501, 502, 501]),
            ("@r503", [503, 503]),
            ("@r504", [504]),
        ]
        assert document["without_master"] == 3

    def test_a_capped_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _harness(monkeypatch)
        argv = [*_GET, *_ALL_THREE, "--distinct", "release", "--max-requests", "3"]
        text, sent = h.run(*argv)
        assert _pages(sent) == [1]
        lines = text.stdout.splitlines()
        assert lines[0].endswith(
            "(4 releases in 4 of 250 records; scan stopped at --max-requests 3 "
            "after 100 records)"
        )
        assert lines[-1] == _PARTIAL
        h = _harness(monkeypatch)  # a cold cache again
        result, _ = h.run(*argv, "--json")
        document = _document(result)
        assert [g["copies"] for g in document["groups"]] == [1, 1, 1, 1]
        assert document["collection"] == {
            "complete": False,
            "records_read": 100,
            "total_records": 250,
            "stop_reason": "max_requests",
        }
        # The same command again, on the cached page, reads the rest.
        text, sent = h.run(*argv)
        assert _pages(sent) == [2, 3]
        assert text.stdout.splitlines()[-1] != _PARTIAL

    def test_nothing_found_so_far(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _harness(monkeypatch)
        argv = [*_GET, "--artist-ref", "@a5", "--distinct", "master"]
        text, _ = h.run(*argv, "--max-requests", "3")
        lines = text.stdout.splitlines()
        assert "(none found so far in 0 of 250 records; " in lines[0]
        assert lines[-1] == _PARTIAL

    def test_a_429_after_the_first_page(self, monkeypatch: pytest.MonkeyPatch) -> None:
        h = _harness(monkeypatch, throttle=("page:2",))
        result, _ = h.run(*_GET, *_ALL_THREE, "--distinct", "release", "--json")
        document = _document(result)
        assert [g["ref"] for g in document["groups"]] == _r(501, 502, 503, 504)
        assert document["collection"]["complete"] is False
        assert document["collection"]["stop_reason"] == "rate_limited"

    def test_a_collection_that_changed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Record 130 is the copy record 10 is: a record moved between pages.
        moved = {**_DISCS, 130: _DISCS[10]}
        h = _Harness(monkeypatch, _Collection(odd=moved))
        argv = [*_GET, *_ALL_THREE, "--distinct", "release"]
        result, _ = h.run(*argv, "--json")
        document = _document(result)
        assert document["groups"][0]["copies"] == 1
        assert document["collection"]["complete"] is False
        assert document["collection"]["stop_reason"] == "listing_changed"
        text, _ = h.run(*argv)
        assert text.stdout.splitlines()[-1] == _PARTIAL


class TestRejected:
    @pytest.mark.parametrize(
        "value", ["", " ", "a3857", "@r1", "@m1", "@l1", "@a", "@ax", "nine", "0", "-1"]
    )
    def test_an_artist_ref(self, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
        h = _harness(monkeypatch)
        result, sent = h.run(*_GET, f"--artist-ref={value}", "--json")
        error = json_error(result)
        assert error["code"] == "invalid_argument"
        assert error["message"] == (
            "--artist-ref takes one artist ref or ID, such as @a3857 or 3857 "
            f'("{value}" given).'
        )
        assert sent == []

    @pytest.mark.parametrize(
        "flag",
        [
            ["--limit", "5"],
            ["--page", "2"],
            ["--after", "2:100"],
            ["--sort", "year"],
            ["--sort", "year", "--desc"],
        ],
    )
    def test_a_page_flag_with_distinct(
        self, monkeypatch: pytest.MonkeyPatch, flag: list[str]
    ) -> None:
        h = _harness(monkeypatch)
        result, sent = h.run(*_GET, "--distinct", "release", *flag)
        assert (
            "--distinct reads the whole collection, so it takes no --limit"
            in text_error(result)
        )
        assert sent == []

    @pytest.mark.parametrize(
        ("other", "names"),
        [
            (["--count-by", "year"], "--count-by and --distinct"),
            (["--duplicates", "master"], "--distinct and --duplicates"),
            (["--random"], "--distinct and --random"),
        ],
    )
    def test_two_views(
        self, monkeypatch: pytest.MonkeyPatch, other: list[str], names: str
    ) -> None:
        h = _harness(monkeypatch)
        result, sent = h.run(*_GET, "--distinct", "release", *other)
        assert f"{names} each replace the listing" in text_error(result)
        assert sent == []

    @pytest.mark.parametrize(
        ("argv", "message"),
        [
            (["--release-type", "all", "--after", "2:100"], "--after only continues"),
            (["--release-type", "all", "--max-requests", "5"], "--max-requests caps"),
            (["--release-type", "official", "--page", "2"], "--page is not available"),
            (["--artist-ref", "3857", "--page", "2"], "--page is not available"),
            (["--value", "--distinct", "release"], "--value takes no other"),
            (["--distinct", "release", "--top", "3"], "--top needs --count-by"),
        ],
    )
    def test_the_scan_rules(
        self, monkeypatch: pytest.MonkeyPatch, argv: list[str], message: str
    ) -> None:
        h = _harness(monkeypatch)
        result, sent = h.run(*_GET, *argv)
        assert message in text_error(result)
        assert sent == []

    @pytest.mark.parametrize(
        "argv", [["--distinct", "label"], ["--release-type", "bootleg"]]
    )
    def test_an_unknown_choice_is_a_usage_error(
        self, monkeypatch: pytest.MonkeyPatch, argv: list[str]
    ) -> None:
        h = _harness(monkeypatch)
        result, sent = h.run(*_GET, *argv)
        assert result.exit_code == 2
        assert sent == []
