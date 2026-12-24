"""Opt-in evaluation: does an agent complete Discogs tasks with the CLI?

`tests/test_scenarios.py` checks that the documented recipes work. This
package gives a model a goal, not a command, and scores what it answers and
what it did, against a synthetic Discogs. Never part of required CI: see
`evals/README.md`.

- `world` holds the synthetic Discogs data, `fixture` serves it over loopback
  and counts what each command sends and prints.
- `program` is the `agent-discogs` a run finds on its PATH: the pinned CLI
  over the fixture.
- `shell` builds a run's home, PATH and sandbox; `policy` finds the actions a
  run was not allowed to take, and `command` reads shell text for it.
- `goals` holds the prompts and the answer keys, `agent` the harness that
  drives a model, `trial` runs the cases and writes the report.
"""
