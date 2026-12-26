"""Tests for the refs a `get` noun corrects instead of reading: a typed ref
missing its `@`, and a master given to a noun that takes a release. Each
fails that ref with `invalid_argument` and sends nothing for it."""

from __future__ import annotations

import json

import httpx2
import pytest
from click.testing import CliRunner, Result

from agent_discogs.cli import cli
from tests.conftest import _FakeAPI, json_error, text_error

_VERSIONS = (
    "List its releases with 'agent-discogs get versions @m3719' and pass one "
    "release ref."
)


def _respond(path: str, _params: dict[str, str]) -> object:
    """Release N and master N exist; a seller's inventory is one empty page."""
    if path.endswith("/inventory"):
        return {"pagination": {"page": 1, "pages": 1, "items": 0}, "listings": []}
    if path.startswith("/lists/"):
        return {"list_id": 123, "name": "Pressings", "items": []}
    if path.startswith(("/releases/", "/masters/")):
        n = int(path.rsplit("/", 1)[1])
        return {"id": n, "title": f"T{n}", "tracklist": []}
    return httpx2.Response(404, json={"message": "Not found."})


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> _FakeAPI:
    monkeypatch.setenv("DISCOGS_TOKEN", "test-token")
    return _FakeAPI(monkeypatch, _respond)


def _run(*args: str) -> Result:
    return CliRunner().invoke(cli, list(args))


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (
            ["get", "master", "m3719"],
            "m3719 is missing the @ of a ref: use @m3719 with 'get master'.",
        ),
        (
            ["get", "versions", "r847868"],
            "r847868 is missing the @ of a ref: use @r847868 with 'get versions'.",
        ),
        (
            ["get", "owned", "m3719"],
            "m3719 is missing the @ of a ref: use @m3719 with 'get owned'.",
        ),
        (
            ["get", "release", "a3857"],
            (
                "a3857 is missing the @ of a ref, and @a3857 is an artist, not "
                "a release. Use a release ref or ID with 'get release'."
            ),
        ),
        (
            ["tracks", "m3719"],
            (
                "m3719 is missing the @ of a ref, and @m3719 is a master, not a "
                f"release. {_VERSIONS}"
            ),
        ),
        (
            ["tracks", "@m3719"],
            f"@m3719 is a master, not a release. {_VERSIONS}",
        ),
        (
            ["get", "tracklist", "@m3719"],
            f"@m3719 is a master, not a release. {_VERSIONS}",
        ),
        (
            ["price", "@m3719"],
            f"@m3719 is a master, not a release. {_VERSIONS}",
        ),
    ],
)
def test_suggestion_and_no_request(
    api: _FakeAPI, argv: list[str], message: str
) -> None:
    result = _run(*argv)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert text_error(result) == f"✗ {message}\n"

    result = _run(*argv, "--json")
    assert json_error(result) == {"code": "invalid_argument", "message": message}
    assert api.sends == []


@pytest.mark.parametrize(
    ("ref", "message"),
    [
        ("x123", "Invalid ref format: x123. Use @r12345 style or a numeric ID."),
        ("rr123", "Invalid ref format: rr123. Use @r12345 style or a numeric ID."),
        ("r12a", "Invalid ref format: r12a. Use @r12345 style or a numeric ID."),
        ("r", "Invalid ref format: r. Use @r12345 style or a numeric ID."),
        ("R123", "Invalid ref format: R123. Use @r12345 style or a numeric ID."),
        (
            "@x123",
            (
                "Invalid ref prefix in @x123. Valid prefixes: @a (artist), @r "
                "(release), @m (master), @l (label)."
            ),
        ),
        ("@r12a", "Invalid ref @r12a. Expected format: @a12345 (prefix + numeric ID)."),
        # Not ASCII digits: no suggestion, and no int() of a superscript.
        ("r²", "Invalid ref format: r². Use @r12345 style or a numeric ID."),
    ],
)
def test_malformed_refs_get_no_suggestion(
    api: _FakeAPI, ref: str, message: str
) -> None:
    result = _run("get", "release", ref, "--json")
    assert json_error(result) == {"code": "invalid_argument", "message": message}
    assert api.sends == []


def test_mixed_refs_run_their_valid_neighbours(api: _FakeAPI) -> None:
    result = _run("tracks", "r1", "@r2", "m3719", "3", "--json")
    assert result.exit_code == 1
    documents = json.loads(result.stdout)
    assert [d["ref"] for d in documents] == ["r1", "@r2", "m3719", "@r3"]
    assert documents[0]["error"] == {
        "code": "invalid_argument",
        "message": "r1 is missing the @ of a ref: use @r1 with 'get tracklist'.",
    }
    assert documents[1] == {"ref": "@r2", "title": "T2"}
    assert documents[2]["error"]["message"].endswith(_VERSIONS)
    assert documents[3] == {"ref": "@r3", "title": "T3"}
    # Master 3719 is never read as release 3719.
    assert [path for path, _ in api.sends] == ["/releases/2", "/releases/3"]


@pytest.mark.parametrize(
    ("argv", "path"),
    [
        (["get", "release", "847868"], "/releases/847868"),
        (["get", "master", "3719"], "/masters/3719"),
        (["get", "list", "123"], "/lists/123"),
        (["get", "inventory", "r123"], "/users/r123/inventory"),
        (["get", "inventory", "m3719"], "/users/m3719/inventory"),
    ],
)
def test_ids_and_usernames_are_kept(api: _FakeAPI, argv: list[str], path: str) -> None:
    result = _run(*argv, "--json")
    assert result.exit_code == 0, result.output
    assert [p for p, _ in api.sends] == [path]


def test_a_label_missing_its_at_fails_alone_under_year(api: _FakeAPI) -> None:
    """The label checks before any request take `l647` for the label it
    names, so `--year` does not fail the whole command."""
    result = _run("get", "releases", "@l281", "l647", "--year", "1999", "--json")
    assert result.exit_code == 1
    documents = json.loads(result.stdout)
    assert len(documents) == 2
    assert documents[1] == {
        "ref": "l647",
        "error": {
            "code": "invalid_argument",
            "message": "l647 is missing the @ of a ref: use @l647 with 'get releases'.",
        },
    }
    assert [p for p, _ in api.sends] == ["/labels/281/releases"]


@pytest.mark.parametrize("flag", [["--max-requests", "5"], ["--after", "2:5"]])
def test_a_label_missing_its_at_fails_with_its_scan_flags(
    api: _FakeAPI, flag: list[str]
) -> None:
    """A `--year` scan flag on `l647` does not hide its correction."""
    result = _run("get", "releases", "l647", "--year", "1999", *flag, "--json")
    assert result.exit_code == 1
    assert json_error(result)["message"] == (
        "l647 is missing the @ of a ref: use @l647 with 'get releases'."
    )
    assert api.sends == []


@pytest.mark.parametrize("flag", [["--role", "Main"], ["--sort", "year"]])
def test_a_label_missing_its_at_leaves_artist_flags_alone(
    api: _FakeAPI, flag: list[str]
) -> None:
    """`l647` is no label ref to the label-only checks: the artist's
    `--role` or `--sort` still run, and `l647` fails alone."""
    result = _run("get", "releases", "@a3857", "l647", *flag, "--json")
    assert result.exit_code == 1
    documents = json.loads(result.stdout)
    assert len(documents) == 2
    assert documents[1]["ref"] == "l647"
    assert documents[1]["error"]["message"].startswith("l647 is missing the @")
    assert [p for p, _ in api.sends] == ["/artists/3857/releases"]


def test_a_list_takes_no_ref_suggestion(api: _FakeAPI) -> None:
    result = _run("get", "list", "r123", "--json")
    assert json_error(result)["message"] == (
        "get list takes a list id, a plain number such as 123 ('r123' given): "
        "lists have no ref prefix."
    )
    assert api.sends == []
