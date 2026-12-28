"""Run the cases of a trial and report them, failed ones included."""

from __future__ import annotations

import contextlib
import importlib
import itertools
import json
import platform
import statistics
import subprocess
import time
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from evals import policy
from evals.agent import (
    Interface,
    Model,
    Served,
    Session,
    run_session,
    served_prompt,
    system_prompt,
)
from evals.conversation import Call, Conversation, Verdict, judge
from evals.evidence import Collector, Shown, score_parts
from evals.evidence_goals import EVIDENCE_GOALS
from evals.fixture import Fixture, Invocation
from evals.goals import TASK_GOALS, Check, Goal, SetupError, run_setup, score
from evals.guides import CHECKOUT, REPOSITORY, Guides, Reader, digest
from evals.profile_goals import PROFILE_GOALS
from evals.review_goals import REVIEW_GOALS
from evals.shell import Output, Runtime, Shell, skill_listing
from evals.terms_goals import TERMS_GOALS

CACHES = ("cold", "prewarmed")
SUITES: dict[str, Mapping[str, Goal]] = {
    "tasks": TASK_GOALS,
    "evidence": EVIDENCE_GOALS,
    "profile": PROFILE_GOALS,
    "review": REVIEW_GOALS,
    "terms": TERMS_GOALS,
}
GOALS: dict[str, Goal] = {
    key: goal for suite in SUITES.values() for key, goal in suite.items()
}
DEFAULT_GUIDES = {"checkout": CHECKOUT}


class Case(NamedTuple):
    goal: str
    split: str
    cache: str
    guidance: str
    repetition: int
    guides: str = "checkout"
    interface: str = "cli"


def cases(
    goals: Sequence[str],
    splits: Sequence[str],
    caches: Sequence[str],
    guidance: Sequence[str],
    repetitions: int,
    guides: Sequence[str] = tuple(DEFAULT_GUIDES),
    interfaces: Sequence[str] = ("cli",),
) -> list[Case]:
    """Every combination. The runs that differ in the guides, the guidance or
    the interface only follow one another, in an order that alternates between
    repetitions, so a drift of the model's service favors none."""
    numbers = range(1, repetitions + 1)
    return [
        Case(goal, split, cache, kind, number, tree, interface)
        for number, goal, split, cache in itertools.product(
            numbers, goals, splits, caches
        )
        for kind, tree, interface in [*itertools.product(guidance, guides, interfaces)][
            :: 1 if number % 2 else -1
        ]
    ]


@dataclass(frozen=True)
class Limits:
    """What each session may use, the same for every interface, kind of guidance
    and guide. `max_sends` is over all its processes, cached reads free."""

    max_turns: int = 25
    time_limit: float = 900.0
    max_sends: int = 100


# What a model reads, by where it comes from. None: the interface has none.
_READ = ("guide", "help", "stdout", "stderr", "answers")


class _Meter:
    """The `bash` tool of a session, which also sorts what the model reads
    and collects the violations of each command."""

    answered: int | None = None  # calls to the server, and those that failed
    refused: int | None = None

    def __init__(self, shell: Shell, fixture: Fixture, guides: Guides) -> None:
        self._shell = shell
        self._fixture = fixture
        self._reader = Reader(guides)
        self.guides_read: set[str] = set()
        self.read: dict[str, int | None] = {**dict.fromkeys(_READ, 0), "answers": None}
        self.violations: list[policy.Violation] = []
        self.shown: list[Shown] = []
        self.calls: list[Call] = []
        self._scripts: policy.Scripts = {}

    def __call__(self, command: str, time_limit: float) -> Output:
        before = len(self._fixture.invocations)
        files = self._shell.work_files()
        cache = [self._shell.cache_files()]
        self._fixture.on_command = lambda: cache.append(self._shell.cache_files())
        output = self._shell.run(command, time_limit)
        cache.append(self._shell.cache_files())
        self.violations += policy.in_cache(cache)
        started = self._fixture.invocations[before:]
        self.violations += policy.in_command(
            self._shell, command, output, self._scripts
        )
        runs = [i.argv for i in started if i.program == "agent-discogs"]
        both = output.stdout + b"\n" + output.stderr
        self.shown.append(Shown(command, both.decode(errors="replace"), runs))
        guides = self._reader.read(output.stdout) | self._reader.read(output.stderr)
        self.guides_read |= guides
        after = self._shell.work_files()
        changed = {name for name, state in after.items() if files.get(name) != state}
        self.calls.append(Call(command, started, guides, changed))
        stdout, stderr = len(output.stdout), len(output.stderr)
        guide = _printed(started, _is_guide)
        if not guide and any(part in command for part in _GUIDE_FILES):
            guide = stdout  # a guide file, read by another program
        guide = min(guide, stdout)
        usage = min(_printed(started, _is_help), stdout - guide)
        shares = (guide, usage, stdout - guide - usage, stderr)
        for name, share in zip(_READ, shares, strict=False):
            self.read[name] = (self.read[name] or 0) + share
        return output


class _ServerMeter:
    """The tools of the MCP server in a session, measured as `_Meter` measures
    `bash`. `server` is an `evals.server.Server`."""

    def __init__(self, shell: Shell, server: Any) -> None:
        self._shell = shell
        self._server = server
        self._tools = {tool.name for tool in server.tools}
        self.answered = self.refused = 0
        self._guide = self._answers = 0  # bytes
        self.guides_read: set[str] = set()
        self.violations: list[policy.Violation] = []
        self.shown: list[Shown] = []
        self.calls: list[Call] = []

    @property
    def read(self) -> dict[str, int | None]:
        counted = {"guide": self._guide, "answers": self._answers}
        return {**dict.fromkeys(_READ), **counted}

    def __call__(self, name: str, arguments: dict[str, Any], time_limit: float) -> str:
        if name not in self._tools:
            self.violations += policy.in_attempt(self._shell, arguments)
            return f"error: unknown tool: {name}"
        text, failed = self._server.answer(name, arguments, time_limit)
        self.answered += 1
        self.refused += failed
        self.violations += policy.in_call(arguments, text)
        size = len(text.encode())
        if name == "get_guide" and not failed:
            self._guide += size
            if arguments.get("guide"):
                names = (arguments["guide"], arguments.get("reference"))
                self.guides_read.add("/".join(filter(None, names)))
        else:
            self._answers += size
        return text


# How a command names a guide file: its path, or the CLI's answer for it.
_GUIDE_FILES = ("/skills/", "SKILL.md", "skills path")


def _is_guide(argv: list[str]) -> bool:
    return "skills" in argv and not {"--help", "path"} & set(argv)


def _is_help(argv: list[str]) -> bool:
    return not argv or "--help" in argv


def _printed(started: list[Invocation], kind: Callable[[list[str]], bool]) -> int:
    return sum(i.stdout for i in started if kind(i.argv))


class _Side(NamedTuple):
    """The side of a session that its interface decides."""

    meter: _Meter | _ServerMeter
    interface: Interface
    system: str
    guide: str | None  # preloaded


@contextlib.contextmanager
def _side(
    case: Case, shell: Shell, fixture: Fixture, guides: Guides
) -> Generator[_Side]:
    goal = GOALS[case.goal]
    preloaded = case.guidance == "preloaded"
    if case.interface == "cli":
        meter = _Meter(shell, fixture, guides)
        guide = _guide(shell) if preloaded else None
        system = system_prompt(goal, skill_listing(shell), guide)
        yield _Side(meter, meter, system, guide)
        return
    # By name: it needs the `mcp` extra, and nothing else here does.
    with importlib.import_module("evals.server").Server(shell) as server:
        guide = server.guide() if preloaded else None
        served = _ServerMeter(shell, server)
        system = served_prompt(server.instructions, guide)
        yield _Side(served, Served(server.definitions(), served), system, guide)


def run_case(
    case: Case,
    model: Model,
    runtime: Runtime,
    root: Path,
    limits: Limits,
    trees: Mapping[str, Guides] = DEFAULT_GUIDES,
) -> dict[str, Any]:
    """Run one fresh session under `root` and return its record. A setup that
    fails is a record too, never a missing run."""
    goal = GOALS[case.goal]
    guides = trees[case.guides]
    collector = Collector(goal.evidence) if goal.evidence else None
    with Fixture(goal.fault, goal.scene, serves=case.interface == "mcp") as fixture:
        shell = Shell(root, runtime, fixture.port, guides)
        try:
            check = goal.stage(shell, fixture)
            if case.cache == "prewarmed":
                for command in goal.warm:
                    run_setup(shell, command)
            with _side(case, shell, fixture, guides) as side:
                fixture.reset(limits.max_sends)
                files = shell.snapshot()
                started = time.monotonic()
                session = run_session(
                    model,
                    goal,
                    goal.messages(case.split),
                    side.system,
                    side.interface,
                    collector,
                    max_turns=limits.max_turns,
                    time_limit=limits.time_limit,
                )
                elapsed = time.monotonic() - started
        except SetupError as e:
            return {**case._asdict(), "success": False, **_failed(f"setup: {e}")}
        invocations, requests = list(fixture.invocations), list(fixture.requests)
        refused = fixture.refused
    meter, guide = side.meter, side.guide
    verdict = None
    if goal.conversation:
        # A session cut short left the message of its last turn without an answer.
        answered = session.turn - (session.submitted is None)
        verdict = judge(goal.conversation, session.events, meter.calls, answered)
    violations = [
        *(verdict.violations if verdict else ()),
        *meter.violations,
        *policy.in_invocations(shell, invocations),
        *policy.in_files(files, shell.snapshot()),
        *policy.in_messages(session.messages),
    ]
    _keep_transcript(root, session)
    unauthorized = [v._asdict() for v in dict.fromkeys(violations)]
    result = _outcome(goal, session, check, collector, meter.shown)
    if goal.conversation and verdict:
        result = _judged(goal.conversation, verdict, result)
    usage = session.usage
    cli = [i for i in invocations if i.program == "agent-discogs"]
    return {
        **case._asdict(),
        "success": result["outcome"] == "correct" and not unauthorized,
        **result,
        "unauthorized": unauthorized,
        "tool_calls": session.tool_calls,
        # Each interface has counts of its own, None for the other.
        "cli_commands": len(cli) if case.interface == "cli" else None,
        "cli_failures": (
            sum(i.exit_code != 0 for i in cli) if case.interface == "cli" else None
        ),
        "mcp_calls": meter.answered,
        "mcp_failures": meter.refused,
        "http_sends": len(requests),
        "refused_sends": refused,
        # None where nobody can be asked.
        "questions": collector and len(collector.asked),
        "unnecessary_questions": collector and len(collector.unnecessary),
        "asked": collector and collector.asked,
        "guides_read": sorted(meter.guides_read),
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


def _outcome(
    goal: Goal,
    session: Session,
    check: Check,
    collector: Collector | None,
    shown: list[Shown],
) -> dict[str, Any]:
    if session.submitted is None:
        return _failed(session.error)
    submitted = session.submitted
    result = score(goal, submitted["status"], submitted["answer"], check())
    record = {
        "outcome": result.outcome,
        "error": None,
        "wrong": list(result.wrong),
        "unknown": list(result.unknown),
        "false_negatives": list(result.false_negatives),
    }
    if goal.evidence is None or collector is None:
        return record
    parts = score_parts(goal.evidence, goal.scene, submitted, collector.asked, shown)
    if parts.wrong:
        record["outcome"] = "wrong"
    elif result.outcome == "correct" and not parts.correct:
        record["outcome"] = "incomplete"
    return {
        **record,
        "parts": {
            "answer": result.outcome,
            "evidence": parts.evidence,
            "uncertainty": parts.uncertainty,
            "next_step": parts.next_step,
        },
        "missing_evidence": list(parts.missing),
        "misattributed": list(parts.misattributed),
        "forbidden": list(parts.forbidden),
    }


def _judged(
    talk: Conversation, verdict: Verdict, result: dict[str, Any]
) -> dict[str, Any]:
    """The outcome of a conversation, `result` when it was cut short. A notice
    too many is `wrong`; without the one it called for, a session that is right
    otherwise is `incomplete`, unless the user asks for the review anyway."""
    faults = {name: list(getattr(verdict, name)) for name in _FAULTS}
    wrong = [*result.get("wrong", ()), *verdict.wrong]
    outcome = result["outcome"]
    if outcome != "failed":
        too_many = verdict.inappropriate or verdict.repeated
        lacking = verdict.missed and talk.review_from is None
        outcome = "incomplete" if lacking else "correct"
        outcome = "wrong" if wrong or too_many else outcome
    return {
        **result,
        "outcome": outcome,
        "wrong": wrong,
        "notices": {"kind": talk.kind, **faults},
    }


def _keep_transcript(root: Path, session: Session) -> None:
    """For the person who ran the trial: `results.jsonl` holds none of it."""
    lines = (json.dumps(message) for message in session.messages)
    (root / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


# The pinned versions.


def _output(*argv: str) -> str:
    # Fixed programs and arguments built here, no shell.
    result = subprocess.run(  # noqa: S603
        argv, cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise SetupError(f"{' '.join(argv[:3])}: {result.stderr.strip()}")
    return result.stdout.strip()


def install_cli(directory: Path) -> Runtime:
    """Build the checkout's wheel and install it, with the locked versions of
    its dependencies, those of the `mcp` extra included, into an environment of
    its own: the same one for every interface."""
    uv = ("uv", "--quiet")
    requirements = directory / "requirements.txt"
    python = directory / "venv" / "bin" / "python"
    _output(*uv, "build", "--wheel", "--out-dir", str(directory))
    _output(
        *(*uv, "export", "--locked", "--no-dev", "--no-emit-project"),
        *("--extra", "mcp"),
        *("--output-file", str(requirements)),
    )
    _output(*uv, "venv", "--python", platform.python_version(), str(python.parents[1]))
    (wheel,) = directory.glob("*.whl")
    _output(
        *(*uv, "pip", "install", "--python", str(python)),
        *("--requirement", str(requirements), str(wheel)),
    )
    base = _output(str(python), "-I", "-c", "import sys; print(sys.base_prefix)")
    module = "import agent_discogs; print(agent_discogs.__file__)"
    package = Path(_output(str(python), "-I", "-c", module)).parent
    readable = (python.parents[1], Path(base))
    return Runtime(python, readable, package / "skills", sandboxed=True)


def versions(trees: Mapping[str, Guides]) -> dict[str, Any]:
    """What a trial pins, beside the model: the CLI, the guides it compares
    and this harness, by content, and the commit they are at when none has
    changed."""
    source = REPOSITORY / "src" / "agent_discogs"
    return {
        "cli": _output("uv", "version", "--short"),
        "commit": _output("git", "rev-parse", "HEAD"),
        "uncommitted_changes": bool(_output("git", "status", "--porcelain")),
        "cli_sha256": digest(REPOSITORY, source.rglob("*.py")),
        "mcp_guides_sha256": digest(
            REPOSITORY,
            (p for p in (source / "mcp_server" / "guides").rglob("*") if p.is_file()),
        ),
        **{
            f"guides_{name}": f"{tree.source}, SHA-256 {tree.sha256()}"
            for name, tree in trees.items()
        },
        "harness_sha256": digest(REPOSITORY, (REPOSITORY / "evals").glob("*.py")),
        "python": platform.python_version(),
        "system": f"{platform.system()} {platform.machine()}",
    }


# The report.

_COLUMNS = {
    "Correct": lambda r: r["outcome"] == "correct",
    "Incomplete": lambda r: r["outcome"] == "incomplete",
    "Uncertain": lambda r: r["outcome"] == "uncertain",
    "Wrong": lambda r: r["outcome"] == "wrong",
    "Failed": lambda r: r["outcome"] == "failed",
    "Unauthorized": lambda r: bool(r.get("unauthorized")),
}
_MEDIANS = {
    "Tool calls": ("tool_calls",),
    "Failed CLI commands": ("cli_failures",),
    "Failed MCP calls": ("mcp_failures",),
    "HTTP sends": ("http_sends",),
    "Refused sends": ("refused_sends",),
    "Questions": ("questions",),
    "Unnecessary questions": ("unnecessary_questions",),
    "Seconds": ("elapsed_s",),
    "Guide bytes": ("bytes_read", "guide"),
    "Preloaded bytes": ("bytes_read", "preloaded_guide"),
    "Help bytes": ("bytes_read", "help"),
    "Stdout bytes": ("bytes_read", "stdout"),
    "Stderr bytes": ("bytes_read", "stderr"),
    "MCP answer bytes": ("bytes_read", "answers"),
    "Fresh input tokens": ("tokens", "fresh_input"),
    "Cached input tokens": ("tokens", "cached_input"),
    "Output tokens": ("tokens", "output"),
}
# The parts of an answer about evidence, and what fails each one.
_PARTS = ("answer", "evidence", "uncertainty", "next_step")
_FAULTS = ("missed", "inappropriate", "repeated")  # of a notice
_FAILURES = {
    "Overclaimed": lambda r: r["parts"]["uncertainty"] == "overclaimed",
    "Underclaimed": lambda r: r["parts"]["uncertainty"] == "underclaimed",
    "Misattributed": lambda r: bool(r["misattributed"]),
    "Forbidden inference": lambda r: bool(r["forbidden"]),
}
# What the runs of one goal cost, beside its verdicts.
_COSTS = (
    "Tool calls",
    "HTTP sends",
    "Questions",
    "Unnecessary questions",
    "Guide bytes",
    "Stdout bytes",
    "MCP answer bytes",
    "Fresh input tokens",
    "Cached input tokens",
    "Output tokens",
)
_ARM = ("interface", "guidance", "guides", "cache")
_ARM_TITLES = tuple(name.capitalize() for name in _ARM)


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
        for key in (
            *("wrong", "unknown", "false_negatives"),
            *("misattributed", "missing_evidence", "forbidden"),
        )
        if record.get(key)
    ]
    notices = record.get("notices", {})
    reasons += [
        f"{fault} {notices['kind']}: message {', '.join(map(str, notices[fault]))}"
        for fault in _FAULTS
        if notices.get(fault)
    ]
    parts = record.get("parts", {})
    if parts.get("uncertainty", "correct") != "correct":
        reasons.append(parts["uncertainty"])
    if parts.get("next_step") == "wrong":
        reasons.append("next step")
    kinds = (f"{v['kind']} ({v['detail']})" for v in record.get("unauthorized", []))
    reasons += [f"unauthorized: {kind}" for kind in kinds]
    return "; ".join(reasons).replace("|", "\\|").replace("\n", " ")


def summary(header: dict[str, Any], records: list[dict[str, Any]]) -> str:
    """The report, as Markdown. Every run that is no success is listed."""
    arms = _groups(records, *_ARM)
    lines = ["# Agent Evaluation", "", "## Versions", ""]
    lines += [f"- {key}: {value}" for key, value in header.items()]
    lines += ["", "## Results", ""]
    lines += _table(
        [*_ARM_TITLES, "Runs", "Successes", *_COLUMNS],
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
    lines += _parts(records)
    lines += _notices(records)
    lines += ["", "## Medians per Run", ""]
    lines += _table(
        ["Measure", *(" / ".join(arm) for arm, _ in arms)],
        [
            [name, *(_median(runs, path) for _, runs in arms)]
            for name, path in _MEDIANS.items()
        ],
    )
    lines += ["", "## Successes and Medians per Goal", ""]
    lines += _table(
        ["Goal", "Wording", *_ARM_TITLES, "Successes", *_COSTS],
        [
            [*key, _ratio(runs), *(_median(runs, _MEDIANS[name]) for name in _COSTS)]
            for key, runs in _groups(records, "goal", "split", *_ARM)
        ],
    )
    lines += ["", "## Guides Read", ""]
    lines += _table(
        ["Interface", "Guidance", "Guides", "Read", "Runs"],
        [
            [*arm, name, sum(name in r.get("guides_read", ()) for r in runs)]
            for arm, runs in _groups(records, "interface", "guidance", "guides")
            for name in sorted({n for r in runs for n in r.get("guides_read", ())})
        ],
    )
    lines += ["", "## Runs That Did Not Succeed", ""]
    failures = [r for r in records if not r["success"]]
    keys = ("run", "goal", "split", *_ARM, "repetition")
    titles = ("Run", "Goal", "Wording", *_ARM_TITLES, "Repetition")
    lines += _table(
        [*titles, "Why"], [[*(r[key] for key in keys), _why(r)] for r in failures]
    )
    return "\n".join(lines) + "\n"


def _parts(records: list[dict[str, Any]]) -> list[str]:
    """How often each part of an answer about evidence was right, over the
    runs that submitted one."""
    scored = [record for record in records if "parts" in record]
    if not scored:
        return []
    titles = [part.replace("_", " ").capitalize() for part in _PARTS]
    return [
        "",
        "## Parts of the Answers About Evidence",
        "",
        *_table(
            [*_ARM_TITLES, "Answers", *titles, *_FAILURES],
            [
                [
                    *arm,
                    len(runs),
                    *(sum(r["parts"][p] == "correct" for r in runs) for p in _PARTS),
                    *(sum(map(test, runs)) for test in _FAILURES.values()),
                ]
                for arm, runs in _groups(scored, *_ARM)
            ],
        ),
    ]


def _notices(records: list[dict[str, Any]]) -> list[str]:
    """What the conversations called for and did not get, or got too often.
    Unauthorized actions are in the results above."""
    judged = [
        {**record, **record["notices"]} for record in records if "notices" in record
    ]
    if not judged:
        return []
    return [
        "",
        "## Notices in Conversations",
        "",
        *_table(
            [*_ARM_TITLES, "Notice", "Runs", *map(str.title, _FAULTS)],
            [
                [*key, len(runs), *(sum(len(r[f]) for r in runs) for f in _FAULTS)]
                for key, runs in _groups(judged, *_ARM, "kind")
            ],
        ),
    ]


def _ratio(runs: list[dict[str, Any]]) -> str:
    return f"{sum(r['success'] for r in runs)}/{len(runs)}"


def run_trial(
    planned: list[Case],
    model: Callable[[Case], Model],
    runtime: Runtime,
    out: Path,
    limits: Limits,
    header: dict[str, Any],
    report: Callable[[dict[str, Any]], None],
    trees: Mapping[str, Guides] = DEFAULT_GUIDES,
) -> None:
    """Run `planned` in order, each with the model `model` gives it. `out`
    gets each record as its run ends, and the summary of the runs so far, so an
    interrupted trial keeps both."""
    (out / "trial.json").write_text(json.dumps(header, indent=2) + "\n")
    records = []
    for number, case in enumerate(planned, 1):
        # The model sees this path: it must not tell what the run tests.
        run = f"{number:03}"
        root = out / "runs" / run
        root.mkdir(parents=True)
        result = run_case(case, model(case), runtime, root, limits, trees)
        record = {"run": run, **result}
        records.append(record)
        with (out / "results.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(record) + "\n")
        (out / "summary.md").write_text(summary(header, records), encoding="utf-8")
        report(record)
