"""Tests for `backups`, called by a caller that is no CLI command: what it
returns, what it raises before any request, and an account read with the client
an invocation built and used before."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_discogs import backups
from agent_discogs.account import UserRequiredError
from agent_discogs.backups import Backup, BackupRefusedError
from agent_discogs.client import Invocation
from tests.conftest import BackupAccount, _FakeAPI

Account = tuple[BackupAccount, _FakeAPI]


def test_each_backup_says_what_it_saved(
    backup_account: Account, tmp_path: Path
) -> None:
    account, _ = backup_account
    account.copies = [account.copy(1), account.copy(2)]
    account.lists = [account.list_of(21, "A"), account.list_of(22, "B")]
    with Invocation() as invocation:
        outcomes = list(backups.save_all(invocation, tmp_path))
        chosen = backups.save_lists(invocation, tmp_path, [22])
    assert [(o.kind, o.failure) for o in outcomes] == [
        ("collection", None),
        ("wantlist", None),
        ("lists", None),
    ]
    saved = [o.backup for o in outcomes]
    assert [(b.count, b.selection) for b in saved if b] == [
        (2, False),
        (0, False),
        (2, False),
    ]
    assert chosen == Backup("lists", chosen.path, 1, selection=True)
    assert json.loads(chosen.path.read_text("utf-8"))["requested_ids"] == [22]


def test_a_backup_never_reads_what_the_invocation_cached(
    backup_account: Account, tmp_path: Path
) -> None:
    account, api = backup_account
    account.wants = [{"id": 1, "notes": "old"}]
    with Invocation() as invocation:
        user = invocation.client().users.get("me")
        assert user.wantlist.list(page=1, per_page=100).fetch().items[0].notes == "old"
        account.wants = [{"id": 1, "notes": "new"}]
        saved = backups.save_wantlist(invocation, tmp_path)
    assert json.loads(saved.path.read_text("utf-8"))["wants"][0]["notes"] == "new"
    # And it stores nothing: the next one finds what the first read cached.
    with Invocation() as invocation:
        user = invocation.client().users.get("me")
        assert user.wantlist.list(page=1, per_page=100).fetch().items[0].notes == "old"
    assert len(api.sends) == 3


@pytest.mark.parametrize("save", [backups.save_all, backups.save_collection])
def test_what_refuses_a_backup_is_raised_at_once(
    backup_account: Account,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    save: object,
) -> None:
    _, api = backup_account
    assert callable(save)
    with (
        Invocation(cache_scope="cache_only") as invocation,
        pytest.raises(BackupRefusedError, match="cache_only"),
    ):
        save(invocation, tmp_path / "out")
    monkeypatch.delenv("DISCOGS_TOKEN")
    with Invocation() as invocation, pytest.raises(UserRequiredError):
        save(invocation, tmp_path / "out")
    assert api.sends == []
    assert not (tmp_path / "out").exists()


def test_a_list_id_is_a_positive_number(
    backup_account: Account, tmp_path: Path
) -> None:
    _, api = backup_account
    with Invocation() as invocation:
        for ids in ([], [21, 0]):
            with pytest.raises(BackupRefusedError):
                backups.save_lists(invocation, tmp_path, ids)
    assert api.sends == []
