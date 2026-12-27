"""CLI tests for `backup lists` and `backup list ID...`: the lists, their items
and the order of both, which lists are fetched, and the lists that are not the
user's own."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest
from click.testing import CliRunner

from agent_discogs.cli import cli
from tests.conftest import (
    BackupAccount,
    _FakeAPI,
    _too_many,
    backup,
    only_file,
    text_error,
)

IDENTITY = "/oauth/identity"
LISTS = "/users/me/lists"

Account = tuple[BackupAccount, _FakeAPI]


def files(directory: Path) -> list[Path]:
    return sorted(directory.iterdir()) if directory.exists() else []


@pytest.fixture
def lists(backup_account: Account) -> Account:
    """120 lists on two index pages: 21 is private and mixes item types, one of
    them there twice, 22 has its name, and 115 is empty."""
    account, _ = backup_account
    account.lists = [account.list_of(n, f"List {n}") for n in range(1, 121)]
    account.lists[20] = account.list_of(
        21,
        "Pressings",
        ("release", 7, "Best one.\n\nLoud."),
        ("artist", 3, ""),
        ("master", 60, "The album"),
        ("label", 9, None),
        ("release", 7, "Again"),
        public=False,
        description="What I look for:\r\n[b]originals[/b]",
        created_ts="2016-05-31T10:36:30-07:00",
        modified_ts="2016-05-31T13:46:12-07:00",
    )
    account.lists[21] = account.list_of(22, "Pressings", ("release", 8, ""))
    return backup_account


# List 21 in a backup.
_PRESSINGS = {
    "id": 21,
    "name": "Pressings",
    "description": "What I look for:\r\n[b]originals[/b]",
    "public": False,
    "created_at": "2016-05-31T10:36:30-07:00",
    "modified_at": "2016-05-31T13:46:12-07:00",
    "items": [
        {"type": "release", "id": 7, "display_title": "release 7"}
        | {"comment": "Best one.\n\nLoud."},
        {"type": "artist", "id": 3, "display_title": "artist 3", "comment": ""},
        {"type": "master", "id": 60, "display_title": "master 60"}
        | {"comment": "The album"},
        {"type": "label", "id": 9, "display_title": "label 9", "comment": None},
        {"type": "release", "id": 7, "display_title": "release 7", "comment": "Again"},
    ],
}


def test_all_lists_in_one_file(lists: Account, tmp_path: Path) -> None:
    _, api = lists
    result = backup(tmp_path / "out", "lists")
    assert result.exit_code == 0, result.output
    (path,) = files(tmp_path / "out")
    assert result.stdout == f"Lists: 120 lists saved to {path}\n"
    assert path.name.startswith("discogs-lists-2")
    document = only_file(tmp_path / "out")
    assert (document["backup_type"], document["scope"]) == ("lists", "all")
    assert document["count"] == 120
    assert "requested_ids" not in document
    saved = document["lists"]
    assert isinstance(saved, list)
    assert [found["id"] for found in saved] == list(range(1, 121))
    assert saved[20] == _PRESSINGS
    assert saved[21]["name"] == "Pressings"
    assert saved[114]["items"] == []
    assert [path for path, _ in api.sends] == [
        *(IDENTITY, LISTS, LISTS),
        *(f"/lists/{n}" for n in range(1, 121)),
    ]


@pytest.mark.usefixtures("backup_account")
def test_no_lists(tmp_path: Path) -> None:
    result = backup(tmp_path / "out", "lists")
    assert result.stdout.startswith("Lists: 0 lists saved to ")
    document = only_file(tmp_path / "out")
    assert (document["scope"], document["count"], document["lists"]) == ("all", 0, [])


@pytest.mark.parametrize(
    ("typed", "ids", "said"),
    [
        (["21"], [21], "1 list"),
        # In the order given, each once.
        (["115", "21", "0115"], [115, 21], "2 lists"),
    ],
)
def test_selected_lists(
    lists: Account, tmp_path: Path, typed: list[str], ids: list[int], said: str
) -> None:
    _, api = lists
    result = backup(tmp_path / "out", "list", *typed)
    assert result.exit_code == 0, result.output
    (path,) = files(tmp_path / "out")
    assert result.stdout == f"Selected lists: {said} saved to {path}\n"
    assert path.name.startswith("discogs-lists-selection-2")
    document = only_file(tmp_path / "out")
    assert (document["backup_type"], document["scope"]) == ("lists", "selection")
    assert (document["requested_ids"], document["count"]) == (ids, len(ids))
    saved = document["lists"]
    assert isinstance(saved, list)
    assert [found["id"] for found in saved] == ids
    assert _PRESSINGS in saved
    sent = [path for path, _ in api.sends]
    assert sent == [IDENTITY, LISTS, LISTS, *(f"/lists/{n}" for n in ids)]


def test_a_selection_of_every_list_is_still_a_selection(
    lists: Account, tmp_path: Path
) -> None:
    account, _ = lists
    account.lists = account.lists[20:22]
    backup(tmp_path / "out", "list", "21", "22")
    document = only_file(tmp_path / "out")
    assert (document["scope"], document["requested_ids"]) == ("selection", [21, 22])


@pytest.mark.parametrize(
    "typed", ["Pressings", "@r21", "-1", "0", "", "٢١", "9" * 5000]
)
def test_only_a_plain_number_names_a_list(
    lists: Account, tmp_path: Path, typed: str
) -> None:
    _, api = lists
    argv = ["backup", "list", "--output", str(tmp_path / "out"), "--", "21", typed]
    error = text_error(CliRunner().invoke(cli, argv))
    assert error.startswith("✗ backup list takes list IDs, plain numbers such as 123 ")
    assert "agent-discogs get lists shows yours." in error
    assert api.sends == []
    assert files(tmp_path / "out") == []


@pytest.mark.parametrize(
    ("typed", "message"),
    [
        (["999"], "List 999 is not one of your own lists"),
        (["21", "999", "998"], "Lists 999 and 998 are not among your own lists"),
    ],
)
def test_a_list_that_is_not_the_users_own_is_never_fetched(
    lists: Account, tmp_path: Path, typed: list[str], message: str
) -> None:
    account, api = lists
    # Another user's list, which Discogs would send.
    account.answers["/lists/999"] = account.list_of(999, "Theirs", ("release", 7, ""))
    error = text_error(backup(tmp_path / "out", "list", *typed))
    assert error.startswith(
        f"✗ {message}, so nothing was saved. agent-discogs --fresh get lists shows "
        "them.\n"
    )
    assert [path for path, _ in api.sends] == [IDENTITY, LISTS, LISTS]
    assert files(tmp_path / "out") == []


@pytest.mark.parametrize("kind", [["lists"], ["list", "21", "121"]])
def test_a_backup_reads_past_a_stale_index_and_stale_items(
    lists: Account, tmp_path: Path, kind: list[str]
) -> None:
    account, _ = lists
    out = tmp_path / "out"
    assert backup(out, "lists").exit_code == 0
    assert backup(out, "list", "21", "22").exit_code == 0
    earlier = {path: path.read_bytes() for path in files(out)}
    # Now cached: both pages of the index, and the items of two lists.
    pages = [["--limit", "100", "--page", page, "--json"] for page in ("1", "2")]
    cached = [*(["lists", *page] for page in pages), ["list", "21"], ["list", "22"]]
    for argv in cached:
        assert CliRunner().invoke(cli, ["get", *argv]).exit_code == 0
    # List 22 is gone, 121 is new, and 21 has other items.
    del account.lists[21]
    items = [("release", 7, "Changed"), ("master", 61, "New")]
    account.lists[20] = account.list_of(21, "Renamed", *items)
    account.lists.append(account.list_of(121, "New", ("artist", 4, "")))
    # The cache still answers with what was there before.
    for argv in cached:
        assert CliRunner().invoke(cli, ["--cached", "get", *argv]).exit_code == 0
    stale = CliRunner().invoke(cli, ["--cached", "get", "list", "21"])
    assert "Best one." in stale.stdout

    result = backup(out, *kind)
    assert result.exit_code == 0, result.output
    (path,) = (path for path in files(out) if path not in earlier)
    saved = {row["id"]: row for row in json.loads(path.read_text("utf-8"))["lists"]}
    every = [*range(1, 22), *range(23, 122)]
    assert list(saved) == (every if kind == ["lists"] else [21, 121])
    assert saved[21]["name"] == "Renamed"
    assert [(row["id"], row["comment"]) for row in saved[21]["items"]] == [
        (7, "Changed"),
        (61, "New"),
    ]
    assert [row["id"] for row in saved[121]["items"]] == [4]
    assert {path: path.read_bytes() for path in earlier} == earlier


def test_an_id_on_two_index_pages_saves_nothing(lists: Account, tmp_path: Path) -> None:
    account, api = lists
    rows = [*account.index]
    rows[110] = rows[4]
    account.answers[(LISTS, 2)] = account.page("lists", rows, 2)
    error = text_error(backup(tmp_path / "out", "lists"))
    assert error.startswith("✗ Discogs sent the list with ID 5 twice.\n")
    assert len(api.sends) == 3
    assert files(tmp_path / "out") == []


@pytest.mark.parametrize("kind", [["lists"], ["list", "21", "22"]])
@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (_too_many(), "✗ Rate limit exceeded"),
        (httpx2.Response(404, json={"message": "gone"}), "✗ List 22 not found."),
        (httpx2.Response(200, json={"items": []}), "✗ "),
        ({"list_id": 21, "name": "x", "items": []}, "✗ Discogs sent list 21 for list"),
        ({"list_id": 22, "name": "x"}, "✗ Discogs sent list 22 without its items.\n"),
    ],
)
def test_one_list_that_cannot_be_read_saves_nothing(
    lists: Account,
    tmp_path: Path,
    kind: list[str],
    answer: object,
    message: str,
) -> None:
    account, _ = lists
    account.answers["/lists/22"] = answer
    assert text_error(backup(tmp_path / "out", *kind)).startswith(message)
    assert files(tmp_path / "out") == []
