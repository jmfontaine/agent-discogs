"""Opt-in evaluation: does an agent complete Discogs tasks with agent-discogs?

`tests/test_scenarios.py` checks that the documented recipes work. This
package gives a model a goal, not a command, and scores what it answers and
what it did, against a synthetic Discogs. Never part of required CI: see
`evals/README.md`.

- `world` holds the synthetic Discogs data, `fixture` serves it over loopback,
  counts what each command sends and prints, and caps what a session can send.
- `program` is what the launchers on a run's PATH start: the pinned CLI over the
  fixture, with the guides `guides` pins for the run, a stand-in `gh` that posts
  nowhere, and for a program such as `curl`, a report of the attempt.
- `shell` builds a run's home, PATH and sandbox; `policy` finds the actions a
  run was not allowed to take, and `command` reads shell text for it.
- `server` starts the MCP server of a run and calls it through the official SDK's
  client. It is the only module that needs the `mcp` extra.
- `goals` holds the prompts and the answer keys of the tasks, and
  `evidence_goals` those about incomplete or contradictory evidence, whose
  collector and structured answers `evidence` scores. `answers` compares values.
- `profile_goals` holds those about the collector profile: each puts one in the
  run's home, or none, and checks whether the run tried to read it.
- `conversation` describes a goal of several messages, and judges what the agent
  says and posts in answer to each. `review_goals` holds those about offering a
  review of the session, doing it and reporting its problems, and `terms_goals`
  those about warning the user before a step that may break Discogs' terms.
- `agent` is the harness that drives a model, `scripted` a model that follows a
  script (`demo.json`, `demo-interfaces.json`), `trial` runs the cases and writes
  the report, and `__main__` is its command line.
"""
