"""Tests for the collection read by a caller that is no CLI command: the
listing and views of `collection_reads`, the value, and which releases and
masters the user owns; and for the CLI showing the same for the same
requests."""

from __future__ import annotations

import dataclasses
import gc
import json
import random
import weakref
from collections.abc import Callable
from typing import Any

import pytest
from click.testing import CliRunner
from discogs_sdk import RateLimitError

from agent_discogs import account
from agent_discogs.account import UserRequiredError
from agent_discogs.batch import Answer, run_batch
from agent_discogs.cli import cli
from agent_discogs.client import Invocation
from agent_discogs.collection import (
    CollectionChangedError,
    MasterCopies,
    copies,
    field_values,
    folders_of,
    master_copies,
    ownership_of,
    valuation,
)
from agent_discogs.collection_reads import (
    read_counts,
    read_groups,
    read_records,
    read_sample,
)
from agent_discogs.entities import read_artist
from agent_discogs.pagination import PageResult, ScanStop
from agent_discogs.refs import Target
from tests.conftest import (
    _FIELDS,
    _FOLDER_LIST,
    _RECORDS,
    _USER,
    _VALUE_PATH,
    _Account,
    _Collection,
    _FakeAPI,
    _folder,
    _paths,
    fake,
)

_IDENTITY = "/oauth/identity"
_NO_VIEW: Any = "all"
_LISTING = PageResult(
    items=[fake(id=3, type="release")], page=1, total_items=1, total_pages=1
)


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch) -> Callable[..., _FakeAPI]:
    """Discogs as the user `me` sees it, over the collection given."""

    def _serve(world: _Collection | _Account | None = None) -> _FakeAPI:
        monkeypatch.setenv("DISCOGS_TOKEN", "fake")
        return _FakeAPI(monkeypatch, world or _Collection())

    return _serve


def _fresh() -> Invocation:
    return Invocation(cache_scope="no_cache")


def _cli(api: _FakeAPI, *argv: str) -> tuple[dict[str, Any], list[Any]]:
    """The document of `--fresh get collection ... --json --full`, whose
    records are Discogs' own, and what it sent."""
    api.sends.clear()
    command = ["--fresh", "get", "collection", *argv, "--json", "--full"]
    result = CliRunner().invoke(cli, command)
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout), list(api.sends)


def _copies(records: Any) -> list[int]:
    return [r["instance_id"] if isinstance(r, dict) else r.instance_id for r in records]


class TestTheCliShowsWhatTheOperationReads:
    @pytest.mark.parametrize(
        ("asked", "argv", "folder"),
        [
            ({"page": 2}, ["--page=2"], 0),
            ({"sort": "added", "desc": True}, ["--sort=added", "--desc"], 0),
            ({"folder": "uncategorized"}, ["--folder=uncategorized"], 1),
            ({"filters": {"style": "tech*"}}, ["--style=tech*"], 0),
            (
                {"filters": {"style": "techno"}, "folder": "Uncategorized"},
                ["--style=techno", "--folder=Uncategorized"],
                1,
            ),
            (
                {"filters": {"artist-ref": "@a4242"}, "max_requests": 2},
                ["--artist-ref=@a4242", "--max-requests=2"],
                0,
            ),
        ],
    )
    def test_a_page(
        self,
        serve: Callable[..., _FakeAPI],
        asked: dict[str, Any],
        argv: list[str],
        folder: int,
    ) -> None:
        api = serve()
        with _fresh() as invocation:
            found = read_records(invocation, limit=5, **asked)
        sent = list(api.sends)
        assert _folder(folder) in _paths(sent)
        assert found.username == "me"
        assert len(found.page.items) == 5

        document, cli_sent = _cli(api, "--limit=5", *argv)
        assert _copies(document["results"]) == _copies(found.page.items)
        cursor = document["pagination"].get("next_cursor")
        assert cursor == found.page.next_cursor
        assert cli_sent == sent

    def test_the_counts(self, serve: Callable[..., _FakeAPI]) -> None:
        api = serve()
        with _fresh() as invocation:
            found = read_counts(invocation, "decade", filters={"format": "Vinyl"})
        sent = list(api.sends)
        assert _paths(sent) == [_IDENTITY, *[_RECORDS] * 3]
        groups = [(g.value, g.count) for g in found.counts.groups]
        assert groups == [("2000s", 238), ("1990s", 12)]
        assert found.read.complete

        api.sends.clear()
        argv = "--fresh get collection --count-by decade --format Vinyl --json"
        result = CliRunner().invoke(cli, argv.split())
        shown = json.loads(result.stdout)["counts"]
        assert [(g["value"], g["count"]) for g in shown] == groups
        assert api.sends == sent

    @pytest.mark.parametrize("view", ["distinct", "duplicates"])
    @pytest.mark.parametrize("kind", ["release", "master"])
    def test_the_groups(
        self, serve: Callable[..., _FakeAPI], view: Any, kind: str
    ) -> None:
        api = serve()
        with _fresh() as invocation:
            found = read_groups(invocation, kind, view=view)
        sent = list(api.sends)
        document, cli_sent = _cli(api, f"--{view}={kind}")
        assert [group.ref for group in found.found.groups] == [
            group["ref"] for group in document["groups"]
        ]
        # Every copy is kept, with its own grades, notes and folder.
        records = [r for group in found.found.groups for r in group.records]
        assert _copies(records) == _copies(
            r for group in document["groups"] for r in group["instances"]
        )
        assert cli_sent == sent

    def test_the_value(self, serve: Callable[..., _FakeAPI]) -> None:
        api = serve()
        with _fresh() as invocation:
            found = valuation(invocation)
            sent = list(api.sends)
            assert _paths(sent) == [_IDENTITY, _USER, _VALUE_PATH]
            assert (found.currency, found.amounts()["maximum"]) == ("EUR", 1250.0)
            # Already read: showing it sends nothing.
            assert api.sends == sent
        document, cli_sent = _cli(api, "--value")
        assert document["value"]["maximum"] == found.record.maximum
        assert cli_sent == sent


class TestWhatIsAskedFor:
    """The folder list and the fields list are one request each, for a caller
    that names what a record holds by id."""

    def test_neither(self, serve: Callable[..., _FakeAPI]) -> None:
        api = serve()
        with _fresh() as invocation:
            found = read_records(invocation)
        assert (found.folders, found.fields) == ({}, None)
        assert _paths(api.sends) == [_IDENTITY, _RECORDS]

    def test_both_name_a_copys_folder_grade_and_note(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        api = serve()
        with _fresh() as invocation:
            found = read_records(invocation, names=True, fields=True)
        assert _paths(api.sends) == [_IDENTITY, _FOLDER_LIST, _FIELDS, _RECORDS]
        copy = found.page.items[3]
        assert folders_of(found.folders, [copy]) == ["Vinyl"]
        assert found.fields is not None
        assert field_values(copy, found.fields) == {
            "Media Condition": "VG+",
            "Notes": "Shelf A3",
        }

    def test_once_per_invocation(self, serve: Callable[..., _FakeAPI]) -> None:
        api = serve()
        with _fresh() as invocation:
            for _ in range(2):
                read_records(invocation, names=True, fields=True)
        assert _paths(api.sends) == [
            _IDENTITY,
            _FOLDER_LIST,
            _FIELDS,
            _RECORDS,
            _RECORDS,
        ]


class TestSample:
    def _draw(self, monkeypatch: pytest.MonkeyPatch, *positions: int) -> None:
        monkeypatch.setattr(random, "sample", lambda _all, _count: list(positions))

    def test_only_the_pages_that_hold_a_pick(
        self, serve: Callable[..., _FakeAPI], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        api = serve()
        self._draw(monkeypatch, 249, 201)
        with _fresh() as invocation:
            found = read_sample(invocation, 2)
        sent = list(api.sends)
        assert _copies(found.records) == [10_201, 10_249]
        assert (found.population, found.read) == (250, None)
        assert [p["page"] for path, p in sent if path == _RECORDS] == ["1", "3"]
        document, cli_sent = _cli(api, "--random=2")
        assert _copies(document["results"]) == [10_201, 10_249]
        assert cli_sent == sent

    def test_a_filter_reads_the_whole_folder(
        self, serve: Callable[..., _FakeAPI], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        api = serve()
        self._draw(monkeypatch, 11, 0)
        with _fresh() as invocation:
            found = read_sample(invocation, 2, filters={"style": "Techno"})
        assert _copies(found.records) == [10_005, 10_249]
        assert found.population == 12
        assert found.read is not None
        assert found.read.records_read == 250
        assert _paths(api.sends) == [_IDENTITY, *[_RECORDS] * 3]

    def test_a_short_page_is_no_draw(
        self, serve: Callable[..., _FakeAPI], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world = _Collection()

        def respond(path: str, params: dict[str, str]) -> object:
            answer: Any = world(path, params)
            if params.get("page") == "3":
                answer["releases"].pop()
            return answer

        serve()._respond = respond
        self._draw(monkeypatch, 249)
        with _fresh() as invocation, pytest.raises(CollectionChangedError):
            read_sample(invocation, 1)


class TestStopsShort:
    def test_a_cap_before_the_first_record(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        api = serve()
        filters = {"style": "Techno"}
        with _fresh() as invocation:
            listing = read_records(
                invocation, filters=filters, folder="Vinyl", max_requests=1
            )
        assert (listing.page.items, listing.page.total_items) == ([], None)
        assert listing.page.next_cursor == "1:0"
        assert listing.page.stop == ScanStop("max_requests", max_requests=1)
        with _fresh() as invocation:
            counted = read_counts(invocation, "year", max_requests=1)
        assert counted.counts.records == 0
        assert counted.read.total_records is None
        assert counted.read.stop == ScanStop("max_requests", max_requests=1)
        assert _paths(api.sends) == [_IDENTITY] * 2

    def test_a_cap_an_earlier_read_spent(self, serve: Callable[..., _FakeAPI]) -> None:
        """The cap counts every request of the invocation, so nothing is left
        for this one, not even for the username."""
        api = serve(_Account())
        with _fresh() as invocation:
            read_artist(invocation, 1)
            sent = list(api.sends)
            found = read_counts(invocation, "year", max_requests=1)
        assert found.username is None
        assert found.read.stop == ScanStop("max_requests", max_requests=1)
        assert len(sent) == 1
        assert api.sends == sent

    @pytest.mark.parametrize(
        ("world", "cap", "reason"),
        [
            (_Collection(), 3, "max_requests"),
            (_Collection(throttle=("page:3",)), None, "rate_limited"),
            (_Collection(odd={150: _Collection.record(10)}), None, "listing_changed"),
        ],
    )
    def test_a_partial_count_says_so(
        self,
        serve: Callable[..., _FakeAPI],
        world: _Collection,
        cap: int | None,
        reason: str,
    ) -> None:
        serve(world)
        with _fresh() as invocation:
            found = read_counts(invocation, "style", max_requests=cap)
        assert not found.read.complete
        assert found.read.stop is not None
        assert found.read.stop.reason == reason
        read = 199 if reason == "listing_changed" else 200
        assert (found.counts.records, found.read.total_records) == (read, 250)

    def test_a_429_with_nothing_read_is_a_failure(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        serve(_Collection(throttle=("page:1",)))
        with _fresh() as invocation, pytest.raises(RateLimitError):
            read_counts(invocation, "style")


class TestRejectedBeforeAnyRequest:
    @pytest.mark.parametrize(
        ("read", "message"),
        [
            (lambda i: valuation(i, folder="Vinyl"), "values the whole collection"),
            (lambda i: valuation(i, filters={"year": "1"}), "whole collection"),
            (lambda i: read_records(i, folder=" "), "folder name is blank"),
            (lambda i: read_records(i, filters={"year": ""}), "year to filter by is"),
            (lambda i: read_records(i, filters={"color": "red"}), "filter color"),
            (
                lambda i: read_records(i, filters={"release-type": "odd"}),
                "unknown release type 'odd'",
            ),
            (lambda i: read_records(i, filters={"artist-ref": "x"}), "one artist"),
            (lambda i: read_records(i, sort="price"), "unknown sort key 'price'"),
            (lambda i: read_records(i, after="1:0"), "this one goes by page"),
            (
                lambda i: read_records(i, filters={"year": "1"}, page=2),
                "from a cursor, not by page",
            ),
            (lambda i: read_records(i, max_requests=5), "a request cap is for"),
            (lambda i: read_sample(i, 3, max_requests=5), "a request cap is for"),
            (lambda i: read_counts(i, "year", max_requests=0), "must be 1 or more"),
            (lambda i: read_counts(i, "price"), "unknown key 'price'"),
            (lambda i: read_groups(i, "artist"), "cannot group copies by 'artist'"),
            (lambda i: read_groups(i, "master", view=_NO_VIEW), "unknown view 'all'"),
            (lambda i: read_sample(i, 0), "cannot draw 0 records"),
            (lambda i: read_sample(i, 101), "cannot draw 101 records"),
        ],
    )
    def test_what_no_collection_read_takes(
        self,
        serve: Callable[..., _FakeAPI],
        read: Callable[[Invocation], object],
        message: str,
    ) -> None:
        api = serve()
        with Invocation() as invocation, pytest.raises(ValueError, match=message):
            read(invocation)
        assert api.sends == []

    @pytest.mark.parametrize(
        "read",
        [
            read_records,
            valuation,
            lambda i: read_counts(i, "year"),
            lambda i: read_groups(i, "release"),
            lambda i: read_sample(i, 1),
            lambda i: copies(i, 3, folders=False),
            lambda i: master_copies(i, 77, folders=False),
        ],
    )
    def test_without_a_user(
        self,
        serve: Callable[..., _FakeAPI],
        monkeypatch: pytest.MonkeyPatch,
        read: Callable[[Invocation], object],
    ) -> None:
        api = serve()
        monkeypatch.delenv("DISCOGS_TOKEN")
        with Invocation() as invocation, pytest.raises(UserRequiredError):
            read(invocation)
        assert api.sends == []


class TestOwned:
    """Release 3 is owned twice, release 2 once, both pressings of master 77."""

    def test_releases_and_masters_share_what_an_invocation_read(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        api = serve(_Account())
        with _fresh() as invocation:
            owned = copies(invocation, 3, folders=True)
            assert (owned.count, owned.folders) == (2, ["Vinyl", "Uncategorized"])
            for master_id, expected in ((77, 3), (88, 0), (77, 3)):
                found = master_copies(invocation, master_id, folders=True)
                assert found.owned == expected
        assert _paths(api.sends) == [
            _IDENTITY,
            "/users/me/collection/releases/3",
            _FOLDER_LIST,
            *[_RECORDS] * 3,
        ]

    def test_the_cli_answers_the_same_for_the_same_requests(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        api = serve(_Account())

        def read(target: Target) -> Answer[MasterCopies]:
            found = master_copies(invocation, target.id, folders=True)
            return Answer(found)

        with _fresh() as invocation:
            inputs = [(1, "@m77"), (2, "@m88")]
            found = [o.result for o in run_batch(invocation, "owned", inputs, read)]
        sent = list(api.sends)
        api.sends.clear()
        argv = "--fresh get owned @m77 @m88 --json"
        result = CliRunner().invoke(cli, argv.split())
        shown = json.loads(result.stdout)
        assert [master["owned"] for master in shown] == [3, 0]
        assert [answer.owned for answer in found if answer] == [3, 0]
        assert api.sends == sent

    def test_not_found_in_a_part_is_unknown(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        serve(_Account(throttle=("collection:2",)))
        with _fresh() as invocation:
            # Two of its three copies are on the page read.
            assert master_copies(invocation, 77, folders=False).owned == 2
            missing = master_copies(invocation, 88, folders=False)
            marks = ownership_of(invocation, _LISTING, max_requests=None)
        assert missing.owned is None
        assert missing.ownership.stop is not None
        assert missing.ownership.stop.reason == "rate_limited"
        assert marks is not None
        assert (marks.owned(3), marks.owned(4)) == (1, None)

    def test_the_counts_of_a_page_do_not_answer_for_a_master(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """A read that kept no record is made again for one that needs them,
        and the other way round one read serves both."""
        api = serve(_Account())
        with _fresh() as invocation:
            for expected in (3, 6):
                marks = ownership_of(invocation, _LISTING, max_requests=None)
                assert marks is not None
                assert marks.owned(3) == 2
                assert _paths(api.sends).count(_RECORDS) == expected
                assert master_copies(invocation, 77, folders=False).owned == 3
                assert _paths(api.sends).count(_RECORDS) == 6

    def test_a_read_its_cap_stopped_is_made_again(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        serve(_Account())
        with _fresh() as invocation:
            capped = ownership_of(invocation, _LISTING, max_requests=2)
            assert capped is not None
            assert (capped.owned(3), capped.owned(4)) == (1, None)
            whole = ownership_of(invocation, _LISTING, max_requests=None)
            assert whole is not None
            assert (whole.owned(3), whole.owned(4)) == (2, 0)

    def test_a_spent_cap_takes_back_no_answer(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """The same check again, with nothing left of its cap, and one that
        reads less than the first, answer with what is known."""
        api = serve(_Account())
        with _fresh() as invocation:
            for _ in range(2):
                marks = ownership_of(invocation, _LISTING, max_requests=2)
                assert marks is not None
                assert marks.owned(3) == 1
            assert _paths(api.sends) == [_IDENTITY, _RECORDS]
            # One more page would only be the first again.
            assert ownership_of(invocation, _LISTING, max_requests=3) == marks
            assert len(api.sends) == 2
            # A master needs records, which that read kept none of.
            with invocation.client().request_budget(1) as budget:
                assert master_copies(invocation, 77, folders=False).owned == 2
                assert budget.remaining == 0
                assert master_copies(invocation, 77, folders=False).owned == 2

    def test_a_part_with_records_and_the_whole_without_answer_side_by_side(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        world = _Account()
        api = serve(world)
        with _fresh() as invocation:
            ownership_of(invocation, _LISTING, max_requests=None)
            world.throttle = ("collection:2",)
            for master_id, owned in ((77, 2), (88, None)):
                found = master_copies(invocation, master_id, folders=False)
                assert found.owned == owned
            assert _paths(api.sends) == [_IDENTITY, *[_RECORDS] * 5]
            marks = ownership_of(invocation, _LISTING, max_requests=None)
            assert marks is not None
            assert (marks.owned(3), marks.owned(4)) == (2, 0)

    def test_a_429_on_a_second_read_is_the_reason_the_first_stays_partial(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        world = _Account()
        api = serve(world)
        with _fresh() as invocation:
            ownership_of(invocation, _LISTING, max_requests=2)
            world.throttle = ("collection:1",)
            for _ in range(2):
                marks = ownership_of(invocation, _LISTING, max_requests=None)
                assert marks is not None
                assert marks.owned(3) == 1
                assert marks.stop == ScanStop("rate_limited", retry_after=30)
            assert len(api.sends) == 3

    def test_a_429_met_by_a_master_check_is_not_asked_about_again(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """The counts got further, so they answer, with the 429 as the
        reason."""
        world = _Account()
        api = serve(world)
        with _fresh() as invocation:
            ownership_of(invocation, _LISTING, max_requests=3)
            world.throttle = ("collection:2",)
            assert master_copies(invocation, 77, folders=False).owned == 2
            sent = len(api.sends)
            marks = ownership_of(invocation, _LISTING, max_requests=None)
            assert marks is not None
            assert marks.records_read == 200
            assert marks.stop == ScanStop("rate_limited", retry_after=30)
            assert len(api.sends) == sent

    def test_counts_alone_do_not_spare_a_master_a_read_after_a_429(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """A master needs records, so it reads once more; what that read got
        answers every later master."""
        api = serve(_Account(throttle=("collection:2",)))
        with _fresh() as invocation:
            for _ in range(2):
                marks = ownership_of(invocation, _LISTING, max_requests=None)
                assert marks is not None
                assert marks.owned(3) == 1
            assert _paths(api.sends) == [_IDENTITY, *[_RECORDS] * 2]
            for master_id, owned in ((77, 2), (88, None), (77, 2)):
                found = master_copies(invocation, master_id, folders=False)
                assert found.owned == owned
            assert _paths(api.sends) == [_IDENTITY, *[_RECORDS] * 4]

    def test_a_429_that_left_nothing_read_answers_a_master_too(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        api = serve(_Account(throttle=("collection:1",)))
        with _fresh() as invocation:
            ownership_of(invocation, _LISTING, max_requests=None)
            sent = len(api.sends)
            assert master_copies(invocation, 77, folders=False).owned is None
            assert len(api.sends) == sent

    def test_reads_that_get_no_further_are_released(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """Each check under a spent budget reads again, and an invocation
        holds the records of the furthest read alone."""
        serve(_Account())
        read: list[weakref.ref[Any]] = []

        def check(budget: int | None) -> int | None:
            if budget is None:
                found = master_copies(invocation, 77, folders=False)
            else:
                with invocation.client().request_budget(budget):
                    found = master_copies(invocation, 77, folders=False)
            read.extend(weakref.ref(record) for record in found.ownership.records)
            return found.owned

        def held() -> int:
            gc.collect()
            return len({id(record) for ref in read if (record := ref())})

        with _fresh() as invocation:
            account.username(invocation)
            assert [check(1) for _ in range(5)] == [2] * 5
            assert held() == 100
            # The counts of the whole do not keep a part's records twice, nor
            # stop a master's read from getting further.
            assert ownership_of(invocation, _LISTING, max_requests=None) is not None
            assert check(1) == 2
            assert held() == 100
            assert check(2) == 3
            assert held() == 200
            assert check(1) == 3  # gets less far than what is known
            assert held() == 200
            assert check(None) == 3
            assert held() == 250
            marks = ownership_of(invocation, _LISTING, max_requests=None)
            assert marks is not None
            assert (marks.owned(3), marks.owned(4)) == (2, 0)

    def test_a_429_met_by_the_counts_holds_for_a_masters_part(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """The master has records to answer with, so it does not ask again."""
        api = serve(_Account(throttle=("collection:3",)))
        with _fresh() as invocation:
            with invocation.client().request_budget(2):
                assert master_copies(invocation, 77, folders=False).owned == 2
            ownership_of(invocation, _LISTING, max_requests=None)
            sent = len(api.sends)
            found = master_copies(invocation, 77, folders=False)
            assert found.owned == 2
            assert found.ownership.stop == ScanStop("rate_limited", retry_after=30)
            assert len(api.sends) == sent

    def test_the_newer_of_two_whole_reads_answers(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """The collection shrank to its first 50 records between them."""
        world = _Account()
        api = serve(world)
        with _fresh() as invocation:
            ownership_of(invocation, _LISTING, max_requests=None)
            world.size = 50
            assert master_copies(invocation, 77, folders=False).owned == 2
            sent = len(api.sends)
            marks = ownership_of(invocation, _LISTING, max_requests=None)
            assert marks is not None
            assert (marks.owned(3), marks.records_read) == (1, 50)
            assert len(api.sends) == sent

    def test_whole_counts_answer_after_a_masters_part(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """The counts got further than the records, which stay a part."""
        api = serve(_Account())
        with _fresh() as invocation:
            with invocation.client().request_budget(2):
                assert master_copies(invocation, 88, folders=False).owned is None
            for _ in range(2):
                marks = ownership_of(invocation, _LISTING, max_requests=None)
                assert marks is not None
                assert (marks.owned(3), marks.owned(4)) == (2, 0)
            assert _paths(api.sends) == [_IDENTITY, *[_RECORDS] * 4]
            assert master_copies(invocation, 88, folders=False).owned == 0
            assert _paths(api.sends).count(_RECORDS) == 7

    def test_a_later_cap_does_not_hide_the_429_of_the_counts(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        api = serve(_Account(throttle=("collection:3",)))
        with _fresh() as invocation:
            ownership_of(invocation, _LISTING, max_requests=None)
            with invocation.client().request_budget(1):
                assert master_copies(invocation, 77, folders=False).owned == 2
            sent = len(api.sends)
            marks = ownership_of(invocation, _LISTING, max_requests=None)
            assert marks is not None
            assert marks.records_read == 200
            assert marks.stop == ScanStop("rate_limited", retry_after=30)
            assert len(api.sends) == sent

    @pytest.mark.parametrize(
        ("cap", "known", "unknown", "stop"),
        [
            (None, 2, 0, None),
            (2, 1, None, ScanStop("rate_limited", retry_after=5)),
        ],
    )
    def test_a_listings_429_leaves_what_is_known(
        self,
        serve: Callable[..., _FakeAPI],
        cap: int | None,
        known: int,
        unknown: int | None,
        stop: ScanStop | None,
    ) -> None:
        """Nothing is sent after it, and the next listing asks as before."""
        api = serve(_Account())
        stopped = dataclasses.replace(
            _LISTING, stop=ScanStop("rate_limited", retry_after=5)
        )
        with _fresh() as invocation:
            ownership_of(invocation, _LISTING, max_requests=cap)
            sent = len(api.sends)
            marks = ownership_of(invocation, stopped, max_requests=None)
            assert marks is not None
            assert (marks.owned(3), marks.owned(4)) == (known, unknown)
            assert marks.stop == stop
            assert len(api.sends) == sent
            later = ownership_of(invocation, _LISTING, max_requests=None)
            assert later is not None
            assert (later.owned(3), later.owned(4)) == (2, 0)

    def test_the_429_of_a_listing_says_nothing_of_the_next(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        api = serve(_Account())
        stopped = dataclasses.replace(
            _LISTING, stop=ScanStop("rate_limited", retry_after=30)
        )
        with _fresh() as invocation:
            unknown = ownership_of(invocation, stopped, max_requests=None)
            assert unknown is not None
            assert unknown.owned(3) is None
            assert api.sends == []
            known = ownership_of(invocation, _LISTING, max_requests=None)
            assert known is not None
            assert known.owned(3) == 2

    def test_a_folder_list_refused_to_a_master_is_asked_for_again(
        self, serve: Callable[..., _FakeAPI]
    ) -> None:
        """`master_copies()` goes on without the names; a folder read cannot."""
        world = _Account(throttle=("folders",))
        serve(world)
        with _fresh() as invocation:
            found = master_copies(invocation, 77, folders=True)
            assert found.releases == [
                (2, 1, ["folder 1"]),
                (3, 2, ["folder 5", "folder 1"]),
            ]
            with pytest.raises(RateLimitError):
                read_records(invocation, folder="All")
            # Neither that failure nor a read that names no folder makes the
            # next check ask, and fail, for them.
            read_records(invocation)
            owned = copies(invocation, 3, folders=True)
            assert owned.folders == ["folder 5", "folder 1"]
            world.throttle = ()
            assert read_records(invocation, folder="All").page.total_items == 250
