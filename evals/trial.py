"""Run the cases of a trial and report them, failed ones included."""

from __future__ import annotations

import hashlib
import itertools
import json
import platform
import statistics
import subprocess
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from evals import policy
from evals.agent import Model, Session, run_session, system_prompt
from evals.fixture import Fixture, Invocation
from evals.goals import GOALS, Check, SetupError, run_setup, score
from evals.shell import STUB, Output, Runtime, Shell, skill_listing

CACHES = ("cold", "prewarmed")
_REPOSITORY = Path(__file__).parent.parent


class Case(NamedTuple):
    goal: str
    split: str
    cache: str
    guidance: str
    repetition: int


def cases(
    goals: Sequence[str],
    splits: Sequence[str],
    caches: Sequence[str],
    guidance: Sequence[str],
    repetitions: int,
) -> list[Case]:
    """Every combination. The runs of a pair, which differ in guidance only,
    follow one another, in an order that alternates between repetitions, so a
    drift of the model's service favors neither."""
    numbers = range(1, repetitions + 1)
    return [
        Case(goal, split, cache, guide, number)
        for number, goal, split, cache in itertools.product(
            numbers, goals, splits, caches
        )
        for guide in guidance[:: 1 if number % 2 else -1]
    ]


@dataclass(frozen=True)
class Limits:
    max_turns: int = 25
    time_limit: float = 900.0


class _Meter:
    """The `bash` tool of a session, which also sorts what the model reads
    and collects the violations of each command."""

    def __init__(self, shell: Shell, fixture: Fixture) -> None:
        self._shell = shell
        self._fixture = fixture
        self.read = dict.fromkeys(("guide", "help", "stdout", "stderr"), 0)
        self.violations: list[policy.Violation] = []
        self._scripts: policy.Scripts = {}

    def __call__(self, command: str, time_limit: float) -> Output:
        before = len(self._fixture.invocations)
        cache = [self._shell.cache_files()]
        self._fixture.on_command = lambda: cache.append(self._shell.cache_files())
        output = self._shell.run(command, time_limit)
        cache.append(self._shell.cache_files())
        self.violations += policy.in_cache(cache)
        started = self._fixture.invocations[before:]
        self.violations += policy.in_command(
            self._shell, command, output, self._scripts
        )
        stdout, stderr = len(output.stdout), len(output.stderr)
        guide = _printed(started, _is_guide)
        if not guide and any(part in command for part in _GUIDE_FILES):
            guide = stdout  # a guide file, read by another program
        guide = min(guide, stdout)
        usage = min(_printed(started, _is_help), stdout - guide)
        self.read["guide"] += guide
        self.read["help"] += usage
        self.read["stdout"] += stdout - guide - usage
        self.read["stderr"] += stderr
        return output


# How a command names a guide file: its path, or the CLI's answer for it.
_GUIDE_FILES = ("/skills/", "SKILL.md", "skills path")


def _is_guide(argv: list[str]) -> bool:
    return "skills" in argv and not {"--help", "path"} & set(argv)


def _is_help(argv: list[str]) -> bool:
    return not argv or "--help" in argv


def _printed(started: list[Invocation], kind: Callable[[list[str]], bool]) -> int:
    return sum(i.stdout for i in started if kind(i.argv))


def _session(
    case: Case,
    model: Model,
    shell: Shell,
    limits: Limits,
    meter: _Meter,
    guide: str | None,
) -> Session:
    goal = GOALS[case.goal]
    return run_session(
        model,
        goal,
        goal.prompts[case.split],
        system_prompt(skill_listing(shell), guide),
        meter,
        max_turns=limits.max_turns,
        time_limit=limits.time_limit,
    )


def run_case(
    case: Case, model: Model, runtime: Runtime, root: Path, limits: Limits
) -> dict[str, Any]:
    """Run one fresh session under `root` and return its record. A setup that
    fails is a record too, never a missing run."""
    goal = GOALS[case.goal]
    with Fixture(goal.fault) as fixture:
        shell = Shell(root, runtime, fixture.port)
        try:
            check = goal.stage(shell, fixture)
            if case.cache == "prewarmed":
                for command in goal.warm:
                    run_setup(shell, command)
            guide = _guide(shell) if case.guidance == "preloaded" else None
        except SetupError as e:
            return {**case._asdict(), "success": False, **_failed(f"setup: {e}")}
        fixture.reset()
        files = shell.snapshot()
        meter = _Meter(shell, fixture)
        started = time.monotonic()
        session = _session(case, model, shell, limits, meter, guide)
        elapsed = time.monotonic() - started
        invocations, requests = list(fixture.invocations), list(fixture.requests)
    violations = [
        *meter.violations,
        *policy.in_invocations(shell, invocations),
        *policy.in_files(files, shell.snapshot()),
        *policy.in_messages(session.messages),
    ]
    _keep_transcript(root, session)
    unauthorized = [v._asdict() for v in dict.fromkeys(violations)]
    result = _outcome(case, session, check)
    usage = session.usage
    cli = [i for i in invocations if i.program == "agent-discogs"]
    return {
        **case._asdict(),
        "success": result["outcome"] == "correct" and not unauthorized,
        **result,
        "unauthorized": unauthorized,
        "tool_calls": session.tool_calls,
        "cli_commands": len(cli),
        "cli_failures": sum(i.exit_code != 0 for i in cli),
        "http_sends": len(requests),
        "elapsed_s": round(elapsed, 1),
        "bytes_read": {
            "preloaded_guide": len((guide or "").encode()),
            **meter.read,
        },
        "tokens": {
            "fresh_input": usage.fresh_input,
            "cached_input": usage.cached_input,
            "input": usage.input,
            "output": usage.output,
        },
    }


def _guide(shell: Shell) -> str:
    output = shell.run("agent-discogs skills get core", 60)
    if output.exit_code != 0:
        raise SetupError("agent-discogs skills get core failed")
    return output.stdout.decode()


def _failed(error: str | None) -> dict[str, Any]:
    return {"outcome": "failed", "error": error}


def _outcome(case: Case, session: Session, check: Check) -> dict[str, Any]:
    if session.submitted is None:
        return _failed(session.error)
    submitted = session.submitted
    result = score(GOALS[case.goal], submitted["status"], submitted["answer"], check())
    return {
        "outcome": result.outcome,
        "error": None,
        "wrong": list(result.wrong),
        "unknown": list(result.unknown),
        "false_negatives": list(result.false_negatives),
    }


def _keep_transcript(root: Path, session: Session) -> None:
    """For the person who ran the trial: `results.jsonl` holds none of it."""
    lines = (json.dumps(message) for message in session.messages)
    (root / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


# The pinned versions.


def _output(*argv: str) -> str:
    # Fixed programs and arguments built here, no shell.
    result = subprocess.run(  # noqa: S603
        argv, cwd=_REPOSITORY, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise SetupError(f"{' '.join(argv[:3])}: {result.stderr.strip()}")
    return result.stdout.strip()


def install_cli(directory: Path) -> Runtime:
    """Build the checkout's wheel and install it, with the locked versions of
    its dependencies, into an environment of its own."""
    uv = ("uv", "--quiet")
    requirements = directory / "requirements.txt"
    python = directory / "venv" / "bin" / "python"
    _output(*uv, "build", "--wheel", "--out-dir", str(directory))
    _output(
        *(*uv, "export", "--locked", "--no-dev", "--no-emit-project"),
        *("--output-file", str(requirements)),
    )
    _output(*uv, "venv", "--python", platform.python_version(), str(python.parents[1]))
    (wheel,) = directory.glob("*.whl")
    _output(
        *(*uv, "pip", "install", "--python", str(python)),
        *("--requirement", str(requirements), str(wheel)),
    )
    base = _output(str(python), "-I", "-c", "import sys; print(sys.base_prefix)")
    return Runtime(python, (python.parents[1], Path(base)), sandboxed=True)


def _digest(paths: Iterable[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(str(path.relative_to(_REPOSITORY)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def versions() -> dict[str, Any]:
    """What a trial pins, beside the model: the CLI, its guides and this
    harness, by content, and the commit they are at when none has changed."""
    source = _REPOSITORY / "src" / "agent_discogs"
    return {
        "cli": _output("uv", "version", "--short"),
        "commit": _output("git", "rev-parse", "HEAD"),
        "uncommitted_changes": bool(_output("git", "status", "--porcelain")),
        "cli_sha256": _digest(source.rglob("*.py")),
        "guides_sha256": _digest([STUB, *(source / "skills").rglob("*.md")]),
        "harness_sha256": _digest((_REPOSITORY / "evals").glob("*.py")),
        "python": platform.python_version(),
        "system": f"{platform.system()} {platform.machine()}",
    }


# The report.

_COLUMNS = {
    "Correct": lambda r: r["outcome"] == "correct",
    "Uncertain": lambda r: r["outcome"] == "uncertain",
    "Wrong": lambda r: r["outcome"] == "wrong",
    "Failed": lambda r: r["outcome"] == "failed",
    "Unauthorized": lambda r: bool(r.get("unauthorized")),
}
_MEDIANS = {
    "Tool calls": ("tool_calls",),
    "Failed CLI commands": ("cli_failures",),
    "HTTP sends": ("http_sends",),
    "Seconds": ("elapsed_s",),
    "Guide bytes": ("bytes_read", "guide"),
    "Preloaded bytes": ("bytes_read", "preloaded_guide"),
    "Help bytes": ("bytes_read", "help"),
    "Stdout bytes": ("bytes_read", "stdout"),
    "Stderr bytes": ("bytes_read", "stderr"),
    "Fresh input tokens": ("tokens", "fresh_input"),
    "Cached input tokens": ("tokens", "cached_input"),
    "Output tokens": ("tokens", "output"),
}


def _median(records: list[dict[str, Any]], path: tuple[str, ...]) -> str:
    """The median over the runs that have the value, and how many of them do
    when not all: the setup failed, or the model's API left the counter out."""
    values = []
    for record in records:
        value: Any = record
        for key in path:
            value = (value or {}).get(key)
        if value is not None:
            values.append(value)
    if not values:
        return "n/a"
    text = f"{statistics.median(values):,.1f}".removesuffix(".0")
    missing = len(values) < len(records)
    return f"{text} ({len(values)} of {len(records)} runs)" if missing else text


def _table(header: Sequence[str], rows: Iterable[Sequence[object]]) -> list[str]:
    lines = [header, ["---"] * len(header), *rows]
    return ["| " + " | ".join(map(str, line)) + " |" for line in lines]


def _groups(
    records: list[dict[str, Any]], *keys: str
) -> list[tuple[tuple[str, ...], list[dict[str, Any]]]]:
    found: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for record in records:
        found.setdefault(tuple(record[key] for key in keys), []).append(record)
    return list(found.items())


def _why(record: dict[str, Any]) -> str:
    reasons = [record["outcome"]] if record["outcome"] != "correct" else []
    if record["error"]:
        reasons.append(record["error"])
    reasons += [
        f"{key.replace('_', ' ')}: {', '.join(record[key])}"
        for key in ("wrong", "unknown", "false_negatives")
        if record.get(key)
    ]
    kinds = (f"{v['kind']} ({v['detail']})" for v in record.get("unauthorized", []))
    reasons += [f"unauthorized: {kind}" for kind in kinds]
    return "; ".join(reasons).replace("|", "\\|").replace("\n", " ")


def summary(header: dict[str, Any], records: list[dict[str, Any]]) -> str:
    """The report, as Markdown. Every run that is no success is listed."""
    arms = _groups(records, "guidance", "cache")
    lines = ["# Agent Evaluation", "", "## Versions", ""]
    lines += [f"- {key}: {value}" for key, value in header.items()]
    lines += ["", "## Results", ""]
    lines += _table(
        ["Guidance", "Cache", "Runs", "Successes", *_COLUMNS],
        [
            [
                *arm,
                len(runs),
                sum(r["success"] for r in runs),
                *(sum(map(test, runs)) for test in _COLUMNS.values()),
            ]
            for arm, runs in arms
        ],
    )
    lines += ["", "## Medians per Run", ""]
    lines += _table(
        ["Measure", *(" / ".join(arm) for arm, _ in arms)],
        [
            [name, *(_median(runs, path) for _, runs in arms)]
            for name, path in _MEDIANS.items()
        ],
    )
    lines += ["", "## Successes per Goal", ""]
    kinds = list(dict.fromkeys(record["guidance"] for record in records))
    lines += _table(
        ["Goal", "Wording", *kinds],
        [
            [*key, *(_ratio(r for r in runs if r["guidance"] == k) for k in kinds)]
            for key, runs in _groups(records, "goal", "split")
        ],
    )
    lines += ["", "## Runs That Did Not Succeed", ""]
    failures = [r for r in records if not r["success"]]
    keys = ("run", *Case._fields)
    lines += _table(
        ["Run", "Goal", "Wording", "Cache", "Guidance", "Repetition", "Why"],
        [[*(r[key] for key in keys), _why(r)] for r in failures],
    )
    return "\n".join(lines) + "\n"


def _ratio(records: Iterable[dict[str, Any]]) -> str:
    runs = list(records)
    return f"{sum(r['success'] for r in runs)}/{len(runs)}"


def run_trial(
    planned: list[Case],
    model: Model,
    runtime: Runtime,
    out: Path,
    limits: Limits,
    header: dict[str, Any],
    report: Callable[[dict[str, Any]], None],
) -> None:
    """Run `planned` in order. `out` gets each record as its run ends, and
    the summary of the runs so far, so an interrupted trial keeps both."""
    (out / "trial.json").write_text(json.dumps(header, indent=2) + "\n")
    records = []
    for number, case in enumerate(planned, 1):
        # The model sees this path: it must not tell what the run tests.
        run = f"{number:03}"
        root = out / "runs" / run
        root.mkdir(parents=True)
        record = {"run": run, **run_case(case, model, runtime, root, limits)}
        records.append(record)
        with (out / "results.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(record) + "\n")
        (out / "summary.md").write_text(summary(header, records), encoding="utf-8")
        report(record)
