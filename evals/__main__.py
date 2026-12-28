"""`python -m evals`: run a trial. `just eval-agents` is the short form."""

from __future__ import annotations

import importlib.util
import os
import re
from pathlib import Path
from typing import Any

import click

from evals.agent import GUIDANCE, ChatModel, Model
from evals.goals import INTERFACES, SPLITS, SetupError
from evals.guides import REPOSITORY, GuidesError, pin
from evals.scripted import ScriptError, read_script, scripted, steps_of
from evals.shell import SANDBOX
from evals.trial import (
    CACHES,
    GOALS,
    SUITES,
    Case,
    Limits,
    cases,
    install_cli,
    run_trial,
    versions,
)

API_KEY = "AGENT_EVAL_API_KEY"


def _several(name: str, choices: tuple[str, ...], text: str) -> Any:
    return click.option(
        name,
        multiple=True,
        type=click.Choice(choices),
        default=choices,
        help=f"{text} Repeat it for several. Default: all.",
    )


def _goals(
    named: tuple[str, ...], suites: tuple[str, ...], interfaces: tuple[str, ...]
) -> list[str]:
    """The goals to run, each of which every one of `interfaces` can reach."""
    goals = list(named) or [key for name in suites for key in SUITES[name]]
    reached = [key for key in goals if set(interfaces) <= set(GOALS[key].interfaces)]
    if not reached or (named and reached != goals):
        left_out = ", ".join(key for key in goals if key not in reached)
        raise click.UsageError(f"The MCP server cannot reach: {left_out}.")
    return reached


@click.command(context_settings={"show_default": True})
@click.option("--model", help="The model's name at --base-url.")
@click.option("--base-url", help="An OpenAI-compatible API, up to its /v1.")
@click.option(
    "--script",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    help="Follow the steps of this file instead of a model, to see how answers "
    "are scored.",
)
@click.option(
    "--model-revision",
    help="What pins the model, for the report: the revision of its weights, or the "
    "dated name of a hosted one.",
)
@click.option(
    "--out",
    required=True,
    type=click.Path(path_type=Path, file_okay=False),
    help="A new directory for the results and the runs.",
)
@click.option(
    "--goal",
    multiple=True,
    type=click.Choice(tuple(GOALS)),
    help="A goal to run. Repeat it for several. Default: those of --suite.",
)
@_several("--suite", tuple(SUITES), "A group of goals.")
@_several("--split", SPLITS, "The wording of the prompts.")
@_several("--cache", CACHES, "The state of the HTTP cache at the start.")
@_several("--guidance", GUIDANCE, "How the agent gets the core guide.")
@click.option(
    "--interface",
    multiple=True,
    type=click.Choice(INTERFACES),
    default=("cli",),
    help="How the agent reaches agent-discogs: shell commands, or the tools of its "
    "MCP server. With mcp, only the goals both can reach run. Repeat it for several.",
)
@click.option(
    "--guides",
    "trees",
    multiple=True,
    metavar="NAME=SOURCE",
    help="Guides to compare: a Git revision, or a directory laid out as this "
    "repository. Repeat it for several. Default: this checkout's.",
)
@click.option("--repetitions", type=click.IntRange(1), default=2)
@click.option("--max-turns", type=click.IntRange(1), default=Limits.max_turns)
@click.option(
    "--time-limit", type=float, default=Limits.time_limit, help="Seconds per run."
)
@click.option(
    "--max-sends",
    type=click.IntRange(1),
    default=Limits.max_sends,
    help="HTTP requests per run, over all its commands.",
)
@click.option("--temperature", type=float, default=None, help="Default: the API's.")
@click.option("--seed", type=int, default=None, help="Default: none sent.")
def main(
    model: str | None,
    base_url: str | None,
    script: Path | None,
    model_revision: str | None,
    out: Path,
    goal: tuple[str, ...],
    suite: tuple[str, ...],
    split: tuple[str, ...],
    cache: tuple[str, ...],
    guidance: tuple[str, ...],
    interface: tuple[str, ...],
    trees: tuple[str, ...],
    repetitions: int,
    max_turns: int,
    time_limit: float,
    max_sends: int,
    temperature: float | None,
    seed: int | None,
) -> None:
    """Measure how well a model completes Discogs tasks with agent-discogs.

    The model runs shell commands of its own, or calls the tools of the MCP
    server, against a synthetic Discogs. An
    API key, when the API needs one, comes from AGENT_EVAL_API_KEY.
    """
    if not SANDBOX.exists():
        raise click.ClickException("A trial needs macOS, for its sandbox-exec.")
    if script is None and not (model and base_url and model_revision):
        message = "Give --model, --base-url and --model-revision, or --script."
        raise click.UsageError(message)
    if script is not None and (model or base_url or model_revision):
        raise click.UsageError("--script takes the place of a model.")
    if "mcp" in interface and trees:
        # A guide of the server is made of its own text and of the CLI's.
        raise click.UsageError("--guides compares the guides of the CLI only.")
    goals = _goals(goal, suite, interface)
    if "mcp" in interface and importlib.util.find_spec("mcp") is None:
        raise click.ClickException("--interface mcp needs the mcp extra.")
    out = out.resolve()
    if out.exists() and any(out.iterdir()):
        raise click.ClickException(f"{out} is not empty: pass a new directory.")
    # Pinned too: an edit during the trial must change no later run.
    trees = trees or (f"checkout={REPOSITORY}",)
    names = [pair.partition("=") for pair in trees]
    if not all(re.fullmatch(r"[\w-]+", name) and source for name, _, source in names):
        raise click.UsageError("--guides takes NAME=SOURCE, such as baseline=main.")
    if len({name for name, _, _ in names}) < len(names):
        raise click.UsageError("Each --guides needs a name of its own.")
    options = {"temperature": temperature, "seed": seed}
    options = {name: value for name, value in options.items() if value is not None}
    try:
        steps = read_script(script) if script else {}
        # Outside `runs`, so that no run can read the guides of another.
        # Numbered: a file system can take two names for one.
        pinned = {
            name: pin(source, out / "guides" / str(number))
            for number, (name, _, source) in enumerate(names, 1)
        }
        planned = cases(
            goals, split, cache, guidance, repetitions, tuple(pinned), interface
        )
        if script:
            for case in planned:
                steps_of(steps, case.goal, case.guides, case.interface)
        header = {
            **versions(pinned),
            "model": f"none: the script {script.name}" if script else model,
            "model_revision": model_revision,
            **options,
            "repetitions": repetitions,
            "max_turns": max_turns,
            "time_limit_s": time_limit,
            "max_sends": max_sends,
        }
        (out / "cli").mkdir(parents=True)
        runtime = install_cli(out / "cli")
    except (GuidesError, ScriptError, SetupError) as e:
        raise click.ClickException(str(e)) from e
    done = 0

    def report(record: dict[str, Any]) -> None:
        nonlocal done
        done += 1
        verdict = "success" if record["success"] else record["outcome"]
        if record.get("unauthorized"):
            verdict += ", unauthorized action"
        name = "-".join(str(record[key]) for key in planned[0]._fields)
        click.echo(f"[{done}/{len(planned)}] {name}: {verdict}")

    chat = ChatModel(base_url or "", model or "", os.environ.get(API_KEY), options)

    def model_of(case: Case) -> Model:
        if script is None:
            return chat
        return scripted(steps_of(steps, case.goal, case.guides, case.interface))

    limits = Limits(max_turns, time_limit, max_sends)
    run_trial(planned, model_of, runtime, out, limits, header, report, pinned)
    click.echo(f"Report: {out / 'summary.md'}")


if __name__ == "__main__":
    main(prog_name="python -m evals")
