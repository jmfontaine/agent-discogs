"""Tests for the evidence `get release -v` takes from the release's own
response: the companies and their roles, and the full-size image URLs of
the `--json` document."""

from __future__ import annotations

import json
from typing import Any

import pytest
from click.testing import CliRunner

from agent_discogs import cli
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
