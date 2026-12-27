#!/usr/bin/env python
"""Fail unless every job of `checks.yml` succeeded in a workflow run.

Usage::

    python scripts/check_ci_jobs.py <repository> <run-id> <attempt> [<wait-seconds>]

`needs.<job>.result` cannot answer this. When GitHub finds no runner for a job
of the reusable workflow, it cancels the job before any step runs, yet the
result of the call to `checks.yml` is neither `failure` nor `cancelled`. The
jobs API reports each job's own conclusion, so the `ci-passed` job of `ci.yml`
and the `release-check` job of `publish.yml` run this script instead, with a
token that has `actions: read`.

It passes only when every job in EXPECTED_JOBS is in the run and succeeded. A
job of `checks.yml` that is not in EXPECTED_JOBS fails it too, so the list and
the workflow cannot drift apart.

GitHub can list a job, or its conclusion, some seconds after the jobs that
need it start, above all the jobs a rerun carries over. <wait-seconds>, 0 by
default, is how long to wait for them. A job that ended without success fails
the script at once.

It calls the GitHub CLI, so it also checks any past run from a terminal::

    python scripts/check_ci_jobs.py jmfontaine/agent-discogs <run-id> 1
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from typing import Any

# Both workflows call checks.yml from a job named `checks`, which GitHub puts
# before the name of each job inside it.
PREFIX = "checks / "
# Every job of checks.yml by its `name`, one entry for each matrix value.
EXPECTED_JOBS = (
    "Build",
    "Lowest dependencies (Python 3.11)",
    "Lowest dependencies with MCP (Python 3.11)",
    "Quality",
    "Sdist install (Python 3.15)",
    "Test (Python 3.11)",
    "Test (Python 3.12)",
    "Test (Python 3.13)",
    "Test (Python 3.14)",
    "Test (Python 3.15)",
    "Wheel install (Python 3.11)",
    "Wheel install (Python 3.15)",
    "Wheel install with MCP (Python 3.11)",
    "Wheel install with MCP (Python 3.15)",
)
POLL_SECONDS = 5
# gh has no time limit of its own.
REQUEST_SECONDS = 30


def fail(errors: list[str]) -> None:
    for error in errors:
        print(f"check_ci_jobs: {error}", file=sys.stderr)
    raise SystemExit(1)


def read_jobs(repository: str, run_id: str, attempt: str) -> list[dict[str, Any]]:
    """The jobs of `checks.yml` in one attempt of the run, the ones a rerun
    carried over included. Raises ValueError when GitHub does not list them."""
    path = f"repos/{repository}/actions/runs/{run_id}/attempts/{attempt}/jobs"
    try:
        result = subprocess.run(  # noqa: S603  # argv is fixed; the path is one argument
            ["gh", "api", f"{path}?per_page=100"],  # noqa: S607  # gh from PATH
            capture_output=True,
            text=True,
            check=False,
            timeout=REQUEST_SECONDS,
        )
    except subprocess.TimeoutExpired as e:
        raise ValueError(
            f"could not list the jobs of run {run_id}: no answer in {REQUEST_SECONDS} s"
        ) from e
    if result.returncode != 0:
        reason = result.stderr.strip() or f"gh exited {result.returncode}"
        raise ValueError(f"could not list the jobs of run {run_id}: {reason}")
    jobs = json.loads(result.stdout)["jobs"]
    return [job for job in jobs if job["name"].startswith(PREFIX)]


def judge(jobs: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """What is wrong for good, and what may still change while GitHub updates
    its list. Both empty: every expected job succeeded."""
    final, pending = [], []
    for job in jobs:
        name = job["name"].removeprefix(PREFIX)
        if name not in EXPECTED_JOBS:
            final.append(f"{name}: not in EXPECTED_JOBS of scripts/check_ci_jobs.py")
        elif job["status"] != "completed":
            pending.append(f"{name}: {job['status']}")
        elif job["conclusion"] != "success":
            final.append(f"{name}: {job['conclusion']}")
    listed = {job["name"].removeprefix(PREFIX) for job in jobs}
    pending += [
        f"{name}: missing from the run" for name in EXPECTED_JOBS if name not in listed
    ]
    return final, pending


def main() -> None:
    args = sys.argv[1:]
    if len(args) not in {3, 4}:
        fail(
            ["usage: check_ci_jobs.py <repository> <run-id> <attempt> [<wait-seconds>]"]
        )
    repository, run_id, attempt = args[:3]
    deadline = time.monotonic() + (float(args[3]) if len(args) > 3 else 0)  # noqa: PLR2004

    while True:
        try:
            final, pending = judge(read_jobs(repository, run_id, attempt))
        except ValueError as e:
            final, pending = [], [str(e)]
        if not final and not pending:
            break
        left = deadline - time.monotonic()
        if final or left <= 0:
            fail(final + pending)
        time.sleep(min(POLL_SECONDS, left))
    print(f"ok: all {len(EXPECTED_JOBS)} jobs of checks.yml succeeded")


if __name__ == "__main__":
    main()
