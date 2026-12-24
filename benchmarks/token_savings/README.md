# Token savings against the Discogs API

How many tokens does an agent save when it answers a question with `agent-discogs` instead of calling the Discogs API itself? This benchmark asks the same five questions both ways, over the same synthetic data, and counts a saving only when both paths give the full, correct answer.

What the tables show:

- **Listings and full records save the most.** The CLI prints the fields that answer the question and leaves out image URLs, resource URLs and nested objects.
- **A two-number lookup saves nothing.** `stats` is negative in every scope: Discogs already answers it in one short body, and the CLI also looks up the release, to print its title, community counts and rating.
- **The guide has to pay for itself.** An agent loads the bundled guides once per session. In a session with a single question, they cost more than the CLI saves for every task here but `search`. Over the five questions in one session, the CLI comes out ahead.
- **The overall follows the largest task.** It is computed from summed tokens, and `search` holds most of them. Read the row closest to your own use, not the overall alone.

## Results

The data is synthetic. Tokens are counted with tiktoken's `o200k_base` encoding, on agent-discogs 0.7.0.

<!-- results: begin -->

| Task | Direct requests | CLI requests | Direct answer | CLI answer |
| --- | ---: | ---: | ---: | ---: |
| `release` | 1 | 1 | equivalent | equivalent |
| `search` | 2 | 2 | equivalent | equivalent |
| `chain` | 5 | 6 | equivalent | equivalent |
| `stats` | 1 | 2 | equivalent | equivalent |
| `discography` | 1 | 2 | equivalent | equivalent |
| **Overall** | 10 | 13 | 5 of 5 equivalent | 5 of 5 equivalent |

### Result only

| Task | Direct tokens | CLI tokens | Saved | Saved % |
| --- | ---: | ---: | ---: | ---: |
| `release` | 2,126 | 253 | 1,873 | 88.1% |
| `search` | 52,046 | 6,260 | 45,786 | 88.0% |
| `chain` | 8,215 | 556 | 7,659 | 93.2% |
| `stats` | 26 | 52 | -26 | -100.0% |
| `discography` | 5,111 | 862 | 4,249 | 83.1% |
| **Overall** | 67,524 | 7,983 | 59,541 | 88.2% |

### Complete transcript, each task in a session of its own

| Task | Direct tokens | CLI tokens | Saved | Saved % |
| --- | ---: | ---: | ---: | ---: |
| `release` | 2,167 | 7,116 | -4,949 | -228.4% |
| `search` | 52,176 | 13,170 | 39,006 | 74.8% |
| `chain` | 8,448 | 10,986 | -2,538 | -30.0% |
| `stats` | 77 | 11,235 | -11,158 | -14,490.9% |
| `discography` | 5,163 | 7,732 | -2,569 | -49.8% |
| **Overall** | 68,031 | 50,239 | 17,792 | 26.2% |

### Complete transcript, all tasks in one session

| Task | Direct tokens | CLI tokens | Saved | Saved % |
| --- | ---: | ---: | ---: | ---: |
| `release` | 2,167 | 277 | 1,890 | 87.2% |
| `search` | 52,176 | 6,331 | 45,845 | 87.9% |
| `chain` | 8,448 | 651 | 7,797 | 92.3% |
| `stats` | 77 | 79 | -2 | -2.6% |
| `discography` | 5,163 | 893 | 4,270 | 82.7% |
| `setup` | 0 | 14,652 | -14,652 | undefined |
| **Overall** | 68,031 | 22,883 | 45,148 | 66.4% |

<!-- results: end -->

[`results.json`](results.json) holds the same numbers with the raw counts behind them, every command and HTTP request, the digests of what was measured, and the verdict on each corrupted answer.

## Reproduce it

From a clean checkout, with [uv](https://docs.astral.sh/uv/) and [just](https://github.com/casey/just):

```bash
just benchmark-tokens-setup    # online, once: pinned packages and vocabulary
just benchmark-tokens          # offline: measures, then compares with the published numbers
```

The second command prints the tables. It exits 1 when an answer is wrong, a corrupted answer is accepted, or any count differs from `results.json` or this page. It needs no Discogs credentials.

It always measures the same release, whatever the checkout holds, so later changes to the CLI or its guides do not affect it:

- **CLI.** `uv.lock` pins agent-discogs 0.7.0 and its dependencies by hash. `source_sha256` in `results.json` is the SHA-256 of `<path> <SHA-256>` lines, one per file of the installed package, sorted by path. The files of `src/agent_discogs` at the `v0.7.0` tag give the same digest.
- **Tokenizer.** tiktoken 0.14.0 with the `o200k_base` vocabulary, whose SHA-256 is checked before each run.
- **Data.** `bodies_sha256` covers every response body the two paths read.

No request leaves the process. Both paths send real HTTP requests into a replay transport, which rejects any request that has no fixture, goes to another host or carries another credential than the placeholder. A process-wide hook refuses network connections. The CLI runs with an environment that holds only the placeholder token and an empty home and cache, and with the macOS Keychain off, so credentials in your shell are never read. Python starts with `-E`, which ignores `PYTHONPATH`, and the run stops when the package it imports is not the installed release.

## What is counted

The text an agent writes and reads, tokenized piece by piece as UTF-8 text:

| Part | Direct | CLI |
| --- | --- | --- |
| `setup` | Nothing | The discovery stub that `npx skills add` installs, then each `agent-discogs skills get ...` command and the guide it prints |
| `commands` | Each `curl` command line | Each `agent-discogs` command line |
| `results` | Each response body, as sent | stdout |
| `diagnostics` | Nothing: `curl -s` prints only the body | stderr: the request budget line |

The three scopes add these up:

- **Result only:** `results`.
- **Complete transcript, each task in a session of its own:** all four parts. Each task pays for its whole setup.
- **Complete transcript, all tasks in one session:** the same, with the setup paid once, in the `setup` row.

Saved = direct tokens − CLI tokens. Saved % = 100 × saved ÷ direct tokens, `undefined` when there are no direct tokens. The overall is computed from the summed counts, not from the mean of the percentages.

**What each side knows at the start.** Both know the question, and that `DISCOGS_TOKEN` is set. The direct agent also knows the API by heart: endpoints, parameters, headers and body layout, at no cost. That favors the direct path, since an agent that reads the API documentation first pays for it. The CLI agent knows nothing about the CLI and loads what its instructions name: the `core` guide for every task, `pressings` for `chain`, and `marketplace` for `stats`.

**Not counted:** the credential (commands name the variable, not its value), the question, the model's reasoning and final answer, and the wrapper an agent harness puts around a tool call. These are transcript tokens, not billed usage: prompt caching, rereading the context on each turn and price per token all change a bill. Another model's tokenizer gives other counts.

## The tasks

Each path starts with an empty cache and prints its rows in the order Discogs sends them.

| Task | Question | Direct requests | CLI commands |
| --- | --- | --- | --- |
| `release` | Title, artist, label and catalog number, format, country, year, genres, styles and tracklist of one release | `/releases/{id}` | `get release` |
| `search` | Every official release of an album: id, year, country, label and catalog number | `/database/search`, `per_page=100`, both pages | `search release --limit 100`, then the `Next page:` command it prints |
| `chain` | The Japanese vinyl pressings of an album, and who cut the lacquer of each | Search for the master, its versions filtered by country and format, then each of the 3 releases | `search master`, `get versions`, `get credits` with 3 refs |
| `stats` | Copies for sale and lowest price of one release, in euros | `/marketplace/stats/{id}` | `get stats --currency EUR` |
| `discography` | The first 25 entries of an artist's discography, oldest first | `/artists/{id}/releases`, `sort=year`, `per_page=25` | `get releases --sort year --limit 25` |

The direct plan is a careful one: the largest page where every row is needed, server-side filters, and no repeated request. `search` matches 137 releases, 8 of them unofficial: the CLI leaves those out by default, and the direct reader does so from each row's `format`. The exact questions, commands and requests are in `results.json`.

## How answers are checked

A reader turns each path's printed text into an answer and sees nothing else. Both answers must equal the one in [`expected.json`](expected.json), a file of literal values that the benchmark reads and never writes: ids, values, currency, number of rows, repeated rows, and order where the question asks for one (tracks, discography).

Three things are normalized, for both paths alike:

- Every value is compared as text, and an amount is written with two decimals.
- A year or duration Discogs leaves out is empty.
- A label and its catalog number are one text, as CLI rows print them.

An answer also holds what shows that a record belongs in it, where both paths print it: the release's id, the title of each search row, and the country and format of each pressing. Of a pressing's format the CLI prints the description (`LP, Album`), and the direct reader also checks the medium (`Vinyl`).

A path with a wrong or unreadable answer shows why in place of `equivalent`, its task has no saving, and no overall is given.

Each run also corrupts what the paths read and requires every corruption to be rejected on both of them: a result dropped, a value changed, another release, title, country or format returned (`release`, `search`, `chain`), two rows swapped (`discography`), and the last page or step left out (tasks with more than one).

## Synthetic data

[`world.py`](world.py) generates every body. All names, numbers and images are invented, no Discogs record is copied, and the file is under this repository's license. IDs start at 90,000,000, above the ones Discogs has assigned so far.

**Fields.** Bodies have the fields and nesting of the examples in the [Discogs API reference](https://www.discogs.com/developers). Three come from elsewhere: `description` on identifiers, from the Discogs data dump; `master_id` and `master_url` on search rows, from discogs-sdk's models; and `stats` on an artist's releases, which Discogs sends and the CLI prints. Any other field that Discogs sends and its reference does not show is left out, which makes the direct path cheaper than it really is.

**Sizes.** The album release has the median counts of the 7,875 album releases among the first 61,196 releases of the CC0 [Discogs data dump](https://data.discogs.com/) of 2026-12-01.

| Endpoint | Body | Basis |
| --- | --- | --- |
| `/releases/{id}` | 11 tracks (10 with a duration, 1 with its own credit), 4 credits, 5 companies, 5 identifiers, 1 video, about 170 characters of notes | Medians of the dump |
| | 2 images, 2 contributors | The reference's example: the dump has neither |
| `/masters/{id}` | The same tracklist, video and images | The reference's example |
| `/artists/{id}` | 3 members, 2 images, 2 URLs, a profile of about 270 characters | Assumed, close to the reference's example |
| `/database/search` | 3 labels and companies, 1 barcode, 2 image URLs per row | Assumed the same for every row: the reference's rows have 1 to 3 labels, and some have a barcode. The image URLs are those an authenticated request gets |
| `/masters/{id}/versions` | 1 image URL and the community counts per row | The reference's example |
| `/artists/{id}/releases` | 1 image URL and the community counts per row | The reference's example, plus the `stats` described above |
| `/marketplace/stats/{id}` | All 3 fields | The reference's example |

**Encoding.** Bodies are compact JSON with accented letters written literally. Spaces or `\u` escapes would only lengthen the direct path.

**Limits.**

- The dump sample holds old entries, which tend to be better documented than average. A release with a long tracklist, many credits or many images saves more than `release` does here, and a sparse one saves less.
- Image URLs copy the form Discogs signs them in, and are a large part of every direct listing.
- A direct agent that pipes bodies through a filter such as `jq` reads far less. It then has to know the layout of the body in advance, and is not what this measures.
- Five questions are not a survey of what agents ask.

## Publish new numbers

To measure another release:

1. Change the `agent-discogs` version in [`pyproject.toml`](pyproject.toml), then run `uv lock --project benchmarks/token_savings`.
2. Copy `skills/agent-discogs/SKILL.md` from the release's tag to `discovery_stub.md`.
3. Run `just benchmark-tokens-setup`, then `just benchmark-tokens --write`, which updates `results.json` and the tables above, but only when every answer is right.
4. Update the version numbers on this page.

A reader in [`tasks.py`](tasks.py) that cannot read the release's output fails its task: correct the reader, never `expected.json`.
