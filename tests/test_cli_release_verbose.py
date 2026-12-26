"""Tests for the evidence `get release -v` takes from the release's own
response: the companies and their roles, and the full-size image URLs of
the `--json` document; and for `--include`, which picks parts of it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from agent_discogs import client as client_module
from agent_discogs.cli import cli
from tests.conftest import _FakeAPI


def _company(
    role: str | None, name: str | None, company_id: int | None = None, catno: str = ""
) -> dict[str, Any]:
    company = {
        "entity_type": "17",
        "entity_type_name": role,
        "name": name,
        "catno": catno,
        "resource_url": "https://api.discogs.com/labels/1",
    }
    return company if company_id is None else {**company, "id": company_id}


def _image(name: str, **fields: object) -> dict[str, Any]:
    return {
        "type": "primary",
        "uri": f"https://img/{name}.jpg",
        "uri150": f"https://img/{name}-150.jpg",
        "resource_url": f"https://img/{name}-resource.jpg",
        "width": 600,
        "height": 591,
        **fields,
    }


# Releases 1 and 2 share a barcode and a catalog number, not the plant.
_RELEASES: dict[int, dict[str, Any]] = {
    1: {
        "companies": [
            _company("Pressed By", "Specialty Records Corporation", 27576, "SRC 1"),
            _company("Copyright (c)", "Nothing Records", 647),
            _company("Glass Mastered At", "Specialty Records Corporation", 27576),
        ],
        "images": [
            _image("front"),
            _image("label", type="secondary", width=599, height=600),
        ],
        "notes": "Recorded at [l647].",
        "extraartists": [{"id": 20661, "name": "Flood", "role": "Producer"}],
    },
    2: {"companies": [_company("Pressed By", "Allied Record Company", 56025)]},
    # What Discogs may leave out or send blank.
    3: {
        "companies": [
            _company("Pressed By", "Evil\x1b[31m\nPlant"),
            _company(None, "No Role Ltd.", 5),
            _company("Mastered At", None, 6),
            _company("Lacquer Cut At", "", None, "CUT-1"),
        ],
        "images": [
            {"type": "secondary", "uri": "", "uri150": "https://img/small.jpg"},
            {"uri": "https://img/bare.jpg"},
            _image("no-size", width=None, height=None),
        ],
    },
    4: {"companies": None},
    5: {"companies": [], "images": []},
}


def _release(path: str, _params: dict[str, str]) -> object:
    release_id = int(path.removeprefix("/releases/"))
    return {
        "id": release_id,
        "title": "Album",
        "labels": [{"id": 647, "name": "Nothing Records", "catno": "92346-2"}],
        "identifiers": [{"type": "Barcode", "value": "765449234620"}],
        "tracklist": [{"position": "1", "title": "Song", "duration": "4:30"}],
        **_RELEASES[release_id],
    }


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> _FakeAPI:
    return _FakeAPI(monkeypatch, _release)


def _get(*argv: str) -> str:
    result = CliRunner().invoke(cli, ["get", "release", *argv])
    assert result.exit_code == 0, result.output
    return result.stdout


def _companies(text: str) -> list[str]:
    """The lines of the `Companies:` section, header and blank line left out."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("Companies:"))
    return lines[start + 2 :]


def test_text_lists_each_company_role_in_order(api: _FakeAPI) -> None:
    text = _get("@r1", "-v")
    assert _companies(text) == [
        "Pressed By: Specialty Records Corporation [@l27576] (SRC 1)",
        "Copyright (c): Nothing Records [@l647]",
        "Glass Mastered At: Specialty Records Corporation [@l27576]",
    ]
    assert text.index("Identifiers: @r1") < text.index('Companies: @r1 "Album"')
    assert "https://" not in text
    assert [path for path, _ in api.sends] == ["/releases/1"]


@pytest.mark.usefixtures("api")
def test_json_carries_companies_and_full_size_images() -> None:
    document = json.loads(_get("@r1", "-v", "--json"))
    assert document["companies"] == [
        {
            "role": "Pressed By",
            "ref": "@l27576",
            "name": "Specialty Records Corporation",
            "catno": "SRC 1",
        },
        {"role": "Copyright (c)", "ref": "@l647", "name": "Nothing Records"},
        {
            "role": "Glass Mastered At",
            "ref": "@l27576",
            "name": "Specialty Records Corporation",
        },
    ]
    assert document["images"] == [
        {
            "type": "primary",
            "uri": "https://img/front.jpg",
            "width": 600,
            "height": 591,
        },
        {
            "type": "secondary",
            "uri": "https://img/label.jpg",
            "width": 599,
            "height": 600,
        },
    ]


def test_same_barcode_different_plants_costs_one_request_a_release(
    api: _FakeAPI,
) -> None:
    text = _get("@r1", "@r2", "@r1", "-c", "-v")
    # One `Tracks:` summary, and the evidence, per ref.
    assert text.count("Tracks: 1 (4:30)") == 3
    assert "Tracklist:" not in text
    assert text.count("Barcode: 765449234620") == 3
    assert text.count("Pressed By: Specialty Records Corporation") == 2
    assert text.count("Pressed By: Allied Record Company [@l56025]") == 1

    first, second, _ = json.loads(_get("@r1", "@r2", "@r1", "-c", "-v", "--json"))
    assert first["tracks"] == second["tracks"] == "1 (4:30)"
    assert first["identifiers"] == second["identifiers"]
    assert first["companies"][0]["name"] != second["companies"][0]["name"]
    assert len(first["images"]) == 2
    assert "images" not in second
    assert [path for path, _ in api.sends] == ["/releases/1", "/releases/2"]


@pytest.mark.usefixtures("api")
def test_missing_company_and_image_fields_are_left_out() -> None:
    assert _companies(_get("@r3", "-v")) == [
        r"Pressed By: Evil\x1b[31m Plant",
        "No Role Ltd. [@l5]",
        "Mastered At: (no name) [@l6]",
        "Lacquer Cut At: (no name) (CUT-1)",
    ]
    document = json.loads(_get("@r3", "-v", "--json"))
    assert document["companies"] == [
        {"role": "Pressed By", "name": "Evil\x1b[31m\nPlant"},
        {"ref": "@l5", "name": "No Role Ltd."},
        {"role": "Mastered At", "ref": "@l6"},
        {"role": "Lacquer Cut At", "catno": "CUT-1"},
    ]
    # No other URL stands in for a missing `uri`.
    assert document["images"] == [
        {"type": "secondary"},
        {"uri": "https://img/bare.jpg"},
        {"type": "primary", "uri": "https://img/no-size.jpg"},
    ]


@pytest.mark.usefixtures("api")
@pytest.mark.parametrize("ref", ["@r4", "@r5"])
def test_no_companies_and_no_images(ref: str) -> None:
    assert _companies(_get(ref, "-v")) == ["  (no companies listed)"]
    document = json.loads(_get(ref, "-v", "--json"))
    assert "companies" not in document
    assert "images" not in document


@pytest.mark.usefixtures("api")
def test_other_views_are_unchanged() -> None:
    assert "Companies:" not in _get("@r1")
    document = json.loads(_get("@r1", "--json"))
    assert set(document) == {"ref", "title", "labels", "tracklist"}

    full = json.loads(_get("@r1", "--json", "--full"))
    assert full == json.loads(_get("@r1", "--json", "--full", "-v"))
    assert full["companies"][0]["entity_type_name"] == "Pressed By"
    assert full["images"][0]["uri_150"] == "https://img/front-150.jpg"


_GROUPS = ("notes", "credits", "identifiers", "companies", "images")


def _include(*groups: str) -> list[str]:
    return [arg for group in groups for arg in ("--include", group)]


class TestInclude:
    @pytest.mark.usefixtures("api")
    @pytest.mark.parametrize("compact", [[], ["-c"]])
    def test_each_group_is_what_verbose_shows(self, compact: list[str]) -> None:
        base = json.loads(_get("@r1", "--json", *compact))
        verbose = json.loads(_get("@r1", "--json", "-v", *compact))
        assert set(verbose) - set(base) == set(_GROUPS)
        for group in _GROUPS:
            document = json.loads(_get("@r1", "--json", *compact, *_include(group)))
            assert document == {**base, group: verbose[group]}

    @pytest.mark.usefixtures("api")
    def test_two_groups_take_fewer_bytes_than_verbose(self) -> None:
        verbose = _get("@r1", "--json", "-v")
        two = _get("@r1", "--json", *_include("notes", "companies"))
        assert len(two.encode()) < len(verbose.encode())
        full = json.loads(verbose)
        left_out = {"credits", "identifiers", "images"}
        assert json.loads(two) == {k: v for k, v in full.items() if k not in left_out}

    def test_every_group_is_verbose_at_the_same_cost(self, api: _FakeAPI) -> None:
        everything = _include(*reversed(_GROUPS), "notes")
        for argv in (["-v"], everything):
            cold = _get("@r1", "--json", *argv, "--max-requests", "1")
            assert len(api.sends) == 1
            assert _get("@r1", "--json", *argv) == cold
            assert len(api.sends) == 1
            result = CliRunner().invoke(cli, ["cache", "clear"])
            assert result.exit_code == 0, result.output
            api.sends.clear()
        assert _get("@r1", "--json", *everything) == _get("@r1", "--json", "-v")

    @pytest.mark.usefixtures("api")
    def test_a_group_with_nothing_in_it_is_left_out(self) -> None:
        assert _get("@r5", "--json", *_include("companies", "images", "notes")) == _get(
            "@r5", "--json"
        )

    @pytest.mark.parametrize(
        ("argv", "message"),
        [
            (["release", "@r1"], "it needs --json or --jsonl"),
            (["release", "@r1", "-v"], "it needs --json or --jsonl"),
            (["release", "@r1", "--json", "-v"], "does not go with -v:"),
            (["release", "@r1", "--jsonl", "--full"], "does not go with --full:"),
            (
                ["release", "@r1", "--json", "-v", "--full"],
                "Drop -v and --full, or drop --include.",
            ),
            (
                ["master", "@m1", "--json"],
                "--include does not apply to 'get master'",
            ),
            (["collection", "--json"], "--include does not apply to 'get collection'"),
        ],
    )
    def test_rejected_before_a_client_is_built(
        self, monkeypatch: pytest.MonkeyPatch, argv: list[str], message: str
    ) -> None:
        def unbuilt(_invocation: object) -> None:
            pytest.fail("a client was built")

        monkeypatch.setattr(client_module, "_build", unbuilt)
        result = CliRunner().invoke(cli, ["get", *argv, "--include", "notes"])
        assert result.exit_code == 1
        if "--json" in argv or "--jsonl" in argv:
            error = json.loads(result.stdout)["error"]
            assert error["code"] == "invalid_argument"
            assert message in error["message"]
        else:
            assert result.stdout == ""
            assert message in result.stderr

        unknown = CliRunner().invoke(cli, ["get", *argv, "--include", "videos"])
        assert unknown.exit_code == 2
        assert "--include" in unknown.stderr
        assert "videos" in unknown.stderr

    def test_a_failed_ref_keeps_the_others(self, api: _FakeAPI) -> None:
        argv = ["get", "release", "@r1", "@m9", "@r2", *_include("companies")]
        result = CliRunner().invoke(cli, [*argv, "--json"])
        assert result.exit_code == 1
        first, failed, last = json.loads(result.stdout)
        assert len(first["companies"]) == 3
        assert failed["error"]["code"] == "invalid_argument"
        assert last["companies"][0]["name"] == "Allied Record Company"

        result = CliRunner().invoke(cli, [*argv, "--jsonl"])
        assert result.exit_code == 1
        records = [json.loads(line) for line in result.stdout.splitlines()]
        assert [r["kind"] for r in records] == ["result", "error", "result"]
        assert [records[0]["result"], records[2]["result"]] == [first, last]
        assert [path for path, _ in api.sends] == ["/releases/1", "/releases/2"]

    def test_a_run_resumes_with_the_same_groups_only(
        self, api: _FakeAPI, tmp_path: Path
    ) -> None:
        path = tmp_path / "run.jsonl"
        run = ["@r1", "@r2", "--jsonl", "--resume", str(path)]
        _get(*run, *_include("notes", "companies"), "--max-requests", "1")
        saved = path.read_bytes()

        for other in (_include("notes"), [], ["-v"]):
            result = CliRunner().invoke(cli, ["get", "release", *run, *other])
            assert result.exit_code == 1
            assert json.loads(result.stdout)["error"]["code"] == "invalid_argument"
            assert path.read_bytes() == saved
        assert [path for path, _ in api.sends] == ["/releases/1"]

        # Another order, and one given twice, is the same choice.
        rest = _get(*run, *_include("companies", "notes", "companies"))
        assert [json.loads(line)["position"] for line in rest.splitlines()] == [2]
        assert [path for path, _ in api.sends] == ["/releases/1", "/releases/2"]
