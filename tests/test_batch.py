"""Tests for `batch.run_batch()`, consumed by a caller that is no CLI command:
the order and kinds of its outcomes, when each input is looked up, and where a
request cap ends it. What the CLI prints of them is in the tests of `get`."""

from __future__ import annotations

import contextlib
import gc
import weakref
from typing import Any

import httpx2
import pytest

from agent_discogs import account
from agent_discogs.account import UserRequiredError
from agent_discogs.batch import Answer, Outcome, run_batch
from agent_discogs.client import Invocation
from agent_discogs.entities import read_artist, read_label
from agent_discogs.errors import Entity
from agent_discogs.refs import Target
from agent_discogs.releases import read_release, read_stats
from tests.conftest import RealSdk, _FakeAPI, _paths


def _discogs(path: str, _params: dict[str, str]) -> object:
    """Release N is `RN`; 404 does not exist and 429 is one request too many."""
    if path == "/oauth/identity":
        return {"id": 7, "username": "me"}
    raw = path.rpartition("/")[-1]
    if raw in ("404", "429"):
        return httpx2.Response(int(raw), json={"message": "no"})
    if path.startswith("/marketplace/stats/"):
        return {"num_for_sale": 3, "lowest_price": None}
    return {"id": int(raw), "title": f"R{raw}", "name": f"A{raw}"}


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> _FakeAPI:
    monkeypatch.setenv("DISCOGS_TOKEN", "fake")
    return _FakeAPI(monkeypatch, _discogs)


def _titles(
    invocation: Invocation, *refs: str, max_requests: int | None = None
) -> contextlib.closing[Any]:
    """A batch over `refs`, each answered by its release's title."""
    batch = run_batch(
        invocation,
        "release",
        enumerate(refs, 1),
        lambda target: Answer(read_release(invocation, target.id).release.title),
        max_requests=max_requests,
    )
    return contextlib.closing(batch)


def _summary(outcome: Outcome[Any]) -> tuple[Any, ...]:
    what = outcome.failure.code if outcome.failure else outcome.result
    return (outcome.position, outcome.ref, outcome.kind, what)


class TestOrder:
    def test_a_mixed_batch_keeps_every_input_in_its_place(self, api: _FakeAPI) -> None:
        refs = ("@r2", "nonsense", "@r429", "@r1", "@r2", "m1", "@a1", "@r404", "7")
        with Invocation() as invocation, _titles(invocation, *refs) as outcomes:
            found = list(outcomes)
        assert [_summary(outcome) for outcome in found] == [
            (1, "@r2", "result", "R2"),
            (2, "nonsense", "error", "invalid_argument"),
            (3, "@r429", "error", "rate_limited"),
            (4, "@r1", "result", "R1"),
            (5, "@r2", "result", "R2"),  # a repeated ref, from the cache
            (6, "m1", "error", "invalid_argument"),
            (7, "@a1", "error", "invalid_argument"),
            (8, "@r404", "error", "not_found"),
            (9, "7", "result", "R7"),
        ]
        assert [outcome.failed for outcome in found] == [
            outcome.kind == "error" for outcome in found
        ]
        # A ref the lookup does not take sends nothing.
        numbers = (2, 429, 1, 404, 7)
        assert _paths(api.sends) == [f"/releases/{n}" for n in numbers]
        failure = found[2].failure
        assert failure is not None
        assert (failure.entity, failure.status) == (Entity("release", "@r429"), 429)

    def test_the_caller_says_which_inputs_and_where_they_stood(
        self, api: _FakeAPI
    ) -> None:
        with Invocation() as invocation:
            batch = run_batch(
                invocation,
                "artist",
                iter([(3, "@a3"), (9, "@a9")]),
                lambda target: Answer(read_artist(invocation, target.id).name),
            )
            assert [(o.position, o.result) for o in batch] == [(3, "A3"), (9, "A9")]
        assert _paths(api.sends) == ["/artists/3", "/artists/9"]

    def test_a_batch_of_every_type_needs_typed_refs(self, api: _FakeAPI) -> None:
        refs = ("@a3", "@r2", "7", "@l404", "nonsense")

        def read(target: Target) -> Answer[str]:
            read_one = read_label if target.type == "label" else read_artist
            if target.type == "release":
                return Answer(read_release(invocation, target.id).release.title)
            return Answer(read_one(invocation, target.id).name)

        with Invocation() as invocation:
            found = list(run_batch(invocation, None, enumerate(refs, 1), read))
        assert [_summary(outcome) for outcome in found] == [
            (1, "@a3", "result", "A3"),
            (2, "@r2", "result", "R2"),
            (3, "7", "error", "invalid_argument"),
            (4, "@l404", "error", "not_found"),
            (5, "nonsense", "error", "invalid_argument"),
        ]
        failure = found[2].failure
        assert failure is not None
        assert "Use a typed ref, such as @r7" in (failure.detail or "")
        assert _paths(api.sends) == ["/artists/3", "/releases/2", "/labels/404"]


class TestIncremental:
    def test_the_next_lookup_waits_for_the_consumer(self, api: _FakeAPI) -> None:
        with Invocation() as invocation, _titles(invocation, "1", "2", "3") as outcomes:
            assert api.sends == []
            for n in (1, 2, 3):
                assert next(outcomes).result == f"R{n}"
                assert len(api.sends) == n

    @pytest.mark.usefixtures("api")
    def test_an_earlier_result_is_not_kept(self) -> None:
        class Heavy:
            pass

        alive: weakref.WeakSet[Heavy] = weakref.WeakSet()

        def read(_target: object) -> Answer[Heavy]:
            gc.collect()
            assert len(alive) == 0
            heavy = Heavy()
            alive.add(heavy)
            return Answer(heavy)

        with Invocation() as invocation:
            inputs = enumerate(["1", "2", "3"], 1)
            for outcome in run_batch(invocation, "release", inputs, read):
                assert outcome.kind == "result", outcome.failure
                assert len(alive) == 1
                del outcome


class TestRejected:
    """What raises for the whole batch, before the first outcome is asked for."""

    @pytest.mark.parametrize(
        ("lookup", "max_requests", "message"),
        [("release", 0, "must be 1 or more"), ("collection", None, "unknown lookup")],
    )
    def test_a_bad_request(
        self, api: _FakeAPI, lookup: str, max_requests: int | None, message: str
    ) -> None:
        with Invocation() as invocation, pytest.raises(ValueError, match=message):
            run_batch(invocation, lookup, [(1, "1")], Answer, max_requests=max_requests)
        assert api.sends == []

    @pytest.mark.usefixtures("api")
    def test_no_user(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DISCOGS_TOKEN")
        with Invocation() as invocation:
            with pytest.raises(UserRequiredError) as owned:
                run_batch(invocation, "owned", [(1, "1")], Answer)
            with pytest.raises(UserRequiredError) as marked:
                run_batch(
                    invocation, "versions", [(1, "1")], Answer, marks="wanted_marks"
                )
            features = (owned.value.feature, marked.value.feature)
            assert features == ("owned_copies", "wanted_marks")
            # A release needs none.
            with _titles(invocation, "1") as outcomes:
                assert [o.kind for o in outcomes] == ["result"]


class TestCap:
    def test_a_cache_hit_follows_the_last_send_and_a_refusal_ends_it(
        self, api: _FakeAPI
    ) -> None:
        with Invocation() as invocation:
            with _titles(invocation, "2", "4") as outcomes:
                list(outcomes)
            api.sends.clear()
            # 2 and 4 are cached: 2 answers though the cap is spent, but not 4,
            # which comes after the refusal.
            with _titles(
                invocation, "1", "2", "3", "4", "bad", max_requests=1
            ) as outcomes:
                found = list(outcomes)
        assert [_summary(outcome) for outcome in found] == [
            (1, "1", "result", "R1"),
            (2, "2", "result", "R2"),
            (3, "3", "incomplete", None),
        ]
        assert [outcome.refused for outcome in found] == [False, False, True]
        assert (found[2].stop_reason, found[2].failed) == ("max_requests", False)
        assert _paths(api.sends) == ["/releases/1"]

    def test_a_partial_result_is_kept(self, api: _FakeAPI) -> None:
        def read(target: Any) -> Answer[list[str]]:
            titles = []
            with contextlib.suppress(Exception):
                titles.append(read_release(invocation, target.id).release.title)
                titles.append(read_release(invocation, target.id + 1).release.title)
            return Answer(titles)

        with Invocation() as invocation:
            [only] = run_batch(
                invocation, "release", [(1, "1"), (2, "2")], read, max_requests=1
            )
        assert (only.kind, only.stop_reason, only.refused) == (
            "incomplete",
            "max_requests",
            True,
        )
        assert only.result == ["R1"]
        assert _paths(api.sends) == ["/releases/1"]

    def test_the_refusal_of_a_batch_inside_the_read_is_not_this_ones(
        self, api: _FakeAPI
    ) -> None:
        def read(target: Target) -> Answer[list[str]]:
            refs = [f"{target.id}{n}" for n in (1, 2)]
            with _titles(invocation, *refs, max_requests=1) as inner:
                return Answer([outcome.kind for outcome in inner])

        with Invocation() as invocation:
            found = list(
                run_batch(
                    invocation, "release", [(1, "1"), (2, "2")], read, max_requests=9
                )
            )
            assert [(o.kind, o.result) for o in found] == [
                ("result", ["result", "incomplete"])
            ] * 2
            assert _paths(api.sends) == ["/releases/11", "/releases/21"]
            # A cap spent inside the inner batch is this one's all the same.
            api.sends.clear()
            [only] = run_batch(
                invocation, "release", [(1, "3"), (2, "4")], read, max_requests=1
            )
        assert (only.position, only.refused) == (1, True)
        assert _paths(api.sends) == ["/releases/31"]

    def test_the_read_says_why_it_stopped(self, api: _FakeAPI) -> None:
        answers = {
            1: Answer("a", "rate_limited"),
            2: Answer("b", missed=True),
            3: Answer("c", "listing_changed", missed=True),
        }
        with Invocation() as invocation:
            found = list(
                run_batch(
                    invocation,
                    "release",
                    enumerate("123", 1),
                    lambda target: answers[target.id],
                )
            )
        assert [(o.kind, o.stop_reason, o.failed) for o in found] == [
            ("incomplete", "rate_limited", False),
            ("incomplete", "cache_miss", True),
            ("incomplete", "listing_changed", True),
        ]
        assert api.sends == []

    def test_closing_early_leaves_later_inputs_unread_and_ends_the_cap(
        self, api: _FakeAPI
    ) -> None:
        with Invocation() as invocation:
            with _titles(invocation, "1", "2", max_requests=1) as outcomes:
                assert next(outcomes).result == "R1"
            assert list(outcomes) == []
            assert _paths(api.sends) == ["/releases/1"]
            # The cap went with the batch: this one is not refused.
            assert read_release(invocation, 2).release.title == "R2"
            assert not invocation.trace.refused

    @pytest.mark.usefixtures("api")
    def test_a_failing_consumer_ends_the_cap(self) -> None:
        def write(outcome: Outcome[Any]) -> None:
            raise OSError(f"disk full at {outcome.ref}")

        with Invocation() as invocation:
            batch = _titles(invocation, "1", "2", max_requests=1)
            with pytest.raises(OSError, match="disk full at 1"), batch as outcomes:
                write(next(outcomes))
            assert read_release(invocation, 2).release.title == "R2"

    def test_a_later_batch_is_not_ended_by_an_earlier_refusal(
        self, api: _FakeAPI
    ) -> None:
        """A stopped batch is resumed by passing what it did not finish, at
        the positions it had."""
        refs = ["1", "2", "3"]
        done: list[tuple[int, str | None]] = []
        with Invocation() as invocation:
            pending = list(enumerate(refs, 1))
            for _ in range(3):
                batch = run_batch(
                    invocation,
                    "stats",
                    pending,
                    lambda target: Answer(
                        read_stats(invocation, target.id).release.title
                    ),
                    max_requests=2,
                )
                done += [(o.position, o.result) for o in batch if o.kind == "result"]
                finished = {position for position, _ in done}
                pending = [item for item in pending if item[0] not in finished]
        assert done == [(1, "R1"), (2, "R2"), (3, "R3")]
        assert len(api.sends) == 6


def test_a_refused_username_lookup_is_asked_again_by_a_later_batch(
    api: _FakeAPI,
) -> None:
    def read(target: Target) -> Answer[str]:
        title = read_release(invocation, target.id).release.title
        return Answer(f"{title} {account.username(invocation)}")

    with Invocation() as invocation:
        inputs = [(1, "1")]
        [stopped] = run_batch(invocation, "release", inputs, read, max_requests=1)
        assert (stopped.result, stopped.stop_reason) == (None, "max_requests")
        [done] = run_batch(invocation, "release", inputs, read)
        assert (done.kind, done.result) == ("result", "R1 me")
    assert _paths(api.sends) == ["/releases/1", "/oauth/identity"]


@pytest.mark.usefixtures("release_catalogue")
def test_the_invocation_builds_its_own_client(real_sdk: RealSdk) -> None:
    """Over the client an invocation builds itself, its own cache included."""
    with Invocation() as invocation, _titles(invocation, "@r2", "@r2") as outcomes:
        assert [outcome.result for outcome in outcomes] == ["Alone", "Alone"]
    assert real_sdk.sends == ["/releases/2"]
