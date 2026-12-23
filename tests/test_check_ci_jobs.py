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
    "Keychain (macOS)",
    "Lowest dependencies (Python 3.11)",
    "Quality",
    "Sdist install (Python 3.15)",
    *(f"Test (Python 3.{minor})" for minor in range(11, 16)),
    "Wheel install (Python 3.11)",
    "Wheel install (Python 3.15)",
)
_KEYCHAIN = "Keychain (macOS)"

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


def _jobs(**changes: str | None) -> dict[str, object]:
    """The API's answer for a run whose jobs all succeeded, except `changes`:
    a job's conclusion, a status for one that has not ended, None for a job
    that is not listed. `keychain` stands for the Keychain job."""
    states: dict[str, str | None] = dict.fromkeys(_CHECKS, "success")
    states |= {_KEYCHAIN if k == "keychain" else k: v for k, v in changes.items()}
    jobs = []
    for name, state in states.items():
        if state is None:
            continue
        running = state in {"queued", "in_progress"}
        jobs.append(
            {
                "name": f"checks / {name}",
                "status": state if running else "completed",
                "conclusion": None if running else state,
            }
        )
    # The gate's own job is always in the list, and still running.
    gate = {"name": "CI passed", "status": "in_progress", "conclusion": None}
    return {"total_count": len(jobs) + 1, "jobs": [*jobs, gate]}


def _fake_gh(path: Path, *answers: object) -> None:
    gh = path / "gh"
    gh.write_text(_FAKE_GH.format(python=sys.executable))
    gh.chmod(0o755)
    (path / "answers.json").write_text(json.dumps(answers))


def _calls(path: Path) -> list[str]:
    """The arguments of each call the fake `gh` got."""
    return (path / "calls").read_text().splitlines()


def _run(path: Path, answer: object) -> subprocess.CompletedProcess[str]:
    """The script's result for one answer, without waiting."""
    _fake_gh(path, answer)
    return subprocess.run(  # noqa: S603  # argv is fixed; nothing user-supplied
        [sys.executable, str(SCRIPT), "owner/repo", "42", "2"],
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
        ({"keychain": "cancelled"}, "Keychain (macOS): cancelled"),
        ({"Test (Python 3.13)": "failure"}, "Test (Python 3.13): failure"),
        ({"Quality": "skipped"}, "Quality: skipped"),
        ({"Build": "timed_out"}, "Build: timed_out"),
        ({"keychain": None}, "Keychain (macOS): missing from the run"),
        ({"keychain": "queued"}, "Keychain (macOS): queued"),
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
    result = _run(tmp_path, _jobs(keychain="cancelled", Build=None, Quality="failure"))
    assert result.returncode == 1
    assert result.stderr.splitlines() == [
        "check_ci_jobs: Keychain (macOS): cancelled",
        "check_ci_jobs: Quality: failure",
        "check_ci_jobs: Build: missing from the run",
    ]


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
            pytest.param(_jobs(keychain=None), id="not listed yet"),
            pytest.param(_jobs(keychain="in_progress"), id="not completed yet"),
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

    def test_gives_up_when_the_wait_is_over(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _fake_gh(tmp_path, _jobs(keychain=None))
        with pytest.raises(SystemExit) as e:
            self.script.main()
        assert e.value.code == 1
        assert self.now == 60
        assert capsys.readouterr().err == (
            "check_ci_jobs: Keychain (macOS): missing from the run\n"
        )

    def test_a_failed_job_ends_the_wait(self, tmp_path: Path) -> None:
        _fake_gh(tmp_path, _jobs(keychain="cancelled", Build=None))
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
