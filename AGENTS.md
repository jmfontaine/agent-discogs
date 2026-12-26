# AGENTS.md

This file provides guidance to agents when working with code in this repository.

## Project Overview

A token-efficient Discogs CLI designed for AI agents. Built on click and the `discogs-sdk` Python SDK.

## Commands

Task runner is `just`. All commands use `uv run` under the hood.

```bash
just setup                             # Install deps + pre-commit hooks (main checkout only; see below)
just test                              # Run pytest; fails below 100% coverage of src/agent_discogs
just test <path> --cov-fail-under=0    # Run specific test file or directory (a partial run can't reach 100%)
just test-live                         # Run only the `live` tests against the real Discogs API (needs DISCOGS_TOKEN; skipped without it)
just test-keychain                     # Run only the `macos_keychain` tests against the real macOS `security` program, in a disposable keychain (macOS only)
just qa                                # All checks: dead-code, deps-unused, format-check, lint, type-check, verify-types
just lint                              # ruff check
just lint-fix                          # ruff check --fix
just format                            # ruff format + pyproject-fmt
just type-check                        # ty check
just dead-code                         # deadcode src tests (via uvx, Python 3.13)
just deps-unused                       # deptry src
just deps-update                       # Update deps to latest versions
just eval-agents --model M --model-revision R --base-url URL --out DIR  # Run the agent evaluation (opt-in, needs a model; see Agent Evaluation)
just verify-types                      # Audit public API type annotation coverage
just benchmark-tokens-setup            # Fetch the token benchmark's pinned packages and vocabulary (online, once)
just benchmark-tokens                  # Reproduce the published token counts offline (--write publishes new ones)
just release-prepare [X.Y.Z]           # Open the pull request that sets the release version
just release                           # Tag, push, and monitor the publish workflow (the user only; see Releasing)
just release-next [minor|patch|major]  # Open the pull request that starts the next development version
just pre-commit                        # Run pre-commit hooks on all files
just pre-commit-install                # Install pre-commit hooks (main checkout only)
just pre-commit-update                 # Update pre-commit hooks to latest versions
```

Run a single test: `uv run pytest tests/test_cli_basics.py -k test_version`

### Worktrees

Every linked worktree (`git worktree add`) shares the main checkout's `.git/hooks`. In a linked worktree, never run `just setup`, `just pre-commit-install`, `pre-commit install`, `prek install`, or anything else that writes `.git/hooks` or sets `core.hooksPath`: an installer replaces the hook every checkout uses, moving the existing one to `pre-commit.legacy` to run in pre-commit's "migration mode" (a prek hook there fails every commit), and points the new hook at the worktree's `.venv`, which disappears with the worktree. Get a working environment with `uv sync --all-extras --all-groups` instead. Both recipes check for a linked worktree (`git rev-parse --git-dir` differs from `--git-common-dir`): `just setup` installs the dependencies and skips the hook, `just pre-commit-install` exits 1. The guard does not cover running an installer directly. If a commit hook fails for a reason unrelated to your change, stop and report it; never bypass it with `--no-verify`.

## Architecture

### CLI (click)

Entry point: `src/agent_discogs/__init__.py`. Defines a `click.Group` with `AliasGroup` for command aliases (`find`→`search`, `query`→`search`, `fetch`→`get`, `show`→`get`). Top-level shortcuts `tracks` and `price` delegate to `get` logic. The group callback owns the global flags: `--color` is recorded first (`style.configure()`), `--debug` (also `AGENT_DISCOGS_DEBUG`) turns on the debug panel (`trace_view.Report`), `--budget-json` registers `_print_budget()` before anything else closes, so its line prints last, and `--cached` / `--fresh` (its cache scope) and `--wait` (its pacing) open the command's `client.Invocation`, which the callback registers with `ctx.with_resource()` as `ctx.obj`. A global flag that changes how the next page is read (`--cached`, `--fresh`, `--wait`) is repeated in printed continuations by `continuation._global_flags()`. The callback runs before the subcommand validates its flags, so it never builds the client itself: the first `Invocation.client()` call builds it and enters the scope, which lasts until the command ends. The invocation closes after `Report.finish()` (the panel measures the cache before closing changes it) and before the budget line. A rejected flag therefore builds no client. A global flag typed after the subcommand is click's `NoSuchOption`; `AliasGroup.invoke` rewrites it, for the names in `_GLOBAL_OPTIONS` (kept next to the group's options: add a new global flag there too), into one saying to put it before the command, without click's did-you-mean. The opposite mistake, `--json`, `--jsonl` or `--progress` before the command, is the group's own `NoSuchOption`: `AliasGroup.parse_args` rewrites it through `_output_first()`, which names the command (or the `get` noun) when it lacks one of them and gives fixed examples that work, never the caller's own command line.

`client.Invocation` holds the state of one operation, a batch of refs included: the client, its credentials, the cache scope, pacing, the username, the folder list, the custom fields, the collection's ownership read and the request trace, so none outlives its command. A new value an operation looks up once goes there, never in a module global. Commands take the invocation with `@click.pass_obj` and pass it on as the first argument; `account`, `batch`, `client`, `collection`, `entities`, `errors`, `inventory`, `pagination`, `refs`, `releases`, `trace` and `wantlist` never import click or the CLI modules (`tests/test_imports.py`), so any caller can use them inside its own `with Invocation() as invocation:`. Invocations nest in one execution context: close the inner one before using the outer one again. `ctx.meta` is only for what belongs to the CLI, such as the color mode (`style.py`).

**Operations and their presentation.** `releases.read_release()` with `get._get_release()` is the pattern for separating what a command reads from how the CLI shows it. The nouns about one entity follow it, through `entities` and `releases`; the listings of `get_releases.py`, `get_collection.py`, `get_wantlist.py` and `get_inventory.py`, and `get owned`, still do both in their handler, and move one family at a time.

- The operation, in a shared module, takes the `Invocation`, an id and keyword arguments that ask for each optional read (never a flag name, `Mode` or click context). It returns the SDK's model as it is, a `PageResult`, or, when there is more to say, a small frozen dataclass that holds them and each partial failure as an `errors.Failure`. What fails it whole is raised, a spent `request_budget()` included, so it never reads as missing data.
- What it returns is already read: it reads a field of each lazy SDK proxy, which is what sends the request, so presentation sends nothing.
- Several refs go through `batch.run_batch()`, whose `read` argument calls the operation. It owns the rules of such a run, so no caller resolves a ref, checks the user or opens a request budget itself.
- The CLI handler calls it once and builds only the format its `Mode` asks for, from `formatting`, `projections` or `full_dump()`, and words a failure through `error_view`. The choice of fields (`-v`, `--include`, `--compact`), escaping, color, printing and the exit status stay there.

### Command Modules

- `commands/search.py` — `search` (positional `[type] query`). `--added-since` wraps the SDK's `releases_added_since()` helper (`_search_added_since()`), whose `boundary` is reported outside the `--release-type` filter and `--limit`. `--owned` and `--wanted` mark release rows after the page is read, through `collection.ownership_of()` and `inventory.wants_of()`, and are also accepted with `--max-requests`, which then caps that read. Every conflict is rejected before any request (`_added_since_error()`, `_typed_filter_error()` and the `--owned`/`--wanted`/`--max-requests` checks inline in `search()`).
- `commands/get.py` — `get NOUN REF...` (any number of refs) and the `tracks` and `price` shortcuts, which dispatch `GetOptions()`: the click options, option parsing, the flag checks every listing shares, the dispatch, and the handlers of the other nouns (`artist`, `credits`, `identifiers`, `label`, `list`, `master`, `owned`, `price`, `release`, `stats`, `tracklist`, and the `lists` listing). Four noun families have their own module, holding their handlers and the flag checks only they use: `commands/get_collection.py` (`get collection`), `commands/get_wantlist.py` (`get wantlist`), `commands/get_inventory.py` (`get inventory`) and `commands/get_releases.py` (`get releases` and `get versions`). `commands/get_help.py` prints `get <noun> --help`: `_GetCommand.format_help()` finds the noun and passes the options `NOUN_OPTIONS` gives it, so there is no second list; `NounOption` describes a shared option per noun (a flag of one noun starts its `help=` with `<noun>: ` instead), and each noun's `NounHelp` (`NOUN_HELP`) sits next to the checks its rules describe. `commands/get_common.py` holds what several of them share (`price_error()`, `parse_currency()`, `option_flag()`, `fresh()`, `amount()`). The noun modules never import `get.py`. `_run_refs()` hands the refs to `batch.run_batch()`, with `_answer()` as its `read`: it calls the operation and renders the result, so a failure to render is that ref's own. `_print_refs()` prints one block per outcome in order and exits 1 if any failed; one ref keeps the single-document shape and reports its error as the command's (`error_view.report()`). Under `--jsonl` (`Mode.lines`), `_stream()` picks the inputs to run (all, or under `--resume` those its file has no `result` or `error` for) and `_stream_refs()` writes each outcome's record (`_record()`: `result`, `incomplete` or `error`, with `position` and `ref`) through `json_output.dump_line()` as the ref ends, never holding one for the next, one ref included; `--progress` adds `_report()`'s line on stderr. `--max-requests` on the nouns that take refs, `tracks` and `price` is the batch's cap, so a handler never checks it. `_mode()` rejects `--json` with `--jsonl`, `--full`, `--progress` or `--resume` without their format, and `--jsonl` or `--progress` on the nouns that print one document. The options travel as one frozen `GetOptions`, built once in `get` from `**options` (its `explicit` field is `_explicit_options()`), to `_flag_error(noun, refs, options, mode)`, `_dispatch(invocation, noun, refs, options, mode)` and `_answer(invocation, noun, target, options, mode)`; the handlers and validators keep narrow keyword signatures. A new flag is its click declaration (its help per noun, a rule in `NounHelp` for what it cannot go with, and that rule's commands in `tests/test_cli_get_help.py`), a `GetOptions` field (`tests/test_cli_get.py` checks the two match), a `NOUN_OPTIONS` entry (the same test module checks that the table names every field but `explicit` and nothing else), and the validator and handler calls that use it; one that changes no result is also left out in `_run_options()`. Validators run before any request: `_flag_error()` first calls `_noun_error()`, which runs the noun's own validator (`collection_error()`, `wantlist_error()`, `inventory_error()`, `versions_error()`, or `price_error()` for `stats`), then the checks every listing shares, calling the noun modules' later checks where their message must win (`inventory_cap_error()`, `artist_year_error()`, and last `releases_error()`).
  Noun kinds: `REFLESS_NOUNS` (`collection`, `lists`, `wantlist`) take no ref, `USERNAME_NOUNS` (`inventory`) a seller's username and no user, and every other noun is a lookup of `refs.LOOKUPS`, which says what refs it takes. A noun or flag that reads the user's own data (`get collection`, `get lists`, `get owned`, `get wantlist`, `--owned`, `--wanted`, `--in-wantlist`) is checked for a user before any request by `account.connect()`; `_marks()` names what a flag needs one for. On `releases` and `versions`, `--owned` and `--wanted` read each row's own stats (`collection.stat_copies()`, `collection.stat_wanted()`) and send nothing more.
  `get collection` (`get_collection.py`): `get_collection()` is the listing; `get_collection_counts()` (`--count-by`), `get_collection_groups()` (`--distinct` and `--duplicates`), `get_collection_random()` (`--random`) and `get_collection_value()` (`--value`) are the views. The four handlers that read records start with `_prepare_collection()`, the one owner of the steps before a read, which returns a `_CollectionStart`; the three views read through `_read_collection()` into a `CollectionRead`, and only `collection._read_ownership()` builds an `Ownership`. `collection_error()` holds what each `get collection` mode rejects, besides the checks `_flag_error()` shares with every listing (`--after` without a filter, `--page` with one); `--random`'s negative count is `get.py`'s `_negative_counts()`, part of option parsing.
  `get wantlist --for-sale` (`get_wantlist.py`) is a `fetch_filtered_page(..., keep_sends=True)` scan with `wantlist.ForSale` (see Client-Side Filtering); `get_wantlist()` and `get_versions()` return `(output, missed)` (`_answer()` passes it on for the ref nouns, `_dispatch()` calls `get_wantlist()` itself), so a `--cached` miss on a want or a versions row makes the command exit 1 without failing the ref. The API lists no copies for sale, only stats, so do not add condition, sleeve, location or shipping flags (`wantlist` module docstring).
  `get inventory` (`get_inventory.py`, `get_inventory()`): `inventory.Filter` is the `keep` of a scan, `--in-wantlist` first reads the whole wantlist (`inventory.read_wantlist()`) and a partial read scans nothing (`pagination.unscanned()`); `--max-price` is matched client-side, never sent to Discogs. Only the inventory page reads are wrapped: their 404 raises `inventory.UnknownSellerError`, which `errors.classify()` maps to `not_found` with the reason `unknown_seller`, so the hint is about the username (`error_view._SELLER_NOT_FOUND`); a 404 on a read before them (the `--in-wantlist` wantlist) or after them (the `--owned` collection) keeps its own error. `--owned` looks rows up by `inventory.release_id()`, never the listing's own id. `get stats` (`_get_stats()`) and `get versions --market` (`get_releases.py`: `get_versions()`, `_mark_markets()`, `wantlist.read_markets()`) share `project_market()` with the `--for-sale` rows.
- `commands/continuation.py` — `next_page_cmd()`, the command after `Next page:` / `Continue scan:`, built from a `PageResult`, the caller's own arguments and the global flags of the running command, or a note when `sanitize.line()` would change a token. It is the only place that spells a continuation; `--json` reports the pagination fields instead, with `next_cursor` for a filtered page only.
- `commands/status.py`, `commands/cache.py`, `commands/completion.py` — `status` and `completion` never call `Invocation.client()`, so neither opens or creates the cache; `cache clear` runs `clear_cache()` inside the error boundary and prints success only when it returns. The CLI deletes no cache database itself.
- `commands/auth.py` — `auth whoami`, `auth login` and `auth logout`. `whoami` is read-only and for agents too, on any system: `account.require_user()`, then `account.username()`, the lookup `get collection` makes, so the cache flags apply and the cache entry is shared; `credentials()` tells it the mode and the source. `login` and `logout` are for a person at a terminal (no `--json`), macOS only (`_require_keychain()`). `login` reads the token from a hidden prompt, or one line of stdin when stdin is not a terminal (`_interactive()`, the seam tests patch), refuses a blank or non-printable-ASCII one, checks it with `GET /oauth/identity` through `Invocation.token_client()` (uncached; it makes the entered token the invocation's credentials, so a 429's hint describes it and the Keychain is never read) and calls `keychain.write()` only after Discogs accepts it. The token is never a command-line argument, never printed and never quoted in a message. Refusals are `ValueError`s inside the command's error boundary.
- `commands/skills.py` — Serves the bundled skills from the installed package: a guide, one reference of it (`--ref`, looked up by name, never by path) or all of them (`--full`) (module docstring). `skills/agent-discogs/SKILL.md` at the repo root is a thin discovery stub that points agents at `agent-discogs skills get core`; do not put feature content there.

### Core Modules

- `config.py` — Leaf module: it imports nothing from the package, and the package has no import cycles (`tests/test_imports.py`). Put new shared constants here (`cache_dir()`, `CACHE_TTL`, `CACHE_TTL_LABEL`) rather than in a module that needs them.
- `keychain.py` — Leaf module (imports nothing from the package): the token `auth login` stores in the macOS login Keychain, through `/usr/bin/security` (`_SECURITY`, which tests point at a fake program; `tests/test_keychain_macos.py` instead points `_KEYCHAIN` at a disposable keychain and keeps the real program). Every call names the login keychain (`_KEYCHAIN`), never the default one, which a user may have changed. `available()` is the platform check; `read()` (the only call that runs unattended, so the only one with a timeout), `write()` and `delete()` raise `KeychainError`, which `errors.classify()` maps to `keychain_error`. `write()` sends its command to `security -i` on stdin with the token hex-encoded, so the token never enters a process argument list.
- `client.py` — `Invocation`, the state of one operation (see [CLI (click)](#cli-click)), and its `Discogs` client: `Invocation.client()` builds it on its first call (`_build()`, the seam tests patch), keeps it, and enters the requested cache scope. Opening an invocation reads and builds nothing. `credentials()` is the one place credentials are resolved: the SDK's `resolve_auth_mode()` resolves `DISCOGS_*` without building a client, and only when it selects none does `credentials()` read the token `auth login` stored. It is looked up once per invocation, the values included (a `KeychainError` is not remembered), and `_build()` passes those values explicitly, so a variable that changes before the client is built never changes the account; credentials set after none were found raise `RuntimeError`, since the SDK cannot be told to use none. Its `mode` says what requests carry, so never check a variable yourself. The client builds with `max_retries=0`, so the CLI never retries and each request that reaches the network is sent once. It sleeps only under `--wait` (`Invocation.paced`), which builds it with the SDK's `pace_requests=True`; `token_client()` is never paced, and nothing else in the CLI waits or keeps a clock. Both `_build()` and `token_client()` pass `_user_agent()`, the one definition of the User-Agent (`agent-discogs/<installed version>` and the project URL) that Discogs asks every application to send. When `config.cache_dir()` finds no location (no home directory, no absolute `XDG_CACHE_HOME`), `_build()` builds a client without a cache under `--fresh` and otherwise raises `NoCacheLocationError` (`cache_error`); `cache clear` builds through `cache_client()`, which raises it even under `--fresh`, since a cacheless client would report a purge it never made. `Invocation.close()` leaves the cache scope, then closes the client; its docstring says why it comes after `Report.finish()`.
- `refs.py` — Typed refs (`@a3857`, `@r847868`, `@m3719`, `@l647`): `make_ref()` creates, `parse_ref()` parses; a raw numeric id is type `"unknown"`. `LOOKUPS` says which refs each lookup takes, and `resolve()` turns one into a `Target` without a request, or raises a `RefError` holding the `RefProblem` of a ref the lookup does not take, which `error_view._wrong_ref()` words; what is no ref at all is a plain `ValueError`.
- `batch.py` — `run_batch()`, one lookup over several refs, for the CLI and any other caller. What rejects the whole batch is raised before its first outcome; after that each input yields an `Outcome` (`result`, `incomplete` or `error`, at its position) before the next is looked up. It owns the request cap: the SDK's `request_budget()`, open until the batch ends or is closed, so consume it under `contextlib.closing()`. The first request it refuses, or that a partial read ran into, ends the batch at that input. What to read is the caller's `read`, so it imports no lookup.
- `pagination.py` — Reads one page with full metadata through the SDK's public `SyncPage.fetch()`, from a `Listing` (a paginated SDK method with its filters bound); the SDK owns paths, models and envelope checks, so never reach into SDK internals. `fetch_filtered_page()` owns every client-side scan (Client-Side Filtering). `ScanStop.document()` is the one JSON form of a stop: `page_document()` and the `document()` of `CollectionRead`, `Ownership`, `Wants` and `MarketRead` merge it, and any later document that reports a stop should too. A `PageResult` says where the read stopped (`has_next`, `next_cursor`, `stop`) and never holds a command, and the module never reads a flag or imports click, so any caller can page.
- `entities.py` — `read_artist()`, `read_label()`, `read_list()` and `read_master()`, one request each, and `read_lists()`, a page of the user's own lists.
- `releases.py` — `read_release()`, a release and on request its master's year (`ReleaseResult`), for the release nouns and any other caller. A deleted master, or one not cached under `cache_only`, is its `master_failure`; any other failure is raised. `read_stats()` reads the release and its Marketplace stats, `read_price()` its price suggestions and stats, with the release only when `details` asks for it, first or last.
- `account.py` — The user behind the credentials; every command that reads the user's own data goes through it. `require_user()` raises before any request unless the credentials name a user, and names what needs one by a `UserFeature`, never by a flag or command: `error_view._USER_FEATURES` holds those spellings. `connect()` is that check, for the lookups and marks that need it, and the client build: what a `get` or a batch does before its first request; `username()` is looked up once per invocation, a failed lookup included; `currency()` reads the profile's `curr_abbr` and `amount()` parses a formatted amount; both raise `UnknownFormatError`, which is no `ValueError`, so `errors.classify()` maps it to `bad_response`. `get` and `search` run that preflight inside their error boundary, because `Invocation.credentials()` may read the Keychain, which can fail.
- `collection.py` — The user's collection. `records()` is the one listing of a folder, so `get collection` without `--folder` or `--sort` and the `--owned` read send the same requests and share cache entries; `record_filter()` is every `get collection` filter; `matcher()` is the one matching rule of those that take a pattern (no `fnmatch`, no backtracking `re`), and `is_unofficial()` the one test of the `Unofficial Release` tag on a release's formats, shared with `search --added-since`; `read_whole()` is the one keep-everything read into a `CollectionRead`; `_read_ownership()` is the only place that turns a read into an `Ownership`, kept on the invocation by `ownership_of()` (`search`, `get inventory`) and `master_copies()` (`get owned @m...`), so the collection is read once per invocation. The folder list and custom fields are also read once per invocation. `count_records()`, `group_copies()` (`--distinct`), `find_duplicates()`, `draw()` (tests patch `random.sample`), `sample_records()` and `valuation()` serve the views; `sample_records()` raises `CollectionChangedError` (`collection_changed`) on a page short of what page 1's total puts on it, rather than drop a pick.
- `wantlist.py` — `ForSale`, the `keep` predicate of the `--for-sale` scan; `Market` and `market_of()`, a release's Marketplace numbers wherever shown; `read_markets()` for `get versions --market`.
- `inventory.py` — `GRADES`, the one grade ranking (ours, not the order of discogs-sdk's `Condition` literal); `Filter`, the `get inventory` `keep` predicate, which sends nothing; `read_wantlist()` and `wants_of()` (`search --wanted`) read the whole wantlist, so a row the part read lacks stays undecided.
- `rows.py` — The pure helpers that read fields off Discogs rows (`field()`, `count()`, `is_release_row()`, ...), shared by the views, the projections, `collection` and `inventory`. None sends a request, touches click or styles text. It imports nothing from the package but `refs`, and `projections` never imports `formatting` (`tests/test_imports.py` checks both).
- `formatting.py` — All text views, reading rows through `rows`; callers `print()` the plain strings. Every view returns `_text(lines)`, which runs each line through `sanitize.line()`, so a Discogs field can never add a line or print a raw control character: build new views the same way. Never put a Discogs value in a `style.Span`, and never build a `Styled` outside `markup`.
- `markup.py` — Converts Discogs markup in profiles and notes (`parse()`, `profile()`), for the text views and the `--json` projections alike (`--full` keeps it raw). It writes no escape code: conversion runs before `sanitize.line()`, painting after.
- `sanitize.py` — Neutralizes untrusted text for the text views (`line()`, `summary()`). Discogs data values in `--json` output never go through it. `hide_header()` keeps a credential out of the errors and the `--debug` log.
- `style.py` — Terminal color for a person, never an agent: `--color` is recorded in `ctx.meta` by `configure()`, and every `--json` flag has the `off_for_json` callback, which turns color off for the whole command. `paint()` takes already-neutralized text; `--help` and `skills` never paint.
- `errors.py` — `classify(invocation, exc, entity)` is the one mapping of SDK and application exceptions, to a `Failure`: the facts (stable `code`, the `reason` that splits a code, `Entity`, `retryable`, rate limit, credential mode, never the credentials) with no message, command or flag, for any caller. It never prints or exits. An API error's body and a connection error's cause enter `detail` only through `sanitize.summary()`; an `invalid_argument` from a `ValueError` may quote Discogs text (a folder name, a release title), which `error_view.format_error()` (`sanitize.line()`) and `json_output.dumps()` neutralize; `src/` never imports `httpx2`. A 401 or 429 takes the credential mode of the invocation it is given, and a 429 is recorded in that invocation's trace. `retryable` is advice about the failed request, `None` (left out of the JSON) when unknown; a new branch sets it only when it is certain, and its hint in `error_view` must agree.
- `error_view.py` — The CLI's side of a failure: `describe()` words a `Failure` as an `ErrorInfo` (message and hint) and is the only place that turns one into advice, commands and flags, never by looking at the exception; `format_error()` renders text, `error_document()` builds the JSON error object, `format_error_json()` wraps it in the `{"error": {...}}` envelope, `fail()` classifies, prints and exits 1, and `report()` does so for a failure already classified. A failure shown inside a result (a ref of a batch, a row, `master_year_error`) goes through `classify()` and `error_document()` or `describe()` and leaves the exit status to the command.
- `trace.py` — `Trace`, what one invocation asked of Discogs (`Invocation.trace`), read by any caller at any time: it only counts, and never prints, logs or touches a stream. `record()` is the client's `on_request` hook; `sends`, what `--max-requests` compares against, is a running count that `record()` adds each network event's `attempts` to, so a capped scan asking before every row never walks the events; `refusals` counts the requests the SDK's own budget refused, which spending the last allowed send does not (`refused`: whether there was one). `budget()` is the `--budget-json` summary; `note_rate_limit()` pairs a 429's exception with its event for the Retry-After the event lacks, so every place that handles a `RateLimitError` without `errors.classify()` (`pagination.rate_limited_stop()`, the folder-name read in `collection`) calls it. A function that scans or handles a 429 takes the trace, or the invocation that owns it, as its first argument.
- `trace_view.py` — The CLI's rendering of a `Trace`: `Report`, created by the group callback, whose `finish()` prints the budget footer and, under `--debug`, the panel, both to stderr, never stdout, before the client is closed. Under `--debug` it also counts what reaches stdout and prints the SDK's log lines (`_SdkFormatter` hides credentials).
- `json_output.py` — `--json` and `--jsonl` emission. `Mode(json, full, lines)` tells a handler how to emit (`--jsonl` sets `json` too, so handlers build the same documents); `dump_line()` writes and flushes one `--jsonl` record, after handing the same line to `keep` (`--resume`); `dumps()` is the one serializer, shared with the error envelope: never call `json.dumps` for output directly. `full_dump()` is every `--full` path's serializer for an SDK model; never print `model.raw` or a Python-mode `model_dump()`. Build documents inside a command's error boundary and print outside it.
- `runfile.py` — The file of `--resume` (module docstring: its format, what it never holds). `_open()` requests mode `0600` for new files (on Windows they inherit folder permissions) and leaves existing permissions alone. It rejects symbolic links and nonregular files. `_lock()` keeps other `--resume` commands out until the file closes. `open_run()` checks, repairs and appends through the same descriptor and yields a `Run`: `done`, the finished positions, `begin()`, which writes the first line once the client is built, and `write()`, the `keep` of `dump_line()`. A file it refuses raises `RunFileError` (`invalid_argument`) before any request, an existing one unchanged; a write that fails during the run raises the same error. `get._run_options()` says which options make another run.
- `projections.py` — One projector per text view (`project_release`, `project_search_result`, ...) returning the text view's data, plus refs and `url` (`_url()`: the entity's or row's `uri`, or a list's own `url`, a site-relative one completed to `https://www.discogs.com`; JSON-only, never in text). Every projector of something Discogs may give a page carries it: release, master, artist, label, search result, list, `get lists` row, and the `versions`/`releases` rows; the release facets (tracklist, price, credits, identifiers) and list items do not. Empty values are dropped. The module docstring lists where JSON differs from the text; keep it true.

### Client-Side Filtering

`pagination.fetch_filtered_page()` handles filters the Discogs API lacks (release type in search, credit role in artist releases, every `get collection` filter): it reads 100-row pages, applies a `keep` predicate, and has no default cap. `--max-requests N` caps the HTTP sends of the whole command, counted by the invocation's `Trace.sends`, so header lookups count (text-mode headers such as `artist.name` run before the scan) and cache hits are free. `get`'s `_flag_error()` validates it before any request (≥ 1 through `pagination.max_requests_error()`; without refs, only where something scans). On the nouns that take refs the scan is given no `max_requests`: the SDK budget `get` opened refuses the page, and the scan stops there the same way. An early stop (the cap, or a 429 after the first page) sets `PageResult.stop`, a `ScanStop`; `PageResult` and `fetch_filtered_page()` state the rest, including the `None` totals of a scan that read no page.

A continuation cursor is `<display_page>:<row>`, an absolute row independent of the scan's page size (`pagination.parse_cursor()`). Besides the cursor, a continuation repeats the caller's own arguments (`continuation.next_page_cmd()`). `formatting._page_counts()` explains the `header_resent` note under `--fresh`, and the `wantlist_resent` note of `get inventory --in-wantlist --fresh`, whose wantlist read spent the cap and would be read again by the continuation.

`identity=` makes a whole-list read (`collection.read_whole()`, the count-only `--owned` read in `collection._read_ownership()`, `inventory.read_wantlist()`) check that its pages are one list, stopping with `listing_changed` (its `ScanStop.document()` carries a `hint`); no other scan is checked. `collect=` hands each kept row to a callback instead of keeping it, so the `--owned` and wantlist reads hold only counts and ids, never a page they are past; only `get owned @m...`, `--count-by`, `--distinct`, `--duplicates` and a filtered `--random` keep their records.

`keep_sends=True` serves `get wantlist --for-sale`, whose `keep` sends a request per want; its cap and 429 rules are in the `fetch_filtered_page()` docstring. `--max-requests` below 3 is rejected with `--for-sale`; `get_wantlist.wantlist_error()` says why.

### Ref System

Refs are stateless: `@r847868` is just the Discogs ID with a type prefix, so nothing is stored between invocations and refs never expire. Smart resolution: `get versions @r123` auto-resolves a release ref to its `master_id`.

## Testing

- Tests use `click.testing.CliRunner` for in-process CLI testing (no subprocess; `test_agent_eval.py` and `test_agent_eval_evidence.py` are the exception, since an evaluation runs the CLI as processes), and no mocking framework: they patch with pytest's `monkeypatch` and fake the SDK with `SimpleNamespace` objects (`fake`), preferring a real model when its fields allow the case. Assert on `result.stdout` and `result.stderr`, not `result.output`, which mixes the two.
- `tests/conftest.py` holds the helpers more than one test module uses (SDK stand-ins, the `_FakeAPI` and `real_sdk` harnesses over a mock transport, the shared collection and ownership harnesses, the `session` fixture that runs one evaluation session with a scripted model, the result checks, the autouse `_isolate_env`, which also makes `keychain.available()` false so no test reads the developer's Keychain, the `fake_keychain` fixture, which makes it true over a fake `security` program, `DOC_FILES`); its module docstring says what each is for. Import them with `from tests.conftest import ...`; test modules never import from each other, and a helper only one module uses stays in that module.
- `tests/test_cli_*.py` hold the CLI tests, one module per area: `test_cli_added_since.py` (`search release ... --added-since`), `test_cli_auth.py` (`auth login`, `auth logout`, `auth whoami`), `test_cli_budget.py` (`--budget-json` against the requests a mock transport answered), `test_cli_basics.py` (version, help, `status`, aliases, `main()`, exception handling), `test_cli_cache.py` (`cache` and the cache flags), `test_cli_collection.py` (`get collection` rows, pages, arguments, `--value`, `--fields`), `test_cli_collection_filters.py` (its filters, patterns, `--folder`), `test_cli_collection_views.py` (`--count-by`, `--duplicates`), `test_cli_collection_distinct.py` (`--release-type`, `--artist-ref`, `--distinct`), `test_cli_collection_random.py` (`--random`, the draw fixed by patching `random.sample`), `test_cli_completion.py` (the `completion` command and what Tab offers), `test_cli_search.py` (`search`), `test_cli_get.py` (`get` and the shortcuts), `test_cli_get_details.py` (several refs, release details), `test_cli_get_help.py` (`get <noun> --help`: the options it lists, and for each rule a command refused and one allowed), `test_cli_get_owned.py` (`get owned` for release and master refs), `test_cli_inventory.py` (`get inventory`, its filters, `--in-wantlist`, `--owned`), `test_cli_json.py` (`--json` documents), `test_cli_jsonl.py` (`--jsonl` records, their flushing and interruption, `--progress`), `test_cli_lists.py` (`get lists`, `get list`), `test_cli_max_requests.py` (`--max-requests` on the nouns that take refs, `tracks` and `price`: what is sent, where it stops), `test_cli_market.py` (`get stats`, `get versions --market`), `test_cli_output.py` (unknown search types, stdout encodings, control characters, `--color`, Discogs markup), `test_cli_owned.py` (`--owned` and `--wanted` on list rows, and the user they need), `test_cli_paging.py` (paging bounds, continuation, filtered scans), `test_cli_trace.py` (budget footer, `--debug`, request cost), `test_cli_wait.py` (`--wait` over the real client, on a clock the tests advance), `test_cli_wantlist.py` (`get wantlist`, `--for-sale`), `test_cli_real_sdk.py` (assertions that depend on the real client an invocation builds), `test_cli_release.py` (`get release` in each output format against the result `releases.read_release()` returns, and the requests of each), `test_cli_release_verbose.py` (`get release -v`: the companies, and the image URLs of its JSON; `--include`: each group alone, what it is rejected with, and its `--resume` runs), `test_cli_resume.py` (`--resume`: what a run's file holds, what runs again, which files are refused, core's `references/many-refs.md` recipe followed as a caller does, and the retry copy of that recipe and of `docs/json-output.md`, whose shell command the tests run with `jq`) and `test_cli_refs.py` (refs a noun corrects: a missing `@`, a master where a release is needed). Put a new CLI test in the module for its area, and keep each module to about 1,000 lines.
- The others, one line each: `test_account.py` (`account.amount()`, `account.currency()`), `test_batch.py` (`batch.run_batch()` consumed outside the CLI: order, one lookup at a time, the cap, closing early), `test_entities.py` (`entities`, `releases.read_stats()` and `releases.read_price()` outside the CLI), `test_agent_eval.py` (`evals/` with a scripted model: isolation, counts, unauthorized actions, scoring), `test_agent_eval_evidence.py` (the evidence goals: each answer key, the collector, the scoring of each part, the versions of the guides, the scripted demonstration), `test_agent_eval_policy.py` (which shell text and output `evals/policy.py` takes for an unauthorized action), `test_check_ci_jobs.py` (`scripts/check_ci_jobs.py` against a fake `gh`), `test_check_release.py` (`scripts/check_release.py` against a wheel and a git repository built in a temporary directory), `test_client.py` (`Invocation.client()`: one client per invocation, what it sends, reports and caches, and the stored token it falls back to), `test_collection.py` (`collection.matcher()`, including patterns a backtracking regex never finishes, `collection.user_stat()`, and the `--owned` and wantlist reads holding no page they are past), `test_config.py`, `test_continuation.py` (the command that continues a list: its quoting, the global flags it repeats, the tokens it refuses), `test_env_isolation.py` (the `_isolate_env` fixture, through `pytester`), `test_error_view.py` (what the CLI says about a failure, as text and JSON), `test_errors.py` (the facts of a failure, classified outside the CLI), `test_formatting.py`, `test_invocation.py` (an `Invocation` opened outside the CLI: what it looks up once, the credentials it keeps when the environment changes, what the next one never inherits, what closing it releases, nesting), `test_keychain.py` (what `keychain` asks the fake `security` and makes of its answers), `test_keychain_macos.py` (the same calls against the real `security` in a disposable keychain: the `macos_keychain` marker, which `just test` excludes and `just test-keychain` and the separate `Keychain` workflow run; skipped off macOS), `test_markup.py` (the markup converter), `test_pagination.py` (pages and scans read outside the CLI: cursors, stops, caps, resuming), `test_refs.py`, `test_releases.py` (`releases.read_release()` outside the CLI), `test_rows.py` (the row-reading helpers), `test_runfile.py` (the file of `--resume` on disk: its permissions, the kinds refused, one command at a time, against a second process), `test_scenarios.py` (the skills' Tasks entries, each `@recipe` and example of `get <noun> --help` run against a small Discogs world, and the worked examples of the guides against the CLI's output), `test_skills.py`, `test_style.py` (the color decision), `test_token_savings.py` (the token benchmark: its published numbers, the direct path, isolation), `test_trace.py` (what a `Trace` counts, and two invocations' kept apart) and `test_trace_view.py` (the budget footer and the `--debug` panel).
- `tests/test_imports.py` builds the package's import graph from the source and fails on any import cycle (function-level imports included) or on `config.py` importing from the package. It also fails when a module any caller may use (`SHARED`) imports click or a CLI module.
- `DOC_FILES` in `tests/conftest.py` is the one list of docs the doc tests read: `README.md`, `docs/*.md`, the `skills/agent-discogs/SKILL.md` stub and the bundled skills' `**/*.md`.
- `tests/test_doc_commands.py` parses every `agent-discogs ...` command in `DOC_FILES` and in `_HELP_TEXT` with click's own parser, without running it, so a renamed command or a flag on the wrong command fails with the file and line. An example that shows an error on purpose must end in `# error`, or the test fails on it.
- `tests/test_doc_examples.py` checks every `@ref` in `DOC_FILES`, AGENTS.md and `_HELP_TEXT` against `KNOWN_REFS`, and that every `KNOWN_REFS` entry is cited somewhere. Its `live`-marked half resolves each ref against the real API through its own uncached client, one request per ref; `just test` excludes it, `just test-live` runs it (needs `DISCOGS_TOKEN`). Adding a new example ID to any doc means adding it to `KNOWN_REFS`; dropping the last citation of one means removing it.
- `tests/test_doc_links.py` checks that every relative link and `#anchor` in `DOC_FILES`, AGENTS.md and the token benchmark's `README.md` resolves (GitHub heading slugs), so a renamed heading or moved page fails the test.

### Token benchmark

`benchmarks/token_savings/` counts the tokens an agent reads through the CLI and through the Discogs API for the same questions; its [README](benchmarks/token_savings/README.md) says what is counted and how to publish new numbers. It has its own `pyproject.toml` and lock file, which pin the released agent-discogs it measures and the tokenizer, so a change to the CLI, its output or its skills never needs new numbers, and tiktoken stays out of the package and the test environment. `world.py` generates the synthetic bodies, `tasks.py` holds each path's requests and readers, `measure.py` runs both over a replay transport, `score.py` turns counts into savings. The readers follow the pinned release's text output, not this checkout's, so no test in `tests/` runs them on the CLI: `just benchmark-tokens` does, and CI does not run it. Never edit `expected.json` to make a run pass, nor the tables or `results.json` by hand.

- A change to anything in `benchmarks/token_savings/` (sources, fixtures, pins, the discovery stub) needs a passing `just benchmark-tokens`, offline, before it is committed. CI cannot replace it: a response body can change and leave the answers intact, so the tests pass, while the published digest or token counts are no longer true.
- `measure.py` runs against two versions of agent-discogs: `tests/test_token_savings.py` imports this checkout's, `just benchmark-tokens` the pinned release's. What it patches or calls in the package (`client.Discogs`, `keychain.available()`, `cli`) must therefore work in both. A change to one of these in `src/` keeps `measure.py` working with the pinned release too, or moves the pin to a release that has the change.

## Agent Evaluation

`evals/` measures whether an agent completes Discogs tasks: it gives a model goals, not commands, against a synthetic Discogs, and can compare several versions of the guides. `evals/README.md` says how to run it and what it reports; the package docstring says what each module owns. It is opt-in: never add it to required CI, and never use it in place of a recipe test in `tests/test_scenarios.py`.

- `evals/program.py` is the only way to run the CLI against the fixture. Never add an endpoint override to `src/`.
- Every goal keeps a `tuning` and a `held-out` wording. Do not adjust a guide to a `held-out` wording or its results.
- The data in `evals/world.py` stays invented: a real release would let a model answer from memory. A new goal needs its answer key, its cache setup commands and a solution, which runs it through the real CLI: in `tests/test_agent_eval.py`, or in `tests/test_agent_eval_evidence.py` for an evidence goal (`evals/evidence_goals.py`), whose key also holds the evidence to cite, the certainty, the next step and the inferences to refuse.
- An evidence goal that withholds an observation keeps it out of the prompt and of every record: only the collector's reply holds it. An observation name used by one goal is offered on all of them (`evidence.OBSERVATIONS`).
- `evals/evidence.py` checks citations against the text of each shell call and the goal's collector observations. It cannot tell which command printed each word. Before attributing a result to a guide, check the private transcript against the answer key (`evals/README.md`, Evidence Goals).
- Changing a goal, the world or the harness makes earlier results incomparable. `trial.json` records one hash for the harness, including the goals and world, and separate hashes for the CLI and each version of the guides.
- Never commit a transcript or a trial's `runs/` directory.

## Dependencies

- Runtime: `click`, `discogs-sdk`, `pydantic`, each with a `>=` minimum. CI's
  `Lowest dependencies` job installs exactly those minimums on the oldest
  supported Python (`uv pip install --resolution lowest-direct` into a clean
  environment), checks them with `scripts/check_dependency_floors.py` and runs
  the whole test suite there. Code or a test that needs a newer version raises
  the minimum in the same change; a test that pins a dependency's own wording
  (click's error messages) derives it from the installed dependency instead.
- `discogs-sdk` is capped below its next minor (`>=0.12.0,<0.13`). It is
  pre-1.0, and a minor may rename or remove what the CLI imports: 0.9.0 did,
  and every fresh install of 0.5.0, which had no cap, stopped starting. Raise
  the cap in the change that adopts the next minor.
- Dev: deptry, pre-commit, pyproject-fmt, pyright, ruff, ty, plus the `test`
  group. The `pre-commit` recipes run it through `uv run`, so no global
  install is needed.
- Test group: pytest, pytest-cov. Kept separate because CI installs it on its
  own (`uv export --only-group test`) into the clean environments where the
  built wheel and the lowest dependency versions are tested; anything added
  here lands in those environments too.
- KLUDGE: `deadcode` is deliberately *not* a dev dependency. It crashes on
  Python 3.14 (it calls `ast.Str`, which 3.14 removed) and upstream is
  dormant, so `just dead-code` runs it through `uvx` pinned to Python 3.13.
  The justfile recipe, the CI step, and the pre-commit hook each carry
  `KLUDGE` comments with the details — grep for `KLUDGE` before changing the
  dead-code check, and do not "simplify" its exit-code handling.
- Python 3.15 is supported. discogs-sdk (0.9.0 and later) requires
  `pydantic>=2.14` on every Python, because pydantic 2.13 pins a pydantic-core
  with no cp315 wheels and 2.14 is the first series with them. Our own floor
  is the same, every resolved pydantic is a stable release, and
  `scripts/check_installed_package.py` asserts the 2.14 minimum with no upper
  bound. Consequences to keep in mind:
  - Do not exclude 3.15 with `[tool.uv] environments`: that makes the `3.15`
    CI leg unresolvable.
  - Exercise 3.15 locally with
    `UV_PROJECT_ENVIRONMENT=.venv315 uv sync --all-extras --all-groups \
    --python 3.15 --locked`, then `UV_PROJECT_ENVIRONMENT=.venv315 uv run \
    --python 3.15 --locked pytest`.
  - If a 3.15 marker of our own ever becomes necessary, use the
    equality-star form (`python_version == '3.15'`, published as
    `python_full_version == '3.15.*'`), which matches release candidates.
    `python_version >= '3.15'` does not: uv-build rewrites it — and every
    pre-release boundary such as `3.15.0.dev0` or `3.15.0rc1` — to
    `python_full_version >= '3.15'` in the published metadata, and under
    PEP 440 a release candidate sorts *below* 3.15.0, so the marker is false
    on exactly the interpreters that need it and pip fails to resolve at all.

## Discogs API Documentation

`reference/discogs_api/` contains the Discogs API documentation as Markdown files, and `reference/discogs/knowledge_base/` the seller and grading guides (both gitignored for copyright reasons). Read these when working on API integration, pagination, or new endpoints.

Refresh the API documentation with `just update-api-docs`, which runs
[discogs-api-reference](https://github.com/jmfontaine/discogs-api-reference). It only
reports what would change; add `--write` to update the files, or `--diff` to see the
changes.

## Key Conventions

- Python 3.11+ required
- `py.typed` marker present (PEP 561)
- Imports live at module scope; ruff's `PLC0415` enforces it. Only `TYPE_CHECKING` blocks may import inside a function or block.
- Run `git` commands directly, never with `git -C`
- Never commit on `main`. Work starts on a branch named `<type>/issue-<N>-<slug>` for an issue, otherwise `<type>/<slug>`, where `<type>` is the Conventional Commits type of the change (`feat`, `fix`, `docs`, `test`, `ci`, ...). The one exception is a version change, which goes on `release/v<version>`, created by the [release recipes](#releasing). Either way it lands through a pull request.
- Pull requests land by squash merge (the only method the repository allows): `gh pr merge <n> --squash`, or, for a stack, `gh stack merge --yes --squash` run with no number from a worktree that has the stack checked out (a bare number is read as a stack number before a pull request number). GitHub signs the squash commit itself, but `main`'s signed-commit ruleset also checks every commit on the pull request branch, so each one must be signed and verified: an unsigned commit blocks the merge until it is rebased, signed, and force-pushed. The pull request title becomes the commit subject, and git-cliff builds the changelog from it, so write the title as a Conventional Commit (`fix: ...`, `feat(cache): ...`).
- `CI passed`, the `ci-passed` job in `.github/workflows/ci.yml`, is the only required status check. It needs the
  `checks` job, which calls `checks.yml`, and runs `scripts/check_ci_jobs.py`, which reads the conclusion of each job
  from the GitHub API: `needs` does not show a job GitHub canceled because it had no runner. A job (or matrix value)
  added to, renamed in or removed from `checks.yml` needs the same change in the script's `EXPECTED_JOBS`, or the check
  fails; the ruleset never changes. A job added to `ci.yml` itself must be added to the `needs` of `ci-passed`,
  which sees its failure but not a missing runner. When a job got no runner, rerun the failed jobs.
- `.github/workflows/keychain.yml` runs the real macOS Keychain tests independently on pull requests to `main`
  and pushes to `main` that touch authentication, Keychain, their tests, shared fixtures or the workflow itself.
  Keep its path filter current when moving those files. Run it on demand from **Actions → Keychain → Run workflow**.
  Check its result when reviewing those changes. Neither `CI passed` nor publishing waits for it.
- When adding or changing user-facing behavior (commands, flags, output shape, errors), update all of: the command's own help (the click `help=` of its flags and its docstring), the matching `docs/` page (`commands.md`, `json-output.md`, `caching-and-budget.md`, `errors.md`, `debugging.md`), and the bundled skill the behavior belongs to under `src/agent_discogs/skills/` (`SKILL.md` for workflow/overview, `references/*.md` for detail): `collection` for `--owned`, `get owned`, `get collection`, `get lists` and `get list`; `marketplace` for `price`, `get wantlist` and `get inventory`; `pressings` for telling releases apart (versions, identifiers, unofficial releases); `tracks` for track research across releases (non-album and bonus tracks, appearances, versions, remixes) and for telling artists and credits apart, while the `tracks` command itself stays in `core`; `core` for everything else, including the global flags, `search`, the database nouns of `get`, errors and budget, and any fact two skills need (the other skill names the `skills get core` section that holds it). `skills get core` is loaded in every session, so `tests/test_skills.py` caps the size of each skill (`SKILL.md` 15 KB for `core`, 14 KB for `tracks`, 20 KB for the others; `--full` 87 KB for `core`, 50 KB for `collection`, 45 KB for `marketplace`, 40 KB for `pressings`, 26 KB for `tracks`): put detail in `references/`. Update `README.md` only when the overview changes (installation, authentication, the per-command examples, the refs table, or the list of `docs/` pages); it is the PyPI page, so its links to `docs/` are absolute `https://github.com/jmfontaine/agent-discogs/blob/main/...` URLs, while links between `docs/` pages are relative. Agents load the bundled skills from the installed binary, so stale content there is a live bug. `_HELP_TEXT` in `src/agent_discogs/__init__.py` is the top-level `--help`, a short index of the commands, `get` nouns, global flags, common flags and environment variables: update it only when one of those is added, renamed or removed, or when the commands a global flag applies to change (the `--cached` entry names `auth login`, which refuses it). Never put a command's detail there: detailed guidance goes in the command's own help (`tests/test_skills.py` caps the index at 6,000 bytes).
- The same change updates the Tasks entries it affects: each skill's `## Tasks` (`core`'s in `references/tasks.md`, its `SKILL.md` holding the index of every task ID) gives each recurring request a stable ID (never reused), its status per part (`works`, `works, costly`, `not possible`), its commands written in full, their cost as a formula and what would make it cheaper or possible. A change that makes a recipe cheaper, breaks it or makes a task possible updates the entry's status, commands and cost, and its test in `tests/test_scenarios.py`; a new task gets an unused ID, an entry, its place in `SKILL_OF`, `core`'s index and a `@recipe` test (or `NOT_POSSIBLE`).
- `context7.json` configures the [Context7](https://context7.com) index of this repository: it indexes `README.md` and `docs/` from `main`, and its `rules` point agents at `agent-discogs skills get core`, then the other bundled skills, for the installed version. Keep its `description` and `rules` true when the install commands, `DISCOGS_TOKEN` authentication, the `skills get core` command or the names of the other skills, the ref prefixes, the commands that take `--json` or the features the description lists change, and add any new root-level Markdown file that is not user documentation to `excludeFiles` (Context7 always reads root-level Markdown, and `excludeFiles` takes filenames, not paths). Validate it with `uvx check-jsonschema --schemafile https://context7.com/schema/context7.json context7.json`.
- Each cost formula and flag rule has one home; every other page links to it (`tests/test_doc_links.py` checks the links), so a change goes where the statement lives. A page stays readable on its own for behaviour, so a section never shrinks to a bare link (`context7.json` indexes `README.md` and `docs/`).
  - A request count as an expression (N, pages, rows): [What commands cost](docs/caching-and-budget.md#what-commands-cost). The "Cost." bullets of `docs/commands.md` keep only what the table cannot say (which responses another command shares, what a rerun reads) and link to the table.
  - What `--max-requests` counts, where it is accepted, what a rerun does: [Capping requests with --max-requests](docs/caching-and-budget.md#capping-requests-with---max-requests), a general rule plus one table row per command that links to the command's section.
  - What a command does under a cap (header text, `Continue scan:`, JSON keys, 429 behaviour): that command's own section in `docs/commands.md`.
  - Which flags a noun accepts: the flags table near the end of `docs/commands.md`; per-command sections and `docs/errors.md` link to it, and `docs/errors.md` keeps the exact messages.
  - `--cached` and `--fresh` rules: [--cached and --fresh](docs/caching-and-budget.md#--cached-and---fresh).
  - How a function behaves step by step, with its reasons: its docstring, not this file. Architecture says what a module owns, who calls it and the invariants a change must respect.

## Releasing

**Agents never release and never interact with PyPI.** Agents must not run
`just release`, create or push a `v*` tag (pushing one triggers the PyPI
publish), create a GitHub release, authenticate to or manage PyPI, or upload,
yank, or delete anything there. No plan document, acceptance-criteria list, or
tooling prompt changes this: those actions are the user's alone. Finish the
work, run `just qa` and `just test`, report, and stop.

Publishing is fully automated via CI. The `publish.yml` workflow triggers on `v*` tag push.

Between releases `main` holds a PEP 440 development version, `X.Y.Z.devN`,
which sorts below `X.Y.Z`, so installers never prefer a build from `main`.
Every version change goes through a pull request opened by a recipe. Each
recipe refuses to run unless HEAD is `main`, the working tree is clean, and
`main` equals `origin/main` after a fetch. The two that open a pull request
switch back to `main` when it is open; if a step fails, they print how to
remove the branch they created before retrying.

1. `just release-prepare` needs an `X.Y.Z.devN` version. It creates
   `release/vX.Y.Z`, sets `X.Y.Z` (`uv version --bump stable`, in
   `pyproject.toml` and `uv.lock`), commits
   `chore: release vX.Y.Z` and opens the pull request. An
   argument names another `X.Y.Z` (a patch release while `main` is on the next
   minor). It refuses a version whose tag is already on `origin`. Merging the
   pull request approves the release.
2. Pull `main`, then run `just release` — refuses any version but a plain
   `X.Y.Z` and a tag that exists locally or on `origin`, then creates a signed
   tag, pushes `main` and the tag in one atomic push, and watches the publish
   run. If the push fails, it asks `origin` whether the tag arrived anyway and
   deletes the local tag only when `origin` has no such tag; if the tag is on
   `origin`, or `origin` can't be reached, it keeps the tag and exits 1 with
   what to check. If the run does not appear within 2 minutes it exits 1; the
   tag is already pushed by then, so check the Actions page.
3. `just release-next` needs an `X.Y.Z` version whose `vX.Y.Z` tag is on
   `origin`. It creates `release/vX.(Y+1).0.dev0`, sets that version, commits
   `chore: start X.(Y+1).0 development` and opens the pull request.
   `just release-next patch` opens `X.Y.(Z+1).dev0` instead, and
   `just release-next major` `(X+1).0.0.dev0`. Merge it to reopen development.

`publish.yml` calls the reusable `checks.yml`, which builds the distributions
once, checks them with `scripts/check_distributions.py` (archive contents:
`py.typed`, `LICENSE.txt`, the bundled skill, no project-only trees) and
`twine check --strict` (metadata), then installs the built wheel into a clean
environment on the oldest and newest supported Python, runs
`scripts/check_installed_package.py` (import path, pydantic branch, console
script offline) and the whole test suite against it, and installs the sdist on
the newest. It also runs the suite on the oldest supported Python with the
lowest dependency versions `pyproject.toml` allows (see Dependencies). The same
Linux jobs run on pushes and pull requests to `main`. The publish job downloads
those exact artifacts and never rebuilds, so what PyPI receives is what was
tested. Publishing uses PyPI Trusted Publishers (OIDC); the `pypi` GitHub
environment must exist on the repo.

Any `v*` tag starts `publish.yml`, however it was made, so the publish job also
needs the `release-check` job, which runs `scripts/check_release.py` on the
downloaded wheel: it uploads nothing unless the wheel's version is a plain
`X.Y.Z`, the tag is `v` followed by that version, and the tagged commit is on
`origin/main`, and its log names each check that failed. Before that, it runs
`scripts/check_ci_jobs.py`, like `CI passed`, so nothing is uploaded when a job
of `checks.yml` did not succeed, one that never got a runner included. The
publish job starts only on the `passed` output of `release-check`. A tag runs the
`publish.yml` of the commit it points to, so a tag on a commit that lacks this
check runs the old workflow, which uploads without these checks (the upload
can still fail, for a version PyPI already has). The same check runs locally
without tagging: `uv build`, `git fetch origin`, then
`uv run --no-project python scripts/check_release.py dist vX.Y.Z HEAD`, with
no wheel in `dist` but the one being checked.

A release cannot be replaced once uploaded. If a broken version reaches PyPI,
yank it there (project page or the upload API — there is no `pip yank`), then
release the next patch version with `just release-prepare X.Y.(Z+1)` (run
`just release-next` first if `main` still holds `X.Y.Z`).

## Shared Workflow

This repository follows the shared workflow: the `github-workflow` skill's repository
setup describes its GitHub settings, rulesets, labels and templates. Those settings are
managed as code outside this repository; change them there, never with `gh api` or the
GitHub web UI.

### Deviations From the Shared Workflow

None.
