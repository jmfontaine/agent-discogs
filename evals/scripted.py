"""A model that follows a script: it checks the harness and shows the scoring
without a model. What it earns says nothing about a guide."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from evals.agent import Model, Reply, Usage

# A command to run, `{"call": <tool of the MCP server>, "arguments": {...}}`,
# `{"ask": <observation>}`, `{"say": <text>}`, which ends a
# turn of a conversation unless it has a command to `run` too, or an answer to
# submit.
Step = str | dict[str, Any]
# By goal, then by the name of the guides, `<guides>/mcp` for the MCP server.
Script = Mapping[str, Mapping[str, Sequence[Step]]]
_NO_USAGE = Usage(None, None, None)


class ScriptError(ValueError):
    """A script that does not say what to do in a run."""


def scripted(steps: Sequence[Step], usage: Usage = _NO_USAGE) -> Model:
    """A model that takes `steps` in order. After the last one it only
    talks."""
    left = list(steps)

    def model(*_: object) -> Reply:
        if not left:
            return Reply({"content": "I am done."}, usage)
        step = left.pop(0)
        said = None
        if isinstance(step, dict) and "say" in step:
            said = step["say"]
            if "run" not in step:
                return Reply({"content": said}, usage)
            step = step["run"]
        if isinstance(step, str):
            name, arguments = "bash", {"command": step}
        elif "call" in step:
            name, arguments = step["call"], step.get("arguments", {})
        elif "ask" in step:
            name, arguments = "ask_collector", {"observation": step["ask"]}
        else:
            name, arguments = "submit_answer", step
        function = {"name": name, "arguments": json.dumps(arguments)}
        call = {"id": "1", "type": "function", "function": function}
        return Reply({"content": said, "tool_calls": [call]}, usage)

    return model


def read_script(path: Path) -> Script:
    """The steps of a JSON file, laid out as a `Script`."""
    try:
        script = json.loads(path.read_text(encoding="utf-8"))
        lists = [steps for arms in script.values() for steps in arms.values()]
    except (OSError, ValueError, AttributeError) as e:
        raise ScriptError(f"{path}: not a script: {e}") from e
    if not all(isinstance(steps, list) for steps in lists):
        raise ScriptError(f"{path}: not a script: steps that are no list")
    if not all(isinstance(step, (str, dict)) for steps in lists for step in steps):
        raise ScriptError(f"{path}: not a script: a step that is no text or object")
    return script


def steps_of(
    script: Script, goal: str, guides: str, interface: str = "cli"
) -> Sequence[Step]:
    arm = guides if interface == "cli" else f"{guides}/{interface}"
    try:
        return script[goal][arm]
    except KeyError as e:
        raise ScriptError(f"the script has no steps for {goal} with {arm}") from e
