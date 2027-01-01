# agent-discogs

A token-efficient Discogs CLI for AI agents that minimizes API calls.

```bash
agent-discogs search "Nine Inch Nails"
agent-discogs get release @r352665      # ref from search output
agent-discogs tracks @r352665          # tracklist shortcut
agent-discogs price @r352665           # price guide shortcut
```

## Installation

```bash
pipx install agent-discogs
```

Or with [uv](https://docs.astral.sh/uv/):

```bash
uv tool install agent-discogs
```

Or with pip:

```bash
pip install agent-discogs
```

pipx, uv and pip need Python 3.11 or later.

### Homebrew

```bash
brew install jmfontaine/tap/agent-discogs
```

The formula comes from the maintainer's [Homebrew](https://brew.sh/) tap. It installs the PyPI release into a virtualenv on Homebrew's own Python, whatever Python you have.

To tap once and then use the short name:

```bash
brew tap jmfontaine/tap
brew install agent-discogs
```

Or in a Brewfile:

```ruby
tap "jmfontaine/tap"
brew "agent-discogs"
```

A prebuilt bottle exists only for Apple Silicon Macs on macOS 26 or later. Everywhere else (Intel Macs, earlier macOS, Linux) Homebrew builds from source, which needs Rust (for pydantic-core; Homebrew installs it as a build dependency) and takes a few minutes.

`brew upgrade` installs a new release once the tap has picked it up from PyPI.

### AI Coding Agent Skill

Install the skill so your AI coding agent can use agent-discogs automatically:

```bash
npx skills add jmfontaine/agent-discogs
```

The installed skill is a thin pointer; the usage guides themselves ship inside the package and are served by `agent-discogs skills get core`, plus `collection`, `marketplace`, `pressings`, `tracks` (track research) and `review` ([session reviews](#session-reviews)) for the tasks that need them, so agents always read instructions that match the version they run (see [skills](https://github.com/jmfontaine/agent-discogs/blob/main/docs/commands.md#skills)).

### MCP server

A desktop agent that cannot run shell commands, such as Claude Desktop, can use Discogs through a local MCP server, which it starts itself with `agent-discogs mcp serve`. It needs the `mcp` extra:

```bash
uv tool install "agent-discogs[mcp]"   # or: pipx install "agent-discogs[mcp]"
```

The [MCP guide](https://github.com/jmfontaine/agent-discogs/blob/main/docs/mcp.md) has the rest: [the setup of Claude Desktop](https://github.com/jmfontaine/agent-discogs/blob/main/docs/mcp.md#set-up-claude-desktop) step by step, [`uvx`, `pipx run` and how to remove it](https://github.com/jmfontaine/agent-discogs/blob/main/docs/mcp.md#install-launch-and-remove), [what your client can see](https://github.com/jmfontaine/agent-discogs/blob/main/docs/mcp.md#what-your-client-can-see), [which clients work](https://github.com/jmfontaine/agent-discogs/blob/main/docs/mcp.md#which-clients-work) and [troubleshooting](https://github.com/jmfontaine/agent-discogs/blob/main/docs/mcp.md#troubleshooting). ChatGPT in a browser cannot start a local server.

## Authentication

Get a personal access token from [your Discogs developer settings](https://www.discogs.com/settings/developers). On macOS, store it in the login Keychain, in your own terminal:

```bash
agent-discogs auth login
```

It asks for the token with hidden input (or reads one line piped in, such as `op read ... | agent-discogs auth login`), checks it with one request to Discogs and stores it only if Discogs accepts it, so the token stays out of shell profiles and out of the environment every agent sees. `agent-discogs auth logout` removes it (see [auth](https://github.com/jmfontaine/agent-discogs/blob/main/docs/commands.md#auth)).

On Linux, export `DISCOGS_TOKEN` in your shell. On Windows, set
`$env:DISCOGS_TOKEN` in PowerShell. Use your own terminal, never chat, and
keep the token out of shell history.

Credentials are required for every request: Discogs rejects a request without them, and the command fails with `auth_required`. With a token, every command works at 60 requests/minute.

`price` needs one thing more than a token or OAuth credentials: Discogs only returns price suggestions to accounts that have filled out their [seller settings](https://www.discogs.com/settings/seller). Until you do, the endpoint answers 404 and `price` tells you so; every other command is unaffected.

The CLI sends the first credentials it finds, in this order (discogs-sdk reads the first three from the environment):

1. `DISCOGS_TOKEN`;
2. OAuth 1.0a (`DISCOGS_CONSUMER_KEY`, `DISCOGS_CONSUMER_SECRET`, `DISCOGS_ACCESS_TOKEN` and `DISCOGS_ACCESS_TOKEN_SECRET`, all four);
3. a consumer key and secret alone (`DISCOGS_CONSUMER_KEY` and `DISCOGS_CONSUMER_SECRET`);
4. the token stored in the macOS Keychain by `agent-discogs auth login`;
5. otherwise none.

A consumer key and secret get 60 requests/minute but identify an app, not a user, so `price` needs a token or OAuth, and so do `--owned`, `--wanted`, `--in-wantlist`, `get owned`, `get collection`, `get lists`, `get wantlist` and `backup`, which read your own collection, lists and wantlist. `get inventory` alone needs no user: Discogs shows anyone a seller's For Sale listings, so any credentials do, a consumer key/secret included.

`agent-discogs status` reports local configuration without checking credentials.
With a token or OAuth, run `agent-discogs --fresh auth whoami` to verify the
account in this terminal. Without `--fresh`, you may see a cached answer.
A desktop server can use a different account.

> [!TIP]
> Use a `.env` file with [direnv](https://direnv.net/) to avoid exporting tokens manually in every shell.

## Commands

```bash
agent-discogs search release "The Downward Spiral" --year 1994
agent-discogs search artist "Nine Inch Nails" --limit 10
agent-discogs get artist @a3857
agent-discogs get versions @m3719 --country US --format Vinyl
agent-discogs get stats @r847868 @r352665 --currency EUR
agent-discogs get owned @r352665 @r847868
agent-discogs search release --artist "Nine Inch Nails" --year 1994 --limit 20 --owned
agent-discogs get collection --style Techno --format 12\" --max-requests 20
agent-discogs get wantlist --for-sale --max-price 20 --currency EUR --max-requests 60
agent-discogs get inventory <seller> --in-wantlist --condition VG+ --max-requests 60
agent-discogs get lists
agent-discogs get list 123
agent-discogs get release @r352665 --json
agent-discogs backup all --output ~/discogs-backups
agent-discogs status
agent-discogs auth whoami
agent-discogs cache clear
agent-discogs profile show
agent-discogs skills get core
agent-discogs skills get pressings
agent-discogs skills get tracks
agent-discogs skills get review
```

Each command, its own flags and its text output are described in [Commands](https://github.com/jmfontaine/agent-discogs/blob/main/docs/commands.md). The global flags (`--cached`, `--fresh`, `--max-age`, `--debug`, `--budget-json`, `--wait`, `--color`), the output modes (`--json`, `--jsonl`, `--full`) and the `--max-requests` cap have their own pages:

- `--json`, `--jsonl` and `--full`: [JSON output](https://github.com/jmfontaine/agent-discogs/blob/main/docs/json-output.md);
- `--cached`, `--fresh`, `--max-age`, `--wait`, `--budget-json` and `--max-requests`: [Caching and request budget](https://github.com/jmfontaine/agent-discogs/blob/main/docs/caching-and-budget.md);
- `--debug`: [Debugging](https://github.com/jmfontaine/agent-discogs/blob/main/docs/debugging.md);
- `--color`: [Color](https://github.com/jmfontaine/agent-discogs/blob/main/docs/debugging.md#color); the default, `auto`, colors a terminal only, never a pipe.

For Tab completion in an interactive bash, zsh or fish shell, add `eval "$(agent-discogs completion zsh)"` (or `bash`) to the shell's startup file; see [Shell completion](https://github.com/jmfontaine/agent-discogs/blob/main/docs/commands.md#shell-completion) for fish.

## Collector profile

Tell every agent about your preferences once: formats, pressings, condition, budget, what to suggest. They go in one optional Markdown file on your machine, in your own words:

```bash
agent-discogs profile init   # create the file from a template, and print its path
agent-discogs profile show   # what an agent reads
```

Or ask your agent to set it up: it asks a few questions, which takes no Discogs account, and saves only the text you approve. Later it may suggest an edit when your choices show a pattern.

An agent reads the file only when your preferences matter, and can then include its text in what it sends to its model, so keep credentials out of it. It never changes what the other commands print. See [profile](https://github.com/jmfontaine/agent-discogs/blob/main/docs/commands.md#profile).

## Backups

Keep a copy of your own collection, wantlist and lists, in case Discogs is down or you lose access to your account:

```bash
agent-discogs --wait backup all --output ~/discogs-backups
```

It adds one new dated JSON file for each, readable without Discogs or agent-discogs, and only by you on macOS and Linux. It is not a full account backup: see [Backups](https://github.com/jmfontaine/agent-discogs/blob/main/docs/backups.md) for what it leaves out, the format, and how to schedule it.

## Session reviews

When a task turned out harder than it should be, ask the agent to look back at it:

> Review this session: how could you have used agent-discogs better? Is there a problem worth reporting?

The agent reads this conversation only, and tells you what to do differently next time, and whether the cause was the tool, a limit of Discogs or its own mistake. After a hard task it may offer such a review itself, in one sentence and at most once per conversation.

agent-discogs collects no usage data and sends no report. What the agent reads still goes to its model, as in any conversation. If you want to report a problem, the agent prepares a draft without your username, collection or credentials, and publishes nothing on GitHub before you approve that exact text. Without access to GitHub, it gives you the draft to copy. See [review](https://github.com/jmfontaine/agent-discogs/blob/main/docs/commands.md#session-reviews).

## Discogs' terms

What agent-discogs reads is under Discogs' terms of use. Before a step that may break them and cost you API access or your account, such as a permanent archive of prices or a second token against the rate limit, the guides tell your agent to warn you once, with a link to the provision and a safer way. You decide; nothing is blocked. These warnings are best effort: terms change, some are ambiguous, and no warning does not mean that a step complies. See [Discogs' terms and your account](https://github.com/jmfontaine/agent-discogs/blob/main/docs/responsible-use.md).

## Ref system

Output includes typed refs that encode the entity type and Discogs ID. Copy them into subsequent commands.

| Prefix | Type | Example |
|---|---|---|
| `@r` | Release | `@r352665` |
| `@a` | Artist | `@a3857` |
| `@m` | Master | `@m3719` |
| `@l` | Label | `@l647` |

Raw numeric IDs also work: `agent-discogs get release 352665`.

Smart resolution: `get versions @r352665` auto-resolves the release to its master.

## Documentation

- [Commands](https://github.com/jmfontaine/agent-discogs/blob/main/docs/commands.md): `search` (filters, sorting, client-side scans, `--added-since`, `--owned`, `--wanted`), `get` and its nouns (`get stats`, `get owned`, `get collection` and its filters, `get wantlist` and its `--for-sale` scan, `get inventory` and its grade, origin, price and `--in-wantlist` filters, `get lists` and `get list`), `tracks` / `price`, `auth`, `status`, `cache`, `profile`, `skills`, shell completion.
- [Backups](https://github.com/jmfontaine/agent-discogs/blob/main/docs/backups.md): what `backup all` covers and leaves out, the file format, choosing lists, unattended use, partial success.
- [MCP server](https://github.com/jmfontaine/agent-discogs/blob/main/docs/mcp.md): the setup of Claude Desktop and the ChatGPT desktop app, credentials, what a client can see, which clients work, troubleshooting, and each tool.
- [JSON output](https://github.com/jmfontaine/agent-discogs/blob/main/docs/json-output.md): projections, `--full`, the pagination envelope, `owned` and `wanted` rows, collection rows, `get stats` and its `market` object, wantlist rows and their `market`, inventory listings and their `wantlist` object, lists and their items, non-ASCII and control-character escaping.
- [Caching and request budget](https://github.com/jmfontaine/agent-discogs/blob/main/docs/caching-and-budget.md): `--cached` / `--fresh` / `--max-age`, cache errors, rate limits, what each command costs, `--max-requests`.
- [Errors](https://github.com/jmfontaine/agent-discogs/blob/main/docs/errors.md): the error layout, error codes, and the 401, 429 and connection-error hints.
- [Debugging](https://github.com/jmfontaine/agent-discogs/blob/main/docs/debugging.md): the `--debug` panel, output encoding, how Discogs text is neutralized, and `--color`.
- [What the Discogs API cannot answer](https://github.com/jmfontaine/agent-discogs/blob/main/docs/api-limits.md): sales history, the worth of one record or a folder, who sells a release, alerts, finding sellers, tempo and key, writes; and what to do instead.
- [Discogs' terms and your account](https://github.com/jmfontaine/agent-discogs/blob/main/docs/responsible-use.md): what an agent warns about, what its warnings cannot do, and what to look out for.
- [Token savings](https://github.com/jmfontaine/agent-discogs/blob/main/benchmarks/token_savings/README.md): how many tokens an agent reads through agent-discogs and through the Discogs API for the same questions, with the tasks where it saves none, and how to reproduce the numbers.

## License

agent-discogs is licensed under the [Apache License 2.0](LICENSE.txt).
