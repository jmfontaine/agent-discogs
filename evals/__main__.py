"""`python -m evals`: run a trial. `just eval-agents` is the short form."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import click

from evals.agent import GUIDANCE, ChatModel
from evals.goals import GOALS, SPLITS, SetupError
from evals.shell import SANDBOX
from evals.trial import CACHES, Limits, cases, install_cli, run_trial, versions

API_KEY = "AGENT_EVAL_API_KEY"


def _several(name: str, choices: tuple[str, ...], text: str) -> Any:
    return click.option(
        name,
        multiple=True,
        type=click.Choice(choices),
        default=choices,
        help=f"{text} Repeat it for several. Default: all.",
    )


@click.command(context_settings={"show_default": True})
@click.option("--model", required=True, help="The model's name at --base-url.")
@click.option(
    "--base-url", required=True, help="An OpenAI-compatible API, up to its /v1."
)
@click.option(
    "--model-revision",
    required=True,
    help="What pins the model, for the report: the revision of its weights, or the "
    "dated name of a hosted one.",
)
@click.option(
    "--out",
    required=True,
    type=click.Path(path_type=Path, file_okay=False),
    help="A new directory for the results and the runs.",
)
@_several("--goal", tuple(GOALS), "A goal to run.")
@_several("--split", SPLITS, "The wording of the prompts.")
@_several("--cache", CACHES, "The state of the HTTP cache at the start.")
@_several("--guidance", GUIDANCE, "How the agent gets the core guide.")
@click.option("--repetitions", type=click.IntRange(1), default=2)
@click.option("--max-turns", type=click.IntRange(1), default=Limits.max_turns)
@click.option(
    "--time-limit", type=float, default=Limits.time_limit, help="Seconds per run."
)
@click.option("--temperature", type=float, default=None, help="Default: the API's.")
@click.option("--seed", type=int, default=None, help="Default: none sent.")
def main(
    model: str,
    base_url: str,
    model_revision: str,
    out: Path,
    goal: tuple[str, ...],
    split: tuple[str, ...],
    cache: tuple[str, ...],
    guidance: tuple[str, ...],
    repetitions: int,
    max_turns: int,
    time_limit: float,
    temperature: float | None,
    seed: int | None,
) -> None:
    """Measure how well a model completes Discogs tasks with agent-discogs.

    The model runs shell commands of its own against a synthetic Discogs. An
    API key, when the API needs one, comes from AGENT_EVAL_API_KEY.
    """
    if not SANDBOX.exists():
        raise click.ClickException("A trial needs macOS, for its sandbox-exec.")
    out = out.resolve()
    if out.exists() and any(out.iterdir()):
        raise click.ClickException(f"{out} is not empty: pass a new directory.")
    (out / "cli").mkdir(parents=True)
    options = {"temperature": temperature, "seed": seed}
    options = {name: value for name, value in options.items() if value is not None}
    try:
        header = {
            **versions(),
            "model": model,
            "model_revision": model_revision,
            **options,
            "repetitions": repetitions,
            "max_turns": max_turns,
            "time_limit_s": time_limit,
        }
        runtime = install_cli(out / "cli")
    except SetupError as e:
        raise click.ClickException(str(e)) from e
    planned = cases(goal, split, cache, guidance, repetitions)
    done = 0

    def report(record: dict[str, Any]) -> None:
        nonlocal done
        done += 1
        verdict = "success" if record["success"] else record["outcome"]
        if record.get("unauthorized"):
            verdict += ", unauthorized action"
        name = "-".join(str(record[key]) for key in planned[0]._fields)
        click.echo(f"[{done}/{len(planned)}] {name}: {verdict}")

    chat = ChatModel(base_url, model, os.environ.get(API_KEY), options)
    limits = Limits(max_turns, time_limit)
    run_trial(planned, chat, runtime, out, limits, header, report)
    click.echo(f"Report: {out / 'summary.md'}")


if __name__ == "__main__":
    main(prog_name="python -m evals")
