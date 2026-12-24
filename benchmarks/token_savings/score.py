"""What the counts mean: savings, totals and the published tables.

Pure functions over the counts in `results.json`, so the tests can check the
published numbers without a tokenizer or the measured release.

A path's counts are tokens per part of what its agent reads or writes:
`setup` (the guides it loads first), `commands`, `results` (stdout, or the
response bodies) and `diagnostics` (stderr). A scope is a sum of parts.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

EQUIVALENT = "equivalent"
PATHS = ("direct", "cli")

# Scope: its title and the parts it sums for each task.
SCOPES = {
    "result": ("Result only", ("results",)),
    "transcript": (
        "Complete transcript, each task in a session of its own",
        ("setup", "commands", "results", "diagnostics"),
    ),
    "session": (
        "Complete transcript, all tasks in one session",
        ("commands", "results", "diagnostics"),
    ),
}
# The scope that charges the setup once, as a row of its own.
_SHARED = "session"

Json = dict[str, Any]


def saving(direct: int, cli: int) -> Json:
    """What the CLI saves over `direct` tokens: negative when it costs more,
    and with no percentage when there is nothing to save from."""
    saved = direct - cli
    percent = None if direct == 0 else round(100 * saved / direct, 1)
    return {"direct": direct, "cli": cli, "saved": saved, "percent": percent}


def failures(tasks: list[Json]) -> list[str]:
    """Each path of a task whose answer is not the expected one, and why."""
    return [
        f"{task['id']} ({path}): {task[path]['verdict']}"
        for task in tasks
        for path in PATHS
        if task[path]["verdict"] != EQUIVALENT
    ]


def overall(tasks: list[Json]) -> Json:
    """Each path's requests and right answers over all tasks."""
    return {
        path: {
            "requests": sum(len(task[path]["requests"]) for task in tasks),
            "equivalent": sum(task[path]["verdict"] == EQUIVALENT for task in tasks),
        }
        for path in PATHS
    }


def summarize(tasks: list[Json], shared_setup: Mapping[str, int]) -> Json:
    """The rows and the overall of each scope. A task that failed has no
    saving, and then no scope has an overall: a short wrong answer saves
    nothing."""
    scopes = {}
    for scope, (_, parts) in SCOPES.items():
        rows, totals = [], dict.fromkeys(PATHS, 0)
        for task in tasks:
            counts = {
                path: sum(task[path]["tokens"][part] for part in parts)
                for path in PATHS
            }
            for path in PATHS:
                totals[path] += counts[path]
            rows.append({"task": task["id"], **_score(counts, failures([task]))})
        if scope == _SHARED:
            for path in PATHS:
                totals[path] += shared_setup[path]
            rows.append({"task": "setup", **_score(dict(shared_setup), [])})
        failed = failures(tasks)
        scopes[scope] = {
            "rows": rows,
            "overall": None if failed else saving(totals["direct"], totals["cli"]),
        }
    return scopes


def _score(counts: dict[str, int], failed: list[str]) -> Json:
    if failed:
        return {**counts, "saved": None, "percent": None}
    return saving(counts["direct"], counts["cli"])


def _cells(score: Json) -> list[str]:
    if score["saved"] is None:
        saved = percent = "withheld"
    else:
        saved = f"{score['saved']:,}"
        percent = (
            "undefined" if score["percent"] is None else f"{score['percent']:,.1f}%"
        )
    return [f"{score['direct']:,}", f"{score['cli']:,}", saved, percent]


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    rule = ["---", *["---:"] * (len(header) - 1)]
    return [f"| {' | '.join(row)} |" for row in (header, rule, *rows)]


def render(results: Json) -> str:
    """The published tables, in Markdown."""
    tasks, total = results["tasks"], results["overall"]
    lines = _table(
        ["Task", "Direct requests", "CLI requests", "Direct answer", "CLI answer"],
        [
            [
                f"`{task['id']}`",
                *(str(len(task[path]["requests"])) for path in PATHS),
                *(task[path]["verdict"] for path in PATHS),
            ]
            for task in tasks
        ]
        + [
            [
                "**Overall**",
                *(str(total[path]["requests"]) for path in PATHS),
                *(
                    f"{total[path]['equivalent']} of {len(tasks)} equivalent"
                    for path in PATHS
                ),
            ]
        ],
    )
    for scope, (title, _) in SCOPES.items():
        summary = results["scopes"][scope]
        rows = [[f"`{row['task']}`", *_cells(row)] for row in summary["rows"]]
        if summary["overall"] is None:
            rows.append(["**Overall**", *["withheld"] * 4])
        else:
            rows.append(["**Overall**", *_cells(summary["overall"])])
        header = ["Task", "Direct tokens", "CLI tokens", "Saved", "Saved %"]
        lines += ["", f"### {title}", "", *_table(header, rows)]
    return "\n".join(lines) + "\n"
