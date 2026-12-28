"""`scripts/check_ci_jobs.py`, what decides whether `CI passed` is green and a
release may go out: run as the workflows run it, against a fake `gh` that
answers with the job lists the GitHub API would send."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_ci_jobs.py"

_CHECKS = (
    "Build",
    "Lowest dependencies (Python 3.11)",
    "Lowest dependencies with MCP (Python 3.11)",
    "Quality",
    "Sdist install (Python 3.15)",
    *(f"Test (Python 3.{minor})" for minor in range(11, 16)),
    "Wheel install (Python 3.11)",
    "Wheel install (Python 3.15)",
    "Wheel install with MCP (Python 3.11)",
    "Wheel install with MCP (Python 3.15)",
)

# Answers the nth call with the nth file, then keeps repeating the last one. An
# answer that is a string is an error `gh` prints.
_FAKE_GH = """#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
calls = here / "calls"
asked = calls.read_text().splitlines() if calls.exists() else []
calls.write_text("\\n".join([*asked, " ".join(sys.argv[1:])]))
answers = json.loads((here / "answers.json").read_text())
answer = answers[min(len(asked), len(answers) - 1)]
if isinstance(answer, str):
    sys.exit(answer)
print(json.dumps(answer))
"""


def _listed(states: dict[str, str | None]) -> dict[str, object]:
    """The API's answer for jobs by name: a conclusion, a status for a job that
    has not ended, None for one that is not listed."""
    jobs = [
        {
            "name": name,
            "status": state if state in {"queued", "in_progress"} else "completed",
            "conclusion": None if state in {"queued", "in_progress"} else state,
        }
        # The gate's own job is always in the list, and still running.
        for name, state in {**states, "CI passed": "in_progress"}.items()
        if state is not None
    ]
    return {"total_count": len(jobs), "jobs": jobs}


def _jobs(
    *, select: str | None = "success", **changes: str | None
) -> dict[str, object]:
    """The answer for a run of the full checks that all succeeded, except
    `changes`."""
    states: dict[str, str | None] = {**dict.fromkeys(_CHECKS, "success"), **changes}
    return _listed(
        {
            "Select checks": select,
            **{f"checks / {name}": state for name, state in states.items()},
            "Version-only checks": "skipped",
        }
    )


def _version_only_jobs(
    state: str | None = "success", *, select: str | None = "success"
) -> dict[str, object]:
    """The answer for a run that selected the version-only checks, whose call to
    `checks.yml` GitHub lists as one skipped job."""
    return _listed(
        {
            "Select checks": select,
            "checks": "skipped",
            "Version-only checks": state,
        }
    )


def _fake_gh(path: Path, *answers: object) -> None:
    gh = path / "gh"
    gh.write_text(_FAKE_GH.format(python=sys.executable))
    gh.chmod(0o755)
    (path / "answers.json").write_text(json.dumps(answers))


def _calls(path: Path) -> list[str]:
    """The arguments of each call the fake `gh` got."""
    return (path / "calls").read_text().splitlines()


def _run(
    path: Path, answer: object, *selection: str
) -> subprocess.CompletedProcess[str]:
    """The script's result for one answer, without waiting."""
    _fake_gh(path, answer)
    wait = ["0", *selection] if selection else []
    return subprocess.run(  # noqa: S603  # argv is fixed; nothing user-supplied
        [sys.executable, str(SCRIPT), "owner/repo", "42", "2", *wait],
        env={"PATH": str(path)},
        capture_output=True,
        text=True,
        check=False,
    )


def test_passes_when_every_job_succeeded(tmp_path: Path) -> None:
    result = _run(tmp_path, _jobs())
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert _calls(tmp_path) == [
        "api repos/owner/repo/actions/runs/42/attempts/2/jobs?per_page=100"
    ]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        # What GitHub lists when no runner picked the job up.
        ({"Build": "cancelled"}, "Build: cancelled"),
        ({"Test (Python 3.13)": "failure"}, "Test (Python 3.13): failure"),
        ({"Quality": "skipped"}, "Quality: skipped"),
        ({"Build": "timed_out"}, "Build: timed_out"),
        ({"Build": None}, "Build: missing from the run"),
        ({"Build": "queued"}, "Build: queued"),
        (
            {"Test (Python 3.16)": "success"},
            "Test (Python 3.16): not in EXPECTED_JOBS of scripts/check_ci_jobs.py",
        ),
    ],
)
def test_fails_unless_every_job_succeeded(
    tmp_path: Path, changes: dict[str, str | None], message: str
) -> None:
    result = _run(tmp_path, _jobs(**changes))
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == f"check_ci_jobs: {message}\n"


def test_names_every_job_that_did_not_succeed(tmp_path: Path) -> None:
    changes = {"Quality": "cancelled", "Test (Python 3.13)": "failure", "Build": None}
    jobs = _jobs(**changes)
    result = _run(tmp_path, jobs)
    assert result.returncode == 1
    assert result.stderr.splitlines() == [
        "check_ci_jobs: Quality: cancelled",
        "check_ci_jobs: Test (Python 3.13): failure",
        "check_ci_jobs: Build: missing from the run",
    ]


@pytest.mark.parametrize("selection", ["", "full", "anything"])
def test_only_version_only_selects_the_short_checks(
    tmp_path: Path, selection: str
) -> None:
    """The short set of jobs never passes for the full one."""
    assert _run(tmp_path, _jobs(), selection).returncode == 0
    result = _run(tmp_path, _version_only_jobs(), selection)
    assert result.returncode == 1
    assert result.stderr.splitlines() == [
        f"check_ci_jobs: {name}: missing from the run" for name in _CHECKS
    ]


def test_version_only_needs_its_one_job(tmp_path: Path) -> None:
    result = _run(tmp_path, _version_only_jobs(), "version-only")
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


@pytest.mark.parametrize(
    ("state", "message"),
    [
        # What GitHub lists when no runner picked the job up.
        ("cancelled", "cancelled"),
        ("failure", "failure"),
        ("skipped", "skipped"),
        ("queued", "queued"),
        (None, "missing from the run"),
    ],
)
def test_version_only_fails_unless_its_job_succeeded(
    tmp_path: Path, state: str | None, message: str
) -> None:
    result = _run(tmp_path, _version_only_jobs(state), "version-only")
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == f"check_ci_jobs: Version-only checks: {message}\n"


@pytest.mark.parametrize(
    ("state", "message"),
    [
        ("cancelled", "cancelled"),
        ("failure", "failure"),
        ("skipped", "skipped"),
        (None, "missing from the run"),
    ],
)
def test_a_selection_needs_the_job_that_made_it(
    tmp_path: Path, state: str | None, message: str
) -> None:
    for selection, jobs in (
        ("", _jobs(select=state)),
        ("full", _jobs(select=state)),
        ("version-only", _version_only_jobs(select=state)),
    ):
        result = _run(tmp_path, jobs, selection)
        assert result.returncode == 1
        assert result.stderr == f"check_ci_jobs: Select checks: {message}\n"


def test_a_workflow_that_selects_nothing_needs_no_such_job(tmp_path: Path) -> None:
    """`publish.yml` passes no selection."""
    assert _run(tmp_path, _jobs(select=None)).returncode == 0


def test_version_only_refuses_a_run_of_the_full_checks(tmp_path: Path) -> None:
    result = _run(tmp_path, _jobs(), "version-only")
    assert result.returncode == 1
    assert "check_ci_jobs: Build: ran beside Version-only checks" in result.stderr


def test_an_unreadable_list_fails(tmp_path: Path) -> None:
    result = _run(tmp_path, "gh: Not Found (HTTP 404)")
    assert result.returncode == 1
    assert result.stderr == (
        "check_ci_jobs: could not list the jobs of run 42: gh: Not Found (HTTP 404)\n"
    )


class TestWaiting:
    """With <wait-seconds>, run in this process on a clock that only `sleep`
    moves, so no test depends on how fast a process starts."""

    @pytest.fixture(autouse=True)
    def _fake_clock(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        spec = importlib.util.spec_from_file_location("check_ci_jobs", SCRIPT)
        assert spec is not None
        assert spec.loader is not None
        self.script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.script)
        self.now = 0.0
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self._sleep)
        monkeypatch.setattr(self.script, "time", clock)
        monkeypatch.setattr(sys, "argv", [str(SCRIPT), "owner/repo", "42", "2", "60"])
        monkeypatch.setenv("PATH", str(tmp_path))

    def _sleep(self, seconds: float) -> None:
        self.now += seconds

    @pytest.mark.parametrize(
        "first",
        [
            pytest.param(_jobs(Build=None), id="not listed yet"),
            pytest.param(_jobs(Build="in_progress"), id="not completed yet"),
            pytest.param("HTTP 502", id="API error"),
        ],
    )
    def test_asks_again_until_the_list_is_up_to_date(
        self, tmp_path: Path, first: object
    ) -> None:
        _fake_gh(tmp_path, first, first, _jobs())
        self.script.main()
        assert len(_calls(tmp_path)) == 3
        assert self.now == 10

    def test_a_rerun_of_the_version_only_job_passes(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(sys, "argv", [*sys.argv, "version-only"])
        _fake_gh(tmp_path, _version_only_jobs("queued"), _version_only_jobs())
        self.script.main()
        assert len(_calls(tmp_path)) == 2

    def test_gives_up_when_the_wait_is_over(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _fake_gh(tmp_path, _jobs(Build=None))
        with pytest.raises(SystemExit) as e:
            self.script.main()
        assert e.value.code == 1
        assert self.now == 60
        assert capsys.readouterr().err == "check_ci_jobs: Build: missing from the run\n"

    def test_a_failed_job_ends_the_wait(self, tmp_path: Path) -> None:
        _fake_gh(tmp_path, _jobs(Quality="cancelled", Build=None))
        with pytest.raises(SystemExit):
            self.script.main()
        assert len(_calls(tmp_path)) == 1

    def test_a_request_without_an_answer_counts_as_an_error(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def _stalled(argv: list[str], *, timeout: float, **_kw: object) -> None:
            self.now += timeout
            raise subprocess.TimeoutExpired(argv, timeout)

        monkeypatch.setattr(self.script.subprocess, "run", _stalled)
        with pytest.raises(SystemExit):
            self.script.main()
        assert self.now == 30 + 5 + 30  # asked twice, the second past the wait
        assert capsys.readouterr().err == (
            "check_ci_jobs: could not list the jobs of run 42: no answer in 30 s\n"
        )
