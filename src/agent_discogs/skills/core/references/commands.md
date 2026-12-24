# Command Reference

The commands every task uses: the global flags, `search`, the database nouns of `get`, `auth`, `status`, `cache` and `skills`. The other nouns are in `references/commands.md` of the collection and marketplace skills.

## Global Flags

Global flags precede the command (`agent-discogs --cached price @r847868`). After the command, each is a usage error (exit 2, nothing sent) that says to move it, except `--help` (the command's help) and `--version` (no move hint).

| Flag | Description |
|------|-------------|
| `--cached` | Serve only from the response cache. A request the cache cannot serve fails with `cache_miss` (exit 1; per ref with several); nothing is sent (`auth login` refuses it). A cache that cannot be opened fails with `cache_error` instead. A client-side scan reads cached pages until its page is full and fails with `cache_miss` at the first uncached one (cache hits never count against `--max-requests`). The collection and marketplace skills say which of their requests (username, folder list, pages) fail so. |
| `--fresh` | Bypass the cache for this command. Every request goes to the API and is not stored: a later run without it may still see the older cached entry (6h TTL). A read under it never opens the cache, so it works when others fail with `cache_error` (not `cache clear`). Mutually exclusive with `--cached` (exit 2). When to use it: Anti-Patterns in SKILL.md. |
| `--wait` | For a read longer than a minute's allowance: after a response that leaves no request, or a 429, the next request waits (the `Retry-After`, 60s at most, else 60s) instead of being sent at once. Cache hits, `--cached` misses and requests `--max-requests` refuses never wait. No failed request is sent again: a 429 still fails its ref or command, or stops its scan, but the refs after it can succeed. Per command: the first request never waits, so heed the last command's `⚠`. Expect about a minute per 60 requests. `auth login` never waits. |
| `--debug` | Trace panel on stderr after the budget line: one row per response (path, status, timing or `cache`; a `--cached` miss or a failed connection has no row), scan statistics, cache size (or `unknown`), output size with a token estimate, plus the SDK's log lines, live. `AGENT_DISCOGS_DEBUG=1` does the same. stdout and the exit code are unchanged. |
| `--budget-json` | Last stderr line `api-budget: {...}`: `requests` (failed sends included), `cache_hits`, `cache_misses`, `rate_limited` (429s), `remaining`/`limit` (last reported), `retry_after` (last 429's, s); `null`: unknown. None without a request. |
| `--color auto\|always\|never` | Color the text output's framing (refs, section labels, the `✗` of an error, the `⚠` budget warning, page counts and the `Next page:` prefix), never a Discogs value. `auto` (the default) colors stdout and stderr separately, each only when it is a terminal, `NO_COLOR` is unset or empty, and `TERM` is not `dumb`; `always` and `never` override that. A pipe gets no color. In a pseudo-terminal harness, set `NO_COLOR=1` or `--color never`. A `--json` command is never colored, stderr included, and neither are `--help` and `skills`. |
| `--help` | Show help |
| `--version` | Show version |

The `Next page:` / `Continue scan:` command printed under a list repeats `--cached`, `--fresh` and `--wait` when the list was read under them, and every listing flag given (`--limit`, filters, `--sort`, `--desc`, `--max-requests`, `--owned`). An inventory username starting with `-` is put after `--`.

### Client-side scans

`search` with `--release-type official` (the default) or `unofficial --format ...`, `get releases @a... --role`, `get releases @l... --year`, `get versions` with `--release-type official` or `unofficial --format ...`, `get collection` with a filter, and `get inventory` with a filter: these filter rows the API cannot filter. They read 100-row pages until `--limit` rows match or the list ends, with no cap by default: a dense filter costs one request, a sparse one over 2,000 results up to 20, plus the text header lookup for `get releases` and `get versions` and the username and folder list for `get collection`. `--max-requests N` caps them ([below](#a-cap-over-several-refs)). A scan that stops early prints a `Continue scan:` command and says why in its header:

- `scan stopped at --max-requests N`: the cap ran out (JSON: `capped: true`, `stop_reason: "max_requests"`). If it refused the scan's first page (the header lookup or earlier refs spent it), the header reads `(--max-requests N ran out before the scan started)` with no counts, JSON `total_items` and `total_pages` are `null`, and the continuation starts the scan. Under `--fresh`, which caches no header lookup, it adds `; --fresh sends the header lookup again on every run, so continue with a higher --max-requests` when the same cap would be spent on it again.
- `scan stopped: rate limited, retry in Ns`: Discogs answered 429 after at least one page, and the rows read so far are returned, exit 0 (JSON: `stop_reason: "rate_limited"`, `retry_after` when Discogs sent one). A 429 on the first page is the `rate_limited` error.

### A cap over several refs

`--max-requests N` (N ≥ 1) caps every HTTP send of the command, failed ones and header lookups included; cache hits are free. On a noun that takes refs, `tracks` and `price` it is one hard budget for all the refs, scan or not. The first request past it stops the command: earlier results are kept, later refs are not read, even cached ones, and the output ends with the unfinished input's position and ref: `Stopped at --max-requests 3: input 2 of 4, @r352665, is unfinished. ...`, or in `--json` a last item `{"position":2,"ref":"@r352665","stop_reason":"max_requests"}` (keys added to the document when part of a listing was read, and with one ref). Run the rest from that position. A stop has no `error` and exits 0 unless a ref failed.

In a filtered list's JSON `pagination`, `page` counts your pages of `--limit` matches, but `total_items` is the unfiltered total (the text header's `≤N`) and `total_pages` counts the 100-row Discogs pages the scan reads, so page 2 can report `"total_pages":28`. Neither says how many pages of matches remain: [Page Size and Completion](search-patterns.md#page-size-and-completion) says when a list is finished.

## Text encoding

Text output is UTF-8 when the terminal or pipe is. On a stdout that is not (`PYTHONIOENCODING=ascii`, some Windows pipes), characters it cannot hold print as backslash escapes (`宇多田` → `\u5b87\u591a\u7530`) and the command still succeeds. A pasted `Next page:` command then carries the escapes too, so prefer UTF-8 for non-Latin queries.

## Request costs

| Command | Requests |
|---|---|
| `get artist\|label\|master\|release\|credits\|identifiers\|tracklist`, `tracks` | 1 per ref |
| `get release --master-year` | 2 per ref with a master (the master request is cached, shared with `get master`) |
| `get releases @a...\|@l...`, `get versions @m...` (also `--release-type unofficial` without `--format`, filtered by Discogs) | `--json`: 1 per ref; text: 2 (the header name costs one) |
| `get versions @r...` | 2 per ref (resolve the master, then list) |
| Client-side scans: `get releases @a... --role`, `get releases @l... --year`, `get versions @m... --release-type official` (or `unofficial` with `--format`) | `--json`: 1 per 100 rows scanned; text: 1 more (the header name) |
| `search artist\|label`, `search --release-type all`, `search --release-type unofficial` (filtered by Discogs, without `--format`) | 1 |
| Other searches (`--release-type official`, the default, or `unofficial` with `--format`): client-side scan | 1 per 100 rows scanned |
| `search release ... --added-since` (experimental) | 1 per release the search matches in the window (before `--release-type` filtering), plus 1 per 100 search results and 1 for the boundary, if any; then `get release` on a release it looked up: 0 while cached ([I3](tasks.md)) |
| `auth whoami` | 1 (the username, shared with `get collection`) |
| Repeating a command | only the requests whose responses left the cache (each kept 6h from storage; a hit does not renew it): 0 after a complete run while all are cached. After a stop at `--max-requests` or a 429 it sends the pages not reached (under a cap, reading further); `get collection --random` draws again; `--fresh` resends all |

The collection and marketplace commands, `--owned` and `get wantlist --for-sale` included, list their costs in the Budget section of their skills.

## search

Search the Discogs database.

```
agent-discogs search [type] <query> [--flags]
```

**Positional arguments:**

| Argument | Required | Description |
|----------|----------|-------------|
| `type` | No | Entity type: `release`, `master`, `artist`, `label`. If omitted, searches all types. |
| `query` | No | Search query string. Required unless at least one non-blank filter is given (e.g., `--catno`, `--barcode`); otherwise `invalid_argument` before any request. A query starting with `-` goes after `--` (`agent-discogs search --release-type all -- -ambient`); printed `Next page:` commands always put the type and query there. |

**Output:** one row per match: ref, title, year, country, label + catalog number, format, `have N · want N` (how many Discogs users own it and want it, not you), and `→ @m...` (the release's master). The header echoes the filters you applied, and the sort when there is one. The `[type]` tag appears only on untyped searches. A result whose type is not artist/label/master/release has no ref: its row reads `id 9001 [playlist] "..."` (`[no type]` when Discogs sends none), with `id` instead of `ref` under `--json`, and the rest of the page is unaffected. Don't guess a prefix for it.

**Flags:**

**`--added-since` (experimental):** `search release ... --added-since YYYY-MM-DD` returns the releases added to Discogs on or after that day (from midnight UTC), newest first. It walks the undocumented `date_added` search order and looks up each release, stopping at the first older one, the boundary. Rows end in `· added YYYY-MM-DD` (UTC); `--json`: [json-output.md](json-output.md). The boundary follows the rows, even when there are none: `Boundary: @r... · added <UTC timestamp> · first release before the cutoff ...`. It is no match and may be of another `--release-type`; it shows the search reached older releases, as long as Discogs kept the order. No such line: the search ran out of results, or stopped early. No cap by default; `--max-requests N` stops after N sends, and the text ends with `Stopped at --max-requests N: the result may be incomplete` (`complete: false`). A rerun continues past the cached lookups. `--limit` cuts the rows shown, not the requests. `--release-type official` (default) and `unofficial --format ...` filter on the looked-up formats at no extra request; `unofficial` alone is filtered by Discogs. `--sort`, `--desc`, `--page` and `--after` are rejected (`invalid_argument`, no request). A 429 partway fails the command with `rate_limited`. A broken date order fails with `bad_response`: rerun with `--fresh`.

| Flag | Description |
|------|-------------|
| `--anv` | Match an artist name variation; `search artist` or untyped only |
| `--artist`, `--catno`, `--country`, `--format`, `--genre`, `--label`, `--style`, `--year` | Filter by that field (`--format Vinyl`) |
| `--barcode` | Match identifier text (barcode, matrix/runout etching) |
| `--credit` | Match a person credited on a release or master; not on `search artist\|label`. A broad match: see [search patterns](search-patterns.md#credit-track-and-title-searches) |
| `--desc` | With `--sort`: descending (newest first) |
| `--json` | JSON output: a compact projection of the text view, plus `url` on each result: its absolute Discogs web page (never in text). Errors become `{"error":{"code",...}}` on stdout |
| `--full` | With `--json`: the complete record instead of the projection, normalized (consistent field names such as `catalog_number`, RFC 3339 timestamps, `null` for an absent or unparseable timestamp; unmodeled fields as Discogs sends them) |
| `--limit` | Results per page, 1-100 (default: 5) |
| `--max-requests` | Cap the command's HTTP sends (cache hits are free). Only with a client-side scan (above), `--added-since`, `--owned` or `--wanted`. Default: no cap |
| `--owned` | Mark each release row with your own copies (needs a user): see `agent-discogs skills get collection`. |
| `--wanted` | Mark each release row with your own wantlist (needs a user): see `agent-discogs skills get marketplace`. |
| `--added-since` | `search release` only, experimental: releases added on or after `YYYY-MM-DD` (above) |
| `--page` | Page number, from 1. Only for server-side pages: `--release-type all`, `--release-type unofficial` (without `--format`), or artist/label searches. Rejected on the client-side filtered path. |
| `--after` | Continuation cursor copied from the previous `Next page:` / `Continue scan:` line (client-side filtered searches only: `--release-type official`, or `unofficial` with `--format`) |
| `--release-type` | `official` (default): client-side scan, `≤N` total, continues with `--after`. `unofficial`: filtered by Discogs (`format=Unofficial Release`), exact total, pages with `--page`; with `--format` it falls back to the client-side scan. It lists bootlegs, counterfeits and pirates alike: to tell them apart, see Unofficial releases in the pressings skill. `all`: no filter. |
| `--sort` | `date_added` only, and only on `search release ...`: order by when releases were added to Discogs (ascending; add `--desc` for newest first). Undocumented by Discogs and only seen working on release searches, so any other search, or `--desc` without `--sort`, fails with `invalid_argument` before any request. If Discogs drops it, results most likely come back in relevance order with no error. The filtered (default) path keeps the server's order. |
| `--title` | Match release titles, sent as `release_title` (`search artist\|label`: the name) |
| `--track` | Match track titles; not on `search artist\|label` |

**Examples** (more in [search patterns](search-patterns.md)):

```bash
agent-discogs search release "The Downward Spiral" --year 1994
agent-discogs search release --barcode "606949235024"
agent-discogs search release --artist "Human League" --barcode "A3 TOWNHOUSE" --country UK --format LP --release-type all   # runout etching
agent-discogs search release "The Downward Spiral" --release-type all --page 2 --limit 10
agent-discogs search release "The Downward Spiral" --after 2:5   # cursor copied from the previous footer
agent-discogs search release "When The Whip Comes Down" --release-type unofficial
```

## get

Get entity details or paginated lists.

```
agent-discogs get <noun> <ref-or-id>... [--flags]
```

Any number of refs, run in sequence. Text blocks are blank-line separated; a failing ref reports inline and the others still run and send (exit 1 if any failed), so after a 429 most of a long list fails too without `--wait`: [Reading many refs](#reading-many-refs).

`collection`, `lists` and `wantlist` take no ref (one is `invalid_argument`) and print one document, your own. `list` takes list ids, plain numbers only: lists have no ref prefix.

`inventory` takes exactly one Discogs username in place of a ref, the seller's, not yours. Two, or a blank one, is `invalid_argument`, none a usage error (exit 2). One starting with `-` goes after `--` (`get inventory -- -name`); printed continuations do it for you.

### Nouns

- `artist` (`@a` or numeric ID) — artist profile, with Discogs' markup converted (linked entities as refs, see below); `Members:` and `Former:` each with `[@a...]` refs. `Former:` lists only members Discogs marks inactive; a member with no recorded status is listed under `Members:` (JSON `members`/`former` match). `URLs:` lists linked sites by domain, omitting empty entries.
- `credits` (`@r` or numeric ID) — who did what, grouped by role (Producer, Engineer, Mastered By, ...), each person with an `[@a...]` ref and the tracks they worked on. Credits filed on individual tracks and sub-tracks are included: each person appears once per role with every track the credit covers; no track list means all tracks, or unknown ones. `--json --full` gives the release's complete `credits` plus `track_credits` (`position`, `title`, and the complete `extra_artists` for each credited track).
- `identifiers`, alias `ids` (`@r` or numeric ID) — barcodes, matrix/runout etchings, label codes, rights societies. This is what distinguishes pressings that share a catalog number.
- `label` (`@l` or numeric ID) — label profile, with Discogs' markup converted (linked entities as refs, see below); `Parent:` and `Sub-labels:` with `[@l...]` refs. `URLs:` lists linked sites by domain, omitting empty entries.
- `master` (`@m` or numeric ID) — master release details.
- `release` (`@r` or numeric ID) — title, artists `[@a...]`, label `[@l...]` + catalog number, format (one entry per physical format: `2×Vinyl (LP, Album, 180g); CD (Album)`), country, release date, `Added: YYYY-MM-DD` (the day it was added to Discogs, in the timestamp's own offset; JSON `added` is the full RFC 3339 timestamp), genres and styles (`;`-separated), community stats, market summary, master ref, full tracklist. `--verbose` adds notes, credits, identifiers and companies (`Pressed By: <name> [@l...] (<catno>)`, one line per role). `--compact` collapses the tracklist to `Tracks: 14 (65:01)` ([Flags](#flags)). Combine with `-v` to compare pressings.
- `releases` (`@a` or `@l`; a numeric ID is an artist) — paginated. `releases @a...` is the artist discography: ref, `[type]`, title, year, label, format, role, `have N · want N` (a master row: the master's, as Discogs sends them); `--sort year|title|format`, `--desc`. `releases @l...` is the label catalogue: ref, title, artist, year, catalog number, format, `have N · want N`. No server-side filters or sorting there (API limit): `--year` is a client-side scan that continues via `--after`, otherwise page with `--page`. Discogs sends some catalogue rows twice in a row: a row equal to the one before it is dropped, and the header notes `N repeated rows dropped` (JSON `pagination.duplicates_dropped`; totals still count them), so a page can be shorter than `--limit` (a `--year` page still fills). A pair split by a page break stays (`--limit 100` nearly always avoids it).
- `tracklist` (`@r` or numeric ID; shortcut `tracks`) — numbered tracklist with durations and per-track artists (for VA releases). Index tracks (a suite or medley) list their parts indented beneath them; in `--json` an index row has `"type": "index"` and nests its parts under `sub_tracks`.
- `versions` (`@m` or numeric ID) — paginated master release versions, one row per pressing: ref, year, country, label + catalog number, format, `have N · want N`. `--sort released` puts the earliest pressing first; `--year` narrows; `--owned` marks the ones you own; `--market` adds each pressing's count for sale and lowest price (1 request per row; `agent-discogs skills get marketplace`). `--release-type` **defaults to `all`** here, unlike `search`: every version, unofficial ones included ([its values](#additional-flags-for-versions)).

The other nouns have their own skill: `collection`, `list`, `lists` and `owned` read the user's own collection and lists (`agent-discogs skills get collection`); `inventory`, `price`, `stats` and `wantlist` cover the Marketplace (`agent-discogs skills get marketplace`).

### Markup in profiles and notes

Artist and label profiles (cut to about 300 characters, never inside a ref), release notes (`-v`) and list descriptions (never cut) convert Discogs' markup, in text and `--json` alike; `--json --full` keeps it as sent.

| Discogs markup | Printed |
|----------------|---------|
| `[a3857]`, `[l647]`, `[r352665]`, `[m3719]`, `[r=352665]`, `[m=3719]` | the ref (`@a3857`, `@l647`, ...): pass it to `get` |
| `[a=Name]`, `[l=Name]` | `Name`, no ref (use `search` to find it) |
| `[url=https://host/path]text[/url]` / `[url]https://host/path[/url]` | `text (host)` / `host` |
| `[g1.2.3]`, `[t=262]` | `RSG §1.2.3`, `Forum Topic #262` |
| `[b]`, `[i]`, `[u]`, `[s]` | their text (bold, italic, underlined, struck through when colored) |
| anything else in brackets, uppercase tags included, and a ref tag whose id has more than 18 digits | unchanged |

### Currency

`price` and `stats` print amounts as `EUR 20.00`, the ISO code Discogs returns, never a symbol; under `--json` each suggestion is `{"value":20.0,"currency":"EUR"}` and `market` carries `lowest` and `currency`. The `Market: N for sale from 9.36` line of `release` and `master` is a bare amount in the token account's buyer currency (USD when the credentials name no account, such as a consumer key/secret): Discogs does not name it, so its JSON `market` has no `currency` key. Use `get stats @r...` (the count for sale and lowest price with their currency, plus `have`/`want` and the rating; no seller settings needed) or `price @r...` when the currency matters.

### Flags

| Flag | Description |
|------|-------------|
| `--json` | JSON output: a compact projection of the text view, plus `url` on `release`, `master`, `artist`, `label`, `list` and each `lists` row: the absolute Discogs web page (never in text; `versions` and `releases` rows only when Discogs sends one, which it does not today; never on list items, `tracklist`, `price`, `stats`, `credits`, and `identifiers`: use `release` for the link). Errors become `{"error":{"code",...}}` on stdout |
| `--full` | With `--json`/`--jsonl`: the complete record, normalized as for `search` (a track's `type` too) |
| `--limit` | `releases`, `versions`, `collection`, `lists`, `wantlist`, `inventory`: results per page, 1-100 (default: 5); with a `collection` filter, `wantlist --for-sale` or an `inventory` filter, how many matches to collect |
| `--page` | Page number, from 1 (server-side pages: `versions` without a `--release-type` scan, `collection` without a filter, `lists`, `wantlist`, `inventory` without a filter, `releases` without `--role` / label `--year`); rejected on any client-side scan |
| `--after` | Continuation cursor copied from the previous `Next page:` / `Continue scan:` line (`releases --role`, `releases @l... --year`, `versions --release-type official` or `unofficial --format ...`, `collection` with a filter, `wantlist --for-sale`, and `inventory` with a filter, one ref only) |
| `--max-requests` | Cap the command's HTTP sends, over all its refs: [A cap over several refs](#a-cap-over-several-refs). Without refs, only `collection` with a filter (also with `--random`), `--count-by`, `--distinct` or `--duplicates`, `inventory` with a filter or `--owned`, and `wantlist --for-sale` (3 or more there) take it. Default: no cap |
| `--owned` | `releases`, `versions` and `inventory` only: mark each release row with your own copies (`releases` and `versions` rows carry the count: no extra request). Needs a token or OAuth; details: `agent-discogs skills get collection`. |
| `--wanted` | `releases` and `versions` only: mark each release row with your own wantlist, from the row's count (no extra request). Needs a token or OAuth; details: `agent-discogs skills get marketplace`. |
| `-v, --verbose` | `release` only: append notes, credits, identifiers and companies, no extra request; `--json` adds `images`, in no text view |
| `--include GROUP` | `release` with `--json`/`--jsonl` only, not with `-v` or `--full`: add only `notes`, `credits`, `identifiers`, `companies` or `images`; repeat it for more |
| `-c, --compact` | `release` only: replace the tracklist with `Tracks: N (mm:ss)`; an index track counts as its parts, timed by their sum or, when a part is untimed, by the index track's own duration; otherwise the total needs a minutes-and-seconds duration on every track (JSON: `tracks` string instead of `tracklist`) |
| `--master-year` | `release` only: end `Master:` with the master's year, `Master: @m3719 (1994)` (JSON `master_year`), +1 request per release with a master. A `--cached` miss or a deleted master prints `· ✗ <why>` instead (JSON `master_year_error`); that ref still succeeds |

### Additional flags for `releases`

| Flag | Description |
|------|-------------|
| `--role` | Artist discographies (`releases @a...`) only: filter by credit role (e.g., "Main", "Remix", "Producer"). Case-insensitive substring match, client-side. |
| `--sort` | Artist discographies (`releases @a...`) only: `year`, `title`, or `format` (server-side). Label catalogues have no sorting. |
| `--desc` | With `--sort`: descending |
| `--year` | Label catalogues only: keep releases from this year. Client-side scan (the API has no filters or sorting for `/labels/{id}/releases`), continues via `--after`. Artist discographies: use `--sort year` instead. |

### Additional flags for `versions`

| Flag | Description |
|------|-------------|
| `--country`, `--format`, `--label`, `--year` | Keep the versions of that country, format, label or release year |
| `--sort` | `released`, `title`, `format`, `label`, `catno`, or `country` (server-side) |
| `--desc` | With `--sort`: descending |
| `--release-type` | `all` (default, unlike `search`, whose default is `official`): every version, unofficial ones included. `unofficial`: the versions whose format lists "Unofficial Release", filtered by Discogs (`format=Unofficial Release`), exact total, pages with `--page`; with `--format` a client-side scan instead. `official`: drops them in a client-side scan, `≤N` total, continues via `--after`, takes `--max-requests` (`--page` is `invalid_argument`). The match is on the whole description, so "Partially Unofficial" counts as official. Bootlegs, counterfeits and pirates all carry it: see Unofficial Releases in the pressings skill. |
| `--market` | Each row ends in its Marketplace numbers, `· for sale: 6 from EUR 427.50` or `· for sale: 0`: 1 request per row on top of the listing, no user needed; `--currency CODE` (only with `--market`) prices them. Takes `--max-requests` (rows past the cap stay unchecked). Details: `agent-discogs skills get marketplace`. |

### Which flags apply where

Each flag applies only to the nouns below. Any other flag fails with `invalid_argument` before a request is made, even one set to its default value (`--limit 5`). `--after` continues one listing: several refs are rejected.

| Noun | Flags besides `--json`, `--full`; with refs `--jsonl`, `--progress`, `--resume` |
|------|-----------------------------------|
| `release` | `-v, --verbose`, `--include`, `-c, --compact`, `--master-year`, `--max-requests` |
| `releases @a...` | `--limit`, `--page`, `--role`, `--sort`, `--desc`, `--owned`, `--wanted`, `--max-requests`, `--after` (with `--role`) |
| `releases @l...` | `--limit`, `--page`, `--year`, `--owned`, `--wanted`, `--max-requests`, `--after` (with `--year`) |
| `versions` | `--limit`, `--page`, `--country`, `--format`, `--label`, `--year`, `--sort`, `--desc`, `--release-type`, `--owned`, `--wanted`, `--market`, `--currency` (with `--market`), `--max-requests`, `--after` (with a `--release-type` scan) |
| `collection` | no ref; `--limit`, `--page`, `--sort`, `--desc`, `--format`, `--genre`, `--style`, `--year`, `--label`, `--artist`, `--artist-ref`, `--title`, `--release-type`, `--folder`, `--fields`, `--after` and `--max-requests` (with a filter, not `--folder` or `--fields` alone); or `--count-by` with `--top`, the filters, `--folder` and `--max-requests`; or `--distinct` or `--duplicates` with the filters, `--folder`, `--fields` and `--max-requests`; or `--random` with the filters, `--folder`, `--fields` and `--max-requests` (with a filter); or `--value` alone |
| `lists` | no ref; `--limit`, `--page` |
| `wantlist` | no ref; `--limit`, `--page`, `--for-sale`, `--max-price` and `--currency` (both with `--for-sale`), `--after` and `--max-requests` (with `--for-sale`) |
| `inventory` | one username, not a ref; `--limit`, `--page`, `--sort`, `--desc`, `--owned`, `--condition`, `--sleeve`, `--ships-from`, `--in-wantlist`, `--max-price` and `--currency` (each needs the other), `--after` (with a filter) and `--max-requests` (with a filter or `--owned`) |
| `stats` | `--currency`, `--max-requests` |
| `artist`, `credits`, `identifiers`, `label`, `list`, `master`, `owned`, `price`, `tracklist` | `--max-requests` |

### Smart resolution

`get versions @r847868` where `@r847868` is a release will auto-resolve to the release's master_id and fetch versions. If the release has no master it fails with `invalid_argument`, naming a search for the master by the release's title, quoted for the shell (`agent-discogs search -- master '<title>'`); a blank title gets no search.

### Examples

```bash
agent-discogs get releases @a3857 --role Remix --max-requests 5   # at most 5 requests, header lookup included
agent-discogs get releases @a3857 --role Remix --after 2:112   # cursor copied from the previous footer
agent-discogs get releases @l647 --year 1999           # label catalogue; client-side scan
```

### Reading many refs

For a list too long for one minute or one tool call. Plan by [requests](#request-costs): refs × the noun's cost, a cached response free. `run.jsonl` is a new file:

```bash
agent-discogs --wait get stats @r847868 @r352665 @r847868 --jsonl --progress --resume run.jsonl --max-requests 60
```

`--max-requests`: about 60 per minute of a tool-call time limit; without a limit, leave it out. `--wait` is optional and paces one command only: at a `⚠` footer, pause before the next command even with it. `--progress` reports each ref on stderr as it ends. Keep one account. A file takes one command at a time: if it is `in use`, wait or pass another file.

1. **Check the shape** before giving any output to an input:

   | Output | Meaning |
   |---|---|
   | Exit 2, no stdout, `Error: No such option ...` on stderr | A usage error: nothing ran. Fix the command line. |
   | One `{"error":{...}}` with no `kind` | The command failed, not its first ref: an option the noun does not take, say. Fix it before going on; keep any records before it. |
   | `"kind":"result"` or `"error"` | The final record of input `position`. An `error` did not stop the inputs after it. |
   | `"kind":"incomplete"` | Input `position` is unfinished: the cap (`max_requests`: no later input was read), Ctrl-C (`interrupted`, exit 130) or [another stop](json-output.md). |

2. **Repeat the same command** until stderr says `nothing left to run`. Never judge progress by the number of lines. After `max_requests`, the same cap reads further, even at the same input, while what was read is cached (6h). Under `--fresh`, or past that, a command that finished no input needs a higher cap; if you cannot raise it, stop and report the rest unfinished.
3. **Read `run.jsonl`** by `position`, never by `ref`, which can repeat: its `result` and `error` lines are the answer, in any order, its `incomplete` ones are not.
4. **Failed inputs.** Leave `run.jsonl` as it is. This makes a new, private copy without the failures a retry may fix, and prints its name:

   ```bash
   copy=$(mktemp retry.XXXXXX) && jq -rR 'select((fromjson? // {}).error // {} | if has("retryable") then .retryable else (.status | tostring | startswith("5")) or (.code | IN("rate_limited", "bad_response", "connection_error")) and (.hint | test("will not help|No credentials") | not) end | not)' run.jsonl > "$copy" && echo "$copy"
   ```

   Wait the longest `retry_after` (~60s if a `rate_limited` has none), then do step 2 with `--resume <copy>`: only those positions run. Once: never copy the copy. For the failures it keeps, correct the ref or the cause, then run that ref on its own.

Plain `--json` prints only once every ref is done, so an interruption loses it all. Several refs give a list in input order (`{"ref","error"}` for a failure, the stop last); one ref gives its document alone, and its failure looks like the command's.

`--resume` finishes a list of refs; the `--after` cursor of a `Continue scan:` reads on in one listing.

## auth

**`auth whoami`** (read-only, any system: run it yourself) names the account behind the credentials in use: `User: vinyl_fan`, then `Auth: token (from the environment)`, or `oauth`, or `(from the macOS Keychain)`. `--json`: `{"username":"vinyl_fan","auth_mode":"token","source":"environment"}`, or `source` `keychain`. The answer is cached 6h per credentials: after a token was revoked or the user renamed, `agent-discogs --fresh auth whoami` asks Discogs again. Rejected credentials fail with `auth_required`; no other account is tried.

**`auth login`** and **`auth logout`** are for the user, in their own terminal, on macOS only: never run them yourself. `auth login` asks for a personal access token, checks it with 1 uncached request and stores it in the login Keychain only if Discogs accepts it; under `--cached` it fails with `invalid_argument` before asking. `auth logout` removes it, without revoking it at Discogs. Elsewhere, both fail with `invalid_argument` and `DISCOGS_TOKEN` is the only way.

## status

Show version, auth mode, and cache location. No API call, and the cache is never opened. `Auth:` reads `token (authenticated)`, `oauth (authenticated)`, `consumer (authenticated app, not a user: no price suggestions)`, or `none (no credentials: Discogs rejects every request)`: the credentials discogs-sdk picked from `DISCOGS_TOKEN`, then all four OAuth variables (`DISCOGS_CONSUMER_KEY`, `DISCOGS_CONSUMER_SECRET`, `DISCOGS_ACCESS_TOKEN`, `DISCOGS_ACCESS_TOKEN_SECRET`), then the consumer key and secret alone. When none of them is set, a token stored by `auth login` is used and `Auth:` reads `token (authenticated, stored in the macOS Keychain)`; a Keychain that cannot be read fails with `keychain_error` (exit 1).

```bash
agent-discogs status
```

## cache

Manage the HTTP response cache. It lives at `$XDG_CACHE_HOME/agent-discogs` when `XDG_CACHE_HOME` is set to an absolute path, and at `~/.cache/agent-discogs` otherwise (an empty or relative value is ignored). `agent-discogs status` prints the path in use, or `unknown (no home directory)` when there is none.

```bash
agent-discogs cache clear          # prints "Cache cleared."
agent-discogs cache clear --json   # prints {"cleared":true}
```

It reports success only when every entry was purged; otherwise it exits 1 with [`cache_error`](errors.md#cache_error) and leaves the database as it was. The hint says what to do.

## skills

Print the agent guide bundled with the installed package, so it always matches the version you run. No API call.

```bash
agent-discogs skills                     # list bundled skills, tagged with the installed version (same as `skills list`)
agent-discogs skills list --json         # [{"name":...,"description":...,"version":...}], one object per skill, never colored
agent-discogs skills get marketplace     # one skill's SKILL.md; --full appends its references/*.md
agent-discogs skills get tracks          # the track research guide; `tracks @r...` prints a tracklist
agent-discogs skills path                # directory holding the bundled skills
agent-discogs skills path core           # directory of one skill
```

An unknown skill name prints `✗ Unknown skill '<name>'. Available: collection, core, marketplace, pressings, tracks` on stderr and exits 1.

## Aliases

Each alias takes the arguments and flags of its command.

| Alias | Equivalent |
|-------|------------|
| `find`, `query` | `search` |
| `fetch`, `show` | `get` |
| `tracks @r847868 ...` | `get tracklist @r847868 ...` |
| `price @r847868 ...` | `get price @r847868 ...` |
