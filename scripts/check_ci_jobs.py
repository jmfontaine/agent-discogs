#!/usr/bin/env python
"""Fail unless every check a workflow run needs succeeded.

Usage::

    python scripts/check_ci_jobs.py <repository> <run-id> <attempt> \\
        [<wait-seconds> [<selection>]]

The checks are the jobs of `checks.yml`, unless <selection> is `version-only`,
what the `select` job of `ci.yml` answers for a pull request that changes the
project version alone: then they are the one job VERSION_ONLY_JOB. Any other
<selection>, an empty one included, means the jobs of `checks.yml`. With a
<selection>, SELECT_JOB, which made it, must have succeeded too.

`needs.<job>.result` cannot answer this. When GitHub finds no runner for a job
of the reusable workflow, it cancels the job before any step runs, yet the
result of the call to `checks.yml` is neither `failure` nor `cancelled`. The
jobs API reports each job's own conclusion, so the `ci-passed` job of `ci.yml`
and the `release-check` job of `publish.yml` run this script instead, with a
token that has `actions: read`.

On the full path, every job in EXPECTED_JOBS must have succeeded. An unlisted
job of `checks.yml` fails the check too, so the list and the workflow cannot
drift apart. On the version-only path, any job of `checks.yml` fails the check.

GitHub can list a job, or its conclusion, some seconds after the jobs that
need it start, above all the jobs a rerun carries over. <wait-seconds>, 0 by
default, is how long to wait for them. A job that ended without success fails
the script at once.

To check a past CI run, use its attempt number and the selection shown in
`Select checks`. For a publish run, omit the selection::

    python scripts/check_ci_jobs.py <repository> <run-id> <attempt> 0 full
    python scripts/check_ci_jobs.py <repository> <run-id> <attempt> 0 version-only
    python scripts/check_ci_jobs.py <repository> <run-id> <attempt>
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
# Two jobs of ci.yml by their `name`: the one that selects the checks, and the
# one that replaces those of checks.yml.
SELECT_JOB = "Select checks"
VERSION_ONLY_JOB = "Version-only checks"
# The <selection> that asks for it.
VERSION_ONLY = "version-only"
POLL_SECONDS = 5
# gh has no time limit of its own.
REQUEST_SECONDS = 30


def fail(errors: list[str]) -> None:
    for error in errors:
        print(f"check_ci_jobs: {error}", file=sys.stderr)
    raise SystemExit(1)


def read_jobs(repository: str, run_id: str, attempt: str) -> list[dict[str, Any]]:
    """The jobs of one attempt of the run, the ones a rerun carried over
    included. Raises ValueError when GitHub does not list them."""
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
    return json.loads(result.stdout)["jobs"]


def judge(
    jobs: list[dict[str, Any]], selection: str | None
) -> tuple[list[str], list[str]]:
    """What is wrong for good, and what may still change while GitHub updates
    its list. Both empty: every expected job succeeded. `selection` is None in
    a workflow that selects nothing."""
    final, pending = [], []
    version_only = selection == VERSION_ONLY
    expected = [] if selection is None else [SELECT_JOB]
    expected += (
        [VERSION_ONLY_JOB] if version_only else [f"{PREFIX}{n}" for n in EXPECTED_JOBS]
    )
    listed = set()
    for job in jobs:
        # Leave out the other jobs of the workflow, such as the one this runs in.
        if job["name"] not in expected and not job["name"].startswith(PREFIX):
            continue
        listed.add(job["name"])
        name = job["name"].removeprefix(PREFIX)
        if job["name"] not in expected:
            final.append(
                f"{name}: ran beside {VERSION_ONLY_JOB}"
                if version_only
                else f"{name}: not in EXPECTED_JOBS of scripts/check_ci_jobs.py"
            )
        elif job["status"] != "completed":
            pending.append(f"{name}: {job['status']}")
        elif job["conclusion"] != "success":
            final.append(f"{name}: {job['conclusion']}")
    pending += [
        f"{name.removeprefix(PREFIX)}: missing from the run"
        for name in expected
        if name not in listed
    ]
    return final, pending


def main() -> None:
    args = sys.argv[1:]
    if len(args) not in {3, 4, 5}:
        fail(
            [
                (
                    "usage: check_ci_jobs.py <repository> <run-id> <attempt> "
                    "[<wait-seconds> [<selection>]]"
                )
            ]
        )
    repository, run_id, attempt = args[:3]
    deadline = time.monotonic() + (float(args[3]) if len(args) > 3 else 0)  # noqa: PLR2004
    selection = args[4] if len(args) > 4 else None  # noqa: PLR2004

    while True:
        try:
            jobs = read_jobs(repository, run_id, attempt)
            final, pending = judge(jobs, selection)
        except ValueError as e:
            final, pending = [], [str(e)]
        if not final and not pending:
            break
        left = deadline - time.monotonic()
        if final or left <= 0:
            fail(final + pending)
        time.sleep(min(POLL_SECONDS, left))
    if selection == VERSION_ONLY:
        print(f"ok: {VERSION_ONLY_JOB} succeeded, for a change of version alone")
    else:
        print(f"ok: all {len(EXPECTED_JOBS)} jobs of checks.yml succeeded")


if __name__ == "__main__":
    main()
