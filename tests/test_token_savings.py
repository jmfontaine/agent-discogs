"""The token benchmark (`benchmarks/token_savings`): its published numbers add
up, a wrong answer never counts as a saving, and nothing but the placeholder
credential reaches the replayed API.

No tokenizer here: it is no test dependency. Nor is the text the CLI prints
read, since the benchmark's readers follow the release it pins, not this
checkout: `just benchmark-tokens` checks them, against that release.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx2
import pytest

from benchmarks.token_savings import measure, score, tasks, world
from tests.conftest import ISOLATED_ENV, REPO_ROOT

_ROOT = REPO_ROOT / "benchmarks" / "token_savings"
RESULTS = json.loads((_ROOT / "results.json").read_text(encoding="utf-8"))
EXPECTED = json.loads((_ROOT / "expected.json").read_text(encoding="utf-8"))
_BY_TASK = pytest.mark.parametrize("task", tasks.TASKS, ids=lambda task: task.id)


def _task(direct: int, cli: int, verdict: str = score.EQUIVALENT) -> dict[str, Any]:
    """A measured task whose only tokens are its results'."""
    empty = {"setup": 0, "commands": 0, "diagnostics": 0}
    return {
        "id": f"task-{direct}-{cli}",
        "direct": {
            "requests": [],
            "verdict": score.EQUIVALENT,
            "tokens": {**empty, "results": direct},
        },
        "cli": {
            "requests": [],
            "verdict": verdict,
            "tokens": {**empty, "results": cli},
        },
    }


# The published numbers.


def test_published_savings_follow_from_the_raw_counts() -> None:
    # Recomputed here from the parts, without `score`.
    parts = {
        "result": ["results"],
        "transcript": ["setup", "commands", "results", "diagnostics"],
        "session": ["commands", "results", "diagnostics"],
    }
    assert set(RESULTS["scopes"]) == set(parts)
    for scope, names in parts.items():
        published = RESULTS["scopes"][scope]
        counts = {
            task["id"]: [
                sum(task[path]["tokens"][name] for name in names)
                for path in ("direct", "cli")
            ]
            for task in RESULTS["tasks"]
        }
        if scope == "session":
            shared = RESULTS["shared_setup"]
            counts["setup"] = [shared["direct"], shared["cli"]]
        rows = {row["task"]: row for row in published["rows"]}
        assert list(rows) == list(counts)
        summed = [sum(pair) for pair in zip(*counts.values(), strict=True)]
        for (direct, cli), row in zip(
            [*counts.values(), summed],
            [*rows.values(), published["overall"]],
            strict=True,
        ):
            assert (row["direct"], row["cli"]) == (direct, cli)
            assert row["saved"] == direct - cli
            if direct:
                expected = 100 * (direct - cli) / direct
                assert row["percent"] == pytest.approx(expected, abs=0.051)
            else:
                assert row["percent"] is None


def test_the_page_shows_the_published_numbers() -> None:
    page = (_ROOT / "README.md").read_text(encoding="utf-8")
    assert score.render(RESULTS) in page
    assert score.failures(RESULTS["tasks"]) == []
    for path in score.PATHS:
        assert RESULTS["overall"][path] == {
            "requests": sum(len(task[path]["requests"]) for task in RESULTS["tasks"]),
            "equivalent": len(tasks.TASKS),
        }


def test_published_corruptions_cover_both_paths_and_were_rejected() -> None:
    found = {(c["task"], c["path"], c["corruption"]) for c in RESULTS["corruptions"]}
    for task in tasks.TASKS:
        for path in score.PATHS:
            assert {(task.id, path, name) for name in task.corruptions} <= found
    assert ("search", "cli", "omitted page or step") in found
    assert all(c["verdict"] != score.EQUIVALENT for c in RESULTS["corruptions"])


# Savings.


@pytest.mark.parametrize(
    ("direct", "cli", "saved", "percent"),
    [
        (200, 50, 150, 75.0),
        (50, 50, 0, 0.0),
        (50, 200, -150, -300.0),
        (0, 40, -40, None),
        (0, 0, 0, None),
    ],
)
def test_saving(direct: int, cli: int, saved: int, percent: float | None) -> None:
    found = score.saving(direct, cli)
    assert (found["saved"], found["percent"]) == (saved, percent)


def test_overall_comes_from_summed_counts_and_charges_the_setup_once() -> None:
    summary = score.summarize(
        [_task(1000, 100), _task(10, 20)], {"direct": 0, "cli": 5}
    )
    # The mean of the percentages would be -5.
    assert summary["result"]["overall"] == {
        "direct": 1010,
        "cli": 120,
        "saved": 890,
        "percent": 88.1,
    }
    assert summary["session"]["overall"]["cli"] == 125


def test_a_wrong_answer_saves_nothing_and_withholds_the_overall() -> None:
    rows = [_task(1000, 100), _task(900, 1, "wrong (title)")]
    summary = score.summarize(rows, {"direct": 0, "cli": 5})
    for scope in summary.values():
        assert scope["overall"] is None
        assert scope["rows"][0]["saved"] == 900
        assert scope["rows"][1]["saved"] is None
    assert score.failures(rows) == ["task-900-1 (cli): wrong (title)"]
    tables = score.render(
        {"tasks": rows, "overall": score.overall(rows), "scopes": summary}
    )
    assert "wrong (title)" in tables
    assert "| 2 of 2 equivalent | 1 of 2 equivalent |" in tables
    assert "| **Overall** | withheld | withheld | withheld | withheld |" in tables


# Answers.


@_BY_TASK
def test_the_direct_path_gives_the_expected_answer(task: tasks.Task) -> None:
    transcript, _ = measure.follow(task, "direct")
    assert measure.judge(task, "direct", transcript, EXPECTED[task.id]) == "equivalent"


@_BY_TASK
def test_a_corrupted_body_or_a_lost_one_is_no_answer(task: tasks.Task) -> None:
    whole, _ = measure.follow(task, "direct")
    transcripts = [replace(whole, results=whole.results[:-1])]
    for corrupt in task.corruptions.values():
        transcript, replay = measure.follow(task, "direct", corrupt)
        assert replay.corrupted
        transcripts.append(transcript)
    for transcript in transcripts:
        verdict = measure.judge(task, "direct", transcript, EXPECTED[task.id])
        assert verdict.startswith(("wrong (", "unreadable ("))


@pytest.mark.parametrize(
    ("task_id", "verdict"),
    [("search", "wrong (releases)"), ("chain", "unreadable (ValueError)")],
)
def test_a_repeated_result_is_a_wrong_answer(task_id: str, verdict: str) -> None:
    task = next(task for task in tasks.TASKS if task.id == task_id)
    transcript, _ = measure.follow(task, "direct")
    transcript.results.append(transcript.results[-1])
    assert measure.judge(task, "direct", transcript, EXPECTED[task_id]) == verdict


def test_a_plan_that_cannot_go_on_is_a_failed_answer() -> None:
    task = next(task for task in tasks.TASKS if task.id == "chain")

    def rename_masters(path: str, body: dict[str, Any]) -> bool:
        for row in body.get("results", ()):
            row["title"] = "Another"
        return path == "/database/search"

    transcript, replay = measure.follow(task, "direct", rename_masters)
    assert len(replay.requests) == len(transcript.results) == 1
    verdict = measure.judge(task, "direct", transcript, EXPECTED["chain"])
    assert verdict == "unreadable (ValueError)"


# Isolation.


@pytest.mark.parametrize("path", score.PATHS)
def test_credentials_of_the_parent_are_never_sent(
    path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ISOLATED_ENV:
        monkeypatch.setenv(name, "sentinel")
    # `Replay` rejects any other credential than the placeholder.
    transcript, replay = measure.follow(tasks.TASKS[0], path)
    assert replay.requests == [f"GET {world.API}/releases/90000001"]
    assert "sentinel" not in repr(transcript)
    assert measure.PLACEHOLDER not in repr(transcript)


@pytest.mark.parametrize(
    ("url", "token", "error"),
    [
        (f"{world.API}/releases/90000001", "sentinel", measure.IsolationError),
        ("https://example.com/", measure.PLACEHOLDER, measure.IsolationError),
        (
            f"{world.API}:8443/releases/90000001",
            measure.PLACEHOLDER,
            measure.IsolationError,
        ),
        (f"{world.API}/releases/1", measure.PLACEHOLDER, world.UnknownRequestError),
        (
            f"{world.API}/releases/90000001?curr_abbr=EUR",
            measure.PLACEHOLDER,
            world.UnknownRequestError,
        ),
        (
            f"{world.API}/marketplace/stats/90000001?curr_abbr=USD&curr_abbr=EUR",
            measure.PLACEHOLDER,
            world.UnknownRequestError,
        ),
        (
            f"{world.API}/artists/90200001/releases?sort=year&per_page=137",
            measure.PLACEHOLDER,
            world.UnknownRequestError,
        ),
        (
            f"{world.API}/artists/90200001/releases?sort=year&per_page=0",
            measure.PLACEHOLDER,
            world.UnknownRequestError,
        ),
        (
            f"{world.API}/artists/90200001/releases?sort=year&page=one",
            measure.PLACEHOLDER,
            world.UnknownRequestError,
        ),
    ],
)
def test_a_request_without_a_fixture_or_the_placeholder_fails(
    url: str, token: str, error: type[Exception]
) -> None:
    replay = measure.Replay()
    with replay.client, pytest.raises(error):
        replay.client.send(
            httpx2.Request(
                "GET", url, headers={"Authorization": f"Discogs token={token}"}
            )
        )
    assert replay.requests == []
    assert isinstance(replay.violation, error)


def test_a_failed_command_keeps_its_transcript_and_says_why() -> None:
    command = "agent-discogs get release not-a-ref"
    path = tasks.Path(lambda run: _ignore(run(command)), lambda _: {})
    task = tasks.TASKS[0]._replace(cli=path)
    transcript, _ = measure.follow(task, "cli")
    assert transcript.commands == [command]
    assert transcript.diagnostics != [""]
    assert measure.judge(task, "cli", transcript, {}).startswith("failed (exit 1: ")


def test_a_request_the_replay_rejects_stops_the_benchmark() -> None:
    # The CLI reports it as an error of its own, which must not pass for one.
    command = "agent-discogs get release @r1"
    path = tasks.Path(lambda run: _ignore(run(command)), lambda _: {})
    with pytest.raises(world.UnknownRequestError):
        measure.follow(tasks.TASKS[0]._replace(cli=path), "cli")


def _ignore(_: str) -> None:
    """A plan returns nothing."""
