"""CLI tests for `backup collection`, `backup wantlist` and `backup all`: what
each file holds, what is sent to Discogs, and that a read or a write that fails
leaves no file. `test_cli_backup_lists.py` covers the lists."""

from __future__ import annotations

import errno
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import httpx2
import pytest
from click.testing import CliRunner

import agent_discogs.backups as backups_module
from agent_discogs.cli import cli
from tests.conftest import (
    REPO_ROOT,
    BackupAccount,
    _FakeAPI,
    _too_many,
    backup,
    only_file,
    text_error,
)

COPIES = "/users/me/collection/folders/0/releases"
FOLDERS = "/users/me/collection/folders"
FIELDS = "/users/me/collection/fields"
WANTS = "/users/me/wants"
LISTS = "/users/me/lists"
IDENTITY = "/oauth/identity"

Account = tuple[BackupAccount, _FakeAPI]

# Pressing details as Discogs sends them, with what a backup leaves out: images.
_INFO = {
    "id": 7,
    "title": "Café Bleu",
    "year": 1984,
    "master_id": 60,
    "artists": [{"id": 3, "name": "The Style Council", "anv": "TSC", "join": ","}],
    "labels": [{"id": 9, "name": "Polydor", "catno": "TSCLP 1"}],
    "formats": [
        {"name": "Vinyl", "qty": "1", "descriptions": ["LP"], "text": "Gatefold"}
    ],
    "genres": ["Pop"],
    "styles": ["Sophisti-pop"],
    "thumb": "https://img/7.jpg",
    "cover_image": "https://img/7-big.jpg",
}
_RELEASE = {
    "title": "Café Bleu",
    "artists": [
        {
            "id": 3,
            "name": "The Style Council",
            "name_variation": "TSC",
            "join": ",",
        }
    ],
    "labels": [{"id": 9, "name": "Polydor", "catalog_number": "TSCLP 1"}],
    "formats": [
        {
            "name": "Vinyl",
            "quantity": "1",
            "descriptions": ["LP"],
            "text": "Gatefold",
        }
    ],
    "year": 1984,
    "master_id": 60,
    "genres": ["Pop"],
    "styles": ["Sophisti-pop"],
}
_NO_DETAILS = {
    "title": None,
    "artists": [],
    "labels": [],
    "formats": [],
    "year": None,
    "master_id": None,
    "genres": [],
    "styles": [],
}
_GRADES = ["Mint (M)", "Very Good Plus (VG+)", "Fair (F)"]


def files(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir()) if directory.exists() else []


def paths(api: _FakeAPI) -> list[str]:
    return [path for path, _ in api.sends]


@pytest.fixture
def populated(backup_account: Account) -> Account:
    """Two copies of one pressing, graded differently, among 150; an empty folder
    and unused custom fields; a rated want with a multiline note among 120; a
    list."""
    account, _ = backup_account
    account.folders += [{"id": 5, "name": "Jazz"}, {"id": 8, "name": "Empty"}]
    account.fields = [
        {"id": 1, "name": "Media Condition", "type": "dropdown", "position": 1}
        | {"public": True, "options": _GRADES},
        {"id": 2, "name": "Sleeve Condition", "type": "dropdown", "position": 2}
        | {"public": True, "options": ["Generic", *_GRADES]},
        {"id": 3, "name": "Notes", "type": "textarea", "position": 3}
        | {"public": True, "lines": 3},
        {"id": 4, "name": "Paid with", "type": "dropdown", "position": 5}
        | {"public": False, "options": ["Cash", "Card", "Barter"]},
        {"id": 6, "name": "History", "type": "textarea", "position": 4}
        | {"public": False, "lines": 8},
        {"id": 7, "name": "Provenance", "type": "textarea", "position": 6}
        | {"public": False, "lines": 2},
    ]
    account.copies = [account.copy(n, 2000 + n) for n in range(100, 250)]
    account.copies[3] = account.copy(
        103,
        folder_id=5,
        rating=4,
        date_added="2015-11-30T10:54:13-08:00",
        basic_information=_INFO,
        notes=[
            {"field_id": 1, "value": "Very Good Plus (VG+)"},
            {"field_id": 2, "value": "Generic"},
            {"field_id": 3, "value": "Skips on B2.\n\n\tSigned: “Paul” 😀"},
            {"field_id": 7, "value": "From Ann.\nAsk her first!"},
        ],
    )
    account.copies[120] = account.copy(
        220,
        basic_information=_INFO,
        notes=[{"field_id": 1, "value": "Fair (F)"}],
    )
    account.wants = [{"id": 4000 + n, "rating": 0} for n in range(120)]
    account.wants[110] = {
        "id": 4110,
        "rating": 5,
        "notes": "Sealed only.\r\nNo reissue!",
        "basic_information": _INFO | {"id": 4110},
        "lowest_price": 12.5,
        "num_for_sale": 3,
    }
    account.lists = [account.list_of(21, "Pressings", ("release", 7, "Mine"))]
    return backup_account


def test_collection_keeps_each_copy_and_every_definition(
    populated: Account, tmp_path: Path
) -> None:
    account, api = populated
    out = tmp_path / "out"
    result = backup(out, "collection")
    assert result.exit_code == 0, result.output
    (path,) = out.iterdir()
    assert re.fullmatch(r"discogs-collection-\d{4}-\d\d-\d\dT\d{6}Z\.json", path.name)
    assert result.stdout == f"Collection: 150 copies saved to {path}\n"
    # Only what the collection needs, whatever the wantlist and lists hold.
    assert paths(api) == [IDENTITY, FOLDERS, FIELDS, COPIES, COPIES]
    assert all(params.keys() <= {"page", "per_page"} for _, params in api.sends)

    document = json.loads(path.read_text(encoding="utf-8"))
    head = [document[k] for k in ("backup_type", "format_version", "username", "count")]
    assert head == ["collection", 1, "me", 150]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", document["created_at"])
    assert document["folders"] == [
        {"id": 0, "name": "All"},
        {"id": 1, "name": "Uncategorized"},
        {"id": 5, "name": "Jazz"},
        {"id": 8, "name": "Empty"},
    ]
    assert document["fields"] == [
        {"lines": None, "options": None, **field} for field in account.fields
    ]
    copies = document["copies"]
    assert [c["instance_id"] for c in copies] == list(range(100, 250))
    assert copies[3] == {
        "instance_id": 103,
        "release_id": 7,
        "folder_id": 5,
        "date_added": "2015-11-30T10:54:13-08:00",
        "rating": 4,
        "field_values": account.copies[3]["notes"],
        "release": _RELEASE,
    }
    assert copies[120]["release_id"] == 7
    assert copies[120]["field_values"] == [{"field_id": 1, "value": "Fair (F)"}]
    assert copies[0] == {
        "instance_id": 100,
        "release_id": 2100,
        "folder_id": 1,
        "date_added": None,
        "rating": 0,
        "field_values": [],
        "release": _NO_DETAILS,
    }
    # Readable by a person too, and without images or the token.
    text = path.read_text(encoding="utf-8")
    assert "Café Bleu" in text
    assert "https://img" not in text
    assert "fake" not in text


def test_an_empty_collection_still_saves_its_folders_and_fields(
    populated: Account, tmp_path: Path
) -> None:
    account, _ = populated
    account.copies = []
    result = backup(tmp_path / "out", "collection")
    assert "Collection: 0 copies saved to " in result.stdout
    document = only_file(tmp_path / "out")
    assert (document["count"], document["copies"]) == (0, [])
    assert [f["name"] for f in document["folders"]][-1] == "Empty"
    assert document["fields"][3]["options"] == ["Cash", "Card", "Barter"]
    assert document["fields"][3]["public"] is False
    assert document["fields"][4]["lines"] == 8


def test_wantlist_keeps_notes_and_ratings_but_no_prices(
    populated: Account, tmp_path: Path
) -> None:
    _, api = populated
    result = backup(tmp_path / "out", "wantlist")
    assert result.stdout.startswith("Wantlist: 120 wants saved to ")
    assert paths(api) == [IDENTITY, WANTS, WANTS]
    document = only_file(tmp_path / "out")
    assert (document["backup_type"], document["count"]) == ("wantlist", 120)
    assert [w["release_id"] for w in document["wants"]] == list(range(4000, 4120))
    assert document["wants"][110] == {
        "release_id": 4110,
        "rating": 5,
        "notes": "Sealed only.\r\nNo reissue!",
        "release": _RELEASE,
    }
    assert document["wants"][0]["notes"] is None
    text = json.dumps(document)
    assert "price" not in text
    assert "sale" not in text


def test_a_value_utf8_cannot_hold_is_kept(
    backup_account: Account, tmp_path: Path
) -> None:
    account, _ = backup_account
    account.wants = [{"id": 1, "notes": "half \ud83d a pair"}]
    # As JSON writes it: an escape, which the reader turns back into the value.
    body = json.dumps(account.page("wants", account.wants, 1)).encode()
    account.answers[WANTS] = httpx2.Response(200, content=body)
    assert backup(tmp_path / "out", "wantlist").exit_code == 0
    assert only_file(tmp_path / "out")["wants"][0]["notes"] == "half \ud83d a pair"


def test_a_backup_reads_past_stale_pages_and_keeps_earlier_files(
    populated: Account, tmp_path: Path
) -> None:
    account, api = populated
    out = tmp_path / "out"
    assert backup(out, "all").exit_code == 0
    earlier = {p: p.read_bytes() for p in out.iterdir()}
    # Now cached: the pages a backup reads, as they are before the change.
    for noun in ("collection", "wantlist", "lists"):
        argv = ["get", noun, "--limit", "100", "--json", "--full"]
        assert CliRunner().invoke(cli, argv).exit_code == 0
    assert CliRunner().invoke(cli, ["get", "list", "21"]).exit_code == 0
    account.copies[0]["notes"] = [{"field_id": 3, "value": "New note"}]
    del account.copies[149]
    account.wants[0]["notes"] = "New want note"
    account.lists[0]["items"][0]["comment"] = "New comment"
    before = len(api.sends)
    result = backup(out, "all")
    assert result.exit_code == 0, result.output
    # Each file under a name of its own, even within the same second.
    assert len(api.sends) - before == 9
    new = [p for p in out.iterdir() if p not in earlier]
    documents = {
        d["backup_type"]: d for d in (json.loads(p.read_text("utf-8")) for p in new)
    }
    assert len(new) == len(documents) == 3
    assert documents["collection"]["count"] == 149
    note = documents["collection"]["copies"][0]["field_values"][0]["value"]
    assert note == "New note"
    assert documents["wantlist"]["wants"][0]["notes"] == "New want note"
    assert documents["lists"]["lists"][0]["items"][0]["comment"] == "New comment"
    assert {p: p.read_bytes() for p in earlier} == earlier


@pytest.mark.parametrize("path", [FOLDERS, FIELDS])
def test_no_collection_file_without_its_definitions(
    populated: Account, tmp_path: Path, path: str
) -> None:
    account, _ = populated
    account.answers[path] = httpx2.Response(500, json={"message": "Oops"})
    error = text_error(backup(tmp_path / "one", "collection"))
    assert error.startswith("✗ API error (500): Oops\n")
    assert files(tmp_path / "one") == []

    result = backup(tmp_path / "all", "all")
    assert result.exit_code == 1
    assert result.stdout.startswith("Collection: not saved\n✗ API error (500): Oops\n")
    assert "Wantlist: 120 wants saved to " in result.stdout
    assert "Lists: 1 list saved to " in result.stdout
    assert [f.split("-")[1] for f in files(tmp_path / "all")] == ["lists", "wantlist"]


_RERUN = "\n  Nothing was saved. Run the backup again.\n"


@pytest.mark.parametrize(
    ("page", "change", "message"),
    [
        (
            2,
            {"total": 151},
            "The number of copies changed from 150 to 151 while they were read.",
        ),
        (
            1,
            {"total": 140},
            "The number of copies changed from 140 to 150 while they were read.",
        ),
        (2, {"rows": "first"}, "Discogs sent the copy with ID 100 twice."),
        (2, {"rows": "short"}, "Discogs counts 150 copies but sent 149."),
        (2, {"rows": "unnamed"}, "Discogs sent a copy without its ID."),
        (1, {"rows": "uncounted"}, "Discogs did not say how many copies there are."),
        (
            2,
            {"rows": "folder"},
            (
                "The copy with ID 249 is in folder 77, which is not "
                "in the list of folders."
            ),
        ),
        (
            2,
            {"rows": "field"},
            (
                "The copy with ID 249 has a value for field 77, which "
                "is not in the list of custom fields."
            ),
        ),
    ],
)
def test_pages_that_are_not_one_whole_collection_save_nothing(
    populated: Account, tmp_path: Path, page: int, change: dict[str, Any], message: str
) -> None:
    account, _ = populated
    rows = list(account.copies)
    match change.get("rows"):
        case "first":
            rows[149] = rows[0]
        case "short":
            rows = rows[:149]
        case "unnamed":
            rows[149] = {"id": 7}
        case "folder":
            rows[149] = account.copy(249, folder_id=77)
        case "field":
            rows[149] = account.copy(249, notes=[{"field_id": 77, "value": "x"}])
    body = account.page("releases", rows, page, total=change.get("total", 150))
    if change.get("rows") == "uncounted":
        del body["pagination"]["items"]
    account.answers[(COPIES, page)] = body
    error = text_error(backup(tmp_path / "out", "collection"))
    assert error.startswith(f"✗ {message}{_RERUN}")
    assert files(tmp_path / "out") == []


def test_a_want_repeated_on_another_page_saves_nothing(
    populated: Account, tmp_path: Path
) -> None:
    account, _ = populated
    account.wants[119] = account.wants[0]
    error = text_error(backup(tmp_path / "out", "wantlist"))
    assert error.startswith(f"✗ Discogs sent the want with ID 4000 twice.{_RERUN}")


@pytest.mark.parametrize("sent", [{}, {"folders": [{"id": 0, "name": "All"}]}])
def test_folders_without_the_permanent_ones_are_incomplete(
    backup_account: Account, tmp_path: Path, sent: dict[str, object]
) -> None:
    account, _ = backup_account
    account.answers[FOLDERS] = sent
    error = text_error(backup(tmp_path / "out", "collection"))
    assert error.startswith(f"✗ Discogs did not send all the folders.{_RERUN}")
    assert files(tmp_path / "out") == []


@pytest.mark.parametrize("kind", ["collection", "wantlist"])
def test_a_rate_limit_on_a_late_page_saves_nothing(
    populated: Account, tmp_path: Path, kind: str
) -> None:
    account, _ = populated
    account.answers[({"collection": COPIES, "wantlist": WANTS}[kind], 2)] = _too_many()
    error = text_error(backup(tmp_path / "out", kind))
    assert error.startswith("✗ Rate limit exceeded")
    assert "Retry in 30s." in error
    assert files(tmp_path / "out") == []


def test_an_interruption_saves_nothing_more(
    populated: Account, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, api = populated
    respond = api._respond

    def _interrupted(path: str, params: dict[str, str]) -> object:
        if path == WANTS and params["page"] == "2":
            raise KeyboardInterrupt
        return respond(path, params)

    monkeypatch.setattr(api, "_respond", _interrupted)
    result = backup(tmp_path / "out", "all")
    assert result.exit_code == 130
    assert result.stdout.startswith("Collection: 150 copies saved to ")
    assert [f.split("-")[1] for f in files(tmp_path / "out")] == ["collection"]


def test_a_directory_it_cannot_make_is_refused_before_any_request(
    populated: Account, tmp_path: Path
) -> None:
    _, api = populated
    file = tmp_path / "file"
    file.write_text("mine", encoding="utf-8")
    for kind in ("collection", "all"):
        error = text_error(backup(file, kind))
        assert error == (
            f"✗ Cannot write a backup in {file}: {os.strerror(errno.EEXIST)}\n"
            "  Nothing was saved. Check the directory, its permissions and the "
            "free space.\n"
        )
    assert api.sends == []
    assert file.read_text(encoding="utf-8") == "mine"


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0, reason="no mode refuses the user"
)
def test_a_directory_that_takes_no_file_is_refused_before_any_request(
    populated: Account, tmp_path: Path
) -> None:
    _, api = populated
    out = tmp_path / "out"
    out.mkdir(0o500)
    error = text_error(backup(out, "all"))
    reason = os.strerror(errno.EACCES)
    assert error.startswith(f"✗ Cannot write a backup in {out}: {reason}\n")
    assert api.sends == []


def test_a_file_system_without_a_safe_step_is_refused_before_any_request(
    populated: Account, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, api = populated
    out = tmp_path / "out"
    assert backup(out, "all").exit_code == 0
    earlier = {path: path.read_bytes() for path in out.iterdir()}
    api.sends.clear()

    def _unsupported(*_: object) -> None:
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(Path, "hardlink_to", _unsupported)
    monkeypatch.setattr(sys, "platform", "sunos5")  # no exclusive rename known
    error = text_error(backup(out, "all"))
    assert error.startswith(
        f"✗ Cannot write a backup in {out}: its file system cannot add a finished "
        "file without a risk to the others; use a directory on another one\n"
    )
    assert api.sends == []
    assert {path: path.read_bytes() for path in out.iterdir()} == earlier


def test_a_file_that_cannot_be_written_is_a_failed_backup(
    populated: Account, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, api = populated
    out = tmp_path / "out"
    fsync, calls = os.fsync, []

    def _full(fd: int) -> None:
        calls.append(fd)
        if len(calls) == 2:
            raise OSError(28, "No space left on device")
        fsync(fd)

    monkeypatch.setattr(os, "fsync", _full)
    result = backup(out, "all")
    assert result.exit_code == 1
    assert (
        "Wantlist: not saved\n"
        f"✗ Cannot write a backup in {out}: No space left on device\n"
        "  Nothing was saved. Check the directory, its permissions and the free "
        "space.\n"
        "Lists: 1 list saved to "
    ) in result.stdout
    assert len(api.sends) == 9
    assert [f.split("-")[1] for f in files(out)] == ["collection", "lists"]


def test_all_reports_each_backup(populated: Account, tmp_path: Path) -> None:
    _, api = populated
    out = tmp_path / "out"
    result = backup(out, "all")
    assert result.exit_code == 0, result.output
    collection, lists, wantlist = (out / name for name in files(out))
    assert result.stdout == (
        f"Collection: 150 copies saved to {collection}\n"
        f"Wantlist: 120 wants saved to {wantlist}\n"
        f"Lists: 1 list saved to {lists}\n"
    )
    # The username once, for all three.
    assert paths(api) == [
        *(IDENTITY, FOLDERS, FIELDS, COPIES, COPIES),
        *(WANTS, WANTS),
        *(LISTS, "/lists/21"),
    ]


@pytest.mark.usefixtures("backup_account")
def test_all_of_an_empty_account(tmp_path: Path) -> None:
    result = backup(tmp_path / "out", "all")
    assert result.exit_code == 0, result.output
    assert [line.split(" saved")[0] for line in result.stdout.splitlines()] == [
        "Collection: 0 copies",
        "Wantlist: 0 wants",
        "Lists: 0 lists",
    ]
    assert len(files(tmp_path / "out")) == 3


@pytest.mark.parametrize("failing", [{COPIES}, {WANTS}, {LISTS}, {IDENTITY}])
def test_all_keeps_the_backups_that_succeed(
    populated: Account, tmp_path: Path, failing: set[str]
) -> None:
    account, _ = populated
    account.answers.update(dict.fromkeys(failing, _too_many()))
    failed = [
        name
        for name, path in (
            ("collection", COPIES),
            ("wantlist", WANTS),
            ("lists", LISTS),
        )
        if path in failing or failing == {IDENTITY}
    ]
    result = backup(tmp_path / "out", "all")
    assert result.exit_code == 1
    for name in ("collection", "wantlist", "lists"):
        missing = (
            f"{name.capitalize()}: not saved\n✗ Rate limit exceeded" in result.stdout
        )
        assert missing is (name in failed)
    kept = {"collection", "wantlist", "lists"} - set(failed)
    assert {f.split("-")[1] for f in files(tmp_path / "out")} == kept


@pytest.mark.parametrize(
    "kind", [["collection"], ["wantlist"], ["lists"], ["list", "21"], ["all"]]
)
@pytest.mark.parametrize("mode", ["none", "consumer", "cached"])
def test_what_no_backup_can_do_is_refused_before_any_request(
    populated: Account,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: list[str],
    mode: str,
) -> None:
    _, api = populated
    out = tmp_path / "out"
    argv = ["backup", *kind, "--output", str(out)]
    if mode == "cached":
        expected = (
            "✗ backup reads everything from Discogs, so it cannot run under "
            "--cached. Run it without --cached.\n"
        )
        argv = ["--cached", *argv]
    else:
        monkeypatch.delenv("DISCOGS_TOKEN")
        expected = "✗ backup reads your own Discogs account, but no credentials are"
        if mode == "consumer":
            monkeypatch.setenv("DISCOGS_CONSUMER_KEY", "k")
            monkeypatch.setenv("DISCOGS_CONSUMER_SECRET", "s")
            expected = "✗ backup reads your own Discogs account, but a consumer key"
    assert text_error(CliRunner().invoke(cli, argv)).startswith(expected)
    assert api.sends == []
    assert not out.exists()


def test_the_output_directory_is_required(
    populated: Account, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, api = populated
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli, ["backup", "all"])
    assert result.exit_code == 2
    assert "--output" in result.stderr
    # An unset variable of a scheduled job, not the current directory.
    result = CliRunner().invoke(cli, ["backup", "all", "--output", " "])
    assert text_error(result) == "✗ --output needs a directory (' ' given).\n"
    assert api.sends == []


@pytest.mark.usefixtures("populated")
def test_two_backups_in_one_second_are_two_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    moment = backups_module.datetime(2026, 3, 4, 5, 6, 7, tzinfo=backups_module.UTC)
    monkeypatch.setattr(backups_module, "_now", lambda: moment)
    for _ in range(2):
        assert backup(tmp_path / "out", "wantlist").exit_code == 0
    assert files(tmp_path / "out") == [
        "discogs-wantlist-2026-03-04T050607Z-2.json",
        "discogs-wantlist-2026-03-04T050607Z.json",
    ]


def _guide() -> str:
    """The part of the user guide about what `backup all` covers."""
    text = (REPO_ROOT / "docs" / "backups.md").read_text(encoding="utf-8")
    return text.partition("## What backup all covers")[2].partition("\n## ")[0]


@pytest.mark.parametrize("source", ["help", "guide"])
def test_what_all_covers_and_leaves_out_is_said(source: str) -> None:
    helped = CliRunner().invoke(cli, ["backup", "all", "--help"]).stdout
    shown = " ".join((helped if source == "help" else _guide()).lower().split())
    for said in (
        "your collection, your wantlist and",
        "not a full account backup",
        "ratings",
        "reviews",
        "submissions",
        "contributions",
        "inventory",
        "orders",
        "settings",
        "profile",
        "prices",
        "valuations",
    ):
        assert said in shown.replace("*", "")
