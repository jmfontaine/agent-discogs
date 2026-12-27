# Debugging

## The --debug panel

`--debug` (or `AGENT_DISCOGS_DEBUG=1`) prints a trace panel to stderr after the [budget line](caching-and-budget.md#budget), and before the [`--budget-json`](caching-and-budget.md#--budget-json) line when that flag is set: one row per response with status and timing (`cache, 480s old` for a cache hit, with the time since it was stored, or `cache, age unknown`; a `--cached` miss, a failed connection or a request `--max-requests` refused has no response and no row), scan statistics for client-side filters, cache size, and output size with a rough token estimate.

The SDK's own log lines (`[sdk] HTTP request ...`, `[sdk] Cache hit ...`) stream to stderr in real time, and so do the `progress` lines of `--jsonl --progress` ([JSON Lines](json-output.md#json-lines---jsonl)), each after its ref's requests. The `resume:` line of `--jsonl --resume` comes before the first request ([Resuming a run](json-output.md#resuming-a-run---resume)).

The log hides [credentials quoted in errors](errors.md#layout). It still shows request paths and search terms. Check those before sharing a trace.

`--debug` is a global flag: it goes before the command (`agent-discogs --debug get artist @a3857`); after it, it is [a usage error](errors.md#a-global-flag-after-the-command). [`mcp serve`](mcp.md) has no panel: it refuses `--debug`, and prints none under `AGENT_DISCOGS_DEBUG=1`.

stdout is byte-identical with and without the flag, and so is the exit code: when the cache location cannot be resolved (no home directory and no absolute `XDG_CACHE_HOME`), the cache row reads `unknown (no home directory)`, and when the size of the cache files cannot be read (a cache directory that can be listed but not searched, for example), it reads `unknown` in place of the size (`cache     ~/.cache/agent-discogs  unknown  ttl 6h`); either way the panel still prints.

```
api: 2 requests · 58/60 left this minute
── debug ───────────────────────────────────────────────
total     1310ms
GET /artists/3857                                200   338ms
GET /artists/3857/releases?page=1&per_page=100   200   947ms
scan      1 API calls, 100 rows fetched, 5 kept, not capped
cache     ~/.cache/agent-discogs  540.0 KB  ttl 6h
output    494 chars, 9 lines, ≈123 tokens
```

The `--owned` collection read of `search` and `get inventory` shows in the panel as a `scan` row too, since it goes through the same scan machinery; its rows fetched and kept are equal, but for a record or want read twice, which is kept once and ends the row `stopped: the list changed between pages`, as a list that changed between pages does (see [Lists that change between pages](caching-and-budget.md#lists-that-change-between-pages)). So do the `--wanted` wantlist read of `search`, the collection read of `get owned @m...` and the reads of `get collection --count-by`, `--distinct`, `--duplicates` and a filtered `--random` (their rows kept are every record read: the filters choose what is counted, grouped or drawn from afterwards). An unfiltered `--random` reads single pages, with no scan row. `get versions` and `get releases` read no collection or wantlist for `--owned` and `--wanted`, so they add no row there.

The `get wantlist --for-sale` scan has a `scan` row as well: its API calls are the wants pages (100 wants each), its rows fetched every want on those pages (checked or not), and its rows kept the wants it kept. Each want's Marketplace stats lookup is a `GET /marketplace/stats/{id}` row of its own, which the scan row's API calls do not count.

`get inventory` is a scan with any filter (`--condition`, `--sleeve`, `--ships-from`, `--max-price`, `--in-wantlist`), so it has a `scan` row (API calls are the inventory pages, 100 listings each; after `--in-wantlist` read an empty wantlist whole, it is one page, since no listing can match), and the wantlist read by `--in-wantlist` has a `scan` row of its own, like the `--owned` collection read, with rows fetched and kept equal but for a want read twice.

## Output encoding

Command output follows the encoding of stdout. When it is not UTF-8 (`PYTHONIOENCODING=ascii` or `latin-1`, some Windows pipes), a character the encoding cannot hold prints as a backslash escape (`宇多田` → `\u5b87\u591a\u7530`) and the command still succeeds; an encoding problem is never reported as an argument error. (click itself writes `--help` as UTF-8 when stdout is plain ASCII.)

## Discogs text in the text views

Discogs text is user-generated, so the text views never print it raw. A line break or tab inside a field becomes a space; any other control or bidi character prints as a visible escape (`\x1b`, `\u202e`), so a title cannot clear the screen, reorder the line, or start a line that looks like `Next page:` or `✗`. The zero-width space (`\u200b`), U+2060–U+206F (word joiner, invisible operators, deprecated format controls), U+FEFF and the tag characters U+E0000–U+E007F, which draw nothing and could carry text the person at the terminal cannot see while an agent reading the output can, are escaped the same way; a tag character takes the eight-digit form (`\U000e0041`). The zero-width joiner and non-joiner (U+200D, U+200C) print as they are: emoji sequences and words in Persian, Indic and other scripts need them.

Release notes (`get release -v`) and list descriptions (`get list`) keep their line breaks, with every continuation line indented under `Notes:` or `Description:`. Text from Discogs quoted in an error message is escaped the same way and kept on the message's one line. Escaping does not change what a value says: one can still read like an instruction, or like the CLI's own next step, so treat it as data. `--json` output keeps every value exact (see [JSON output](json-output.md)), apart from the Discogs markup the projection converts in profiles and notes (see [Profiles and notes](commands.md#profiles-and-notes)).

That markup is converted before the text is neutralized, so a tag cannot smuggle a control character past it: a raw ESC inside `[b]...[/b]` still prints as `\x1b`.

## Color

Text output is colored for a person at a terminal and never for an agent reading it through a pipe, where an escape sequence would only cost tokens. The global `--color` flag precedes the command (after it, it is [a usage error](errors.md#a-global-flag-after-the-command)):

```bash
agent-discogs --color never get release @r847868
```

- `auto` (the default) colors stdout and stderr separately, each only when all of these hold: it is a terminal, `NO_COLOR` is unset or empty ([no-color.org](https://no-color.org)), and `TERM` is not `dumb`. Piped output is never colored, so it is byte-identical to output without color.
- `always` colors both streams even when piped, whatever `NO_COLOR` and `TERM` say.
- `never` turns color off.

Some agent harnesses run commands in a pseudo-terminal, which `auto` cannot tell from a person's terminal: set `NO_COLOR=1` there, or pass `--color never`. The same applies to a Windows console that does not interpret escape sequences (the legacy console host shows them as `←[36m`).

Only the CLI's own framing is colored, never a Discogs value: refs (`@r847868`) in cyan, section labels (`Tracklist:`, `Members:`, `Format:`) in bold, the `✗` of an error in red, the `⚠` budget warning in yellow, and secondary detail dimmed (page counts, the `Next page:` / `Continue scan:` prefix, the budget line, `--debug` timings). Color is applied after Discogs text is neutralized, so a title can neither carry a color code (it still prints as `\x1b`) nor be colored as framing: a ref or label inside a title stays plain.

The one exception is the markup Discogs writes into profiles and notes. A ref it links to (`[l647]`) prints as a ref, in cyan like any other, and its formatting tags become text attributes, never colors: `[b]` bold, `[i]` italic, `[u]` and a link's text underlined, `[s]` struck through. The CLI writes each of these codes itself and closes each one with a reset before the line ends, so a style cannot run into the next field or line.

A `--json` or `--jsonl` command is never colored, on either stream: its stdout, the JSON error envelope, and the budget line and `--debug` panel on stderr stay plain even with `--color always`. `--help` and `skills` are never colored either.
